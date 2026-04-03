import asyncio
import json
import os
import time
import logging
from datetime import datetime

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.responses import JSONResponse
from contextlib import asynccontextmanager

from database import Database
from rf_manager import RFManager

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

DATA_DIR = os.environ.get("DATA_DIR", "/data")
DB_PATH = os.path.join(DATA_DIR, "rf433control.db")

db = Database(DB_PATH)
GPIOCHIP = int(os.environ.get("RF_GPIOCHIP", "0"))
rf = RFManager(rx_gpio=27, tx_gpio=17, gpiochip=GPIOCHIP, db=db)
clients: set = set()
blind_states: dict = {}  # {blind_id: {"action": "up"/"down"/"stop", "timestamp": float}}


def _to_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        v = value.strip().lower()
        if v in {"true", "1", "yes", "on"}:
            return True
        if v in {"false", "0", "no", "off"}:
            return False
    return default


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    settings = db.get_settings()
    rf.rx_gpio = int(settings.get("rx_gpio", 27))
    rf.tx_gpio = int(settings.get("tx_gpio", 17))
    rf.set_antennas_enabled(_to_bool(settings.get("antennas_enabled", "true"), default=True))
    rf.set_antenna_auto_shutdown(settings.get("antenna_auto_shutdown_sec", "0"))
    rf.set_auto_relay(_to_bool(settings.get("auto_relay", "false"), default=False))
    rf.set_receiver_enabled(_to_bool(settings.get("receiver_enabled", "true"), default=True))
    rf.set_dedup_window(settings.get("signal_dedup_ms", "500"))
    rf.start_receiver()
    task = asyncio.create_task(_broadcast_loop())
    sched_task = asyncio.create_task(_schedule_loop())
    logger.info("RF 433 MHz Control Centre started (backend=%s)", rf.backend_name)
    yield
    task.cancel()
    sched_task.cancel()
    rf.stop()


app = FastAPI(title="RF 433 MHz Control Centre", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")


# ── WebSocket broadcast ──────────────────────────────────────
async def _broadcast_loop():
    last_check = time.time()
    last_hw_status = None
    while True:
        signals = rf.get_buffered_signals(since=last_check)
        last_check = time.time()
        if signals and clients:
            for sig in signals:
                msg = json.dumps({"type": "signal", "data": sig})
                for ws in list(clients):
                    try:
                        await ws.send_text(msg)
                    except Exception:
                        clients.discard(ws)
        # Broadcast hardware connection status changes
        hw_status = rf.hardware_connected
        if hw_status != last_hw_status and clients:
            last_hw_status = hw_status
            msg = json.dumps({"type": "hardware_status", "connected": hw_status})
            for ws in list(clients):
                try:
                    await ws.send_text(msg)
                except Exception:
                    clients.discard(ws)
        await asyncio.sleep(0.12)


@app.get("/")
async def index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket):
    await websocket.accept()
    clients.add(websocket)
    try:
        stats = db.get_signal_stats()
        await websocket.send_text(json.dumps({
            "type": "init",
            "data": {
                "stats": stats,
                "gpio_available": rf.is_gpio_available,
                "backend": rf.backend_name,
                "hardware_connected": rf.hardware_connected,
                "settings": db.get_settings(),
            },
        }))
        while True:
            data = await websocket.receive_text()
            msg = json.loads(data)
            if msg.get("type") == "ping":
                await websocket.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        clients.discard(websocket)


# ── Blinds ────────────────────────────────────────────────────
@app.get("/api/blinds")
async def get_blinds():
    return db.get_blinds()


@app.post("/api/blinds")
async def create_blind(request: Request):
    data = await request.json()
    if not data.get("name"):
        return JSONResponse(status_code=400, content={"error": "name is required"})
    return db.create_blind(data)


@app.put("/api/blinds/{blind_id}")
async def update_blind(blind_id: int, request: Request):
    result = db.update_blind(blind_id, await request.json())
    return result or JSONResponse(status_code=404, content={"error": "not found"})


@app.delete("/api/blinds/{blind_id}")
async def delete_blind(blind_id: int):
    return db.delete_blind(blind_id)


@app.post("/api/blinds/{blind_id}/control")
async def control_blind(blind_id: int, request: Request):
    data = await request.json()
    action = data.get("action")
    if action not in ("up", "down", "stop"):
        return JSONResponse(status_code=400, content={"error": "action must be 'up', 'down', or 'stop'"})
    blind = db.get_blind_by_id(blind_id)
    if not blind:
        return JSONResponse(status_code=404, content={"error": "blind not found"})
    code = {"up": blind["code_up"], "down": blind["code_down"],
            "stop": blind["code_stop"]}.get(action)
    if code is None:
        return JSONResponse(status_code=400, content={"error": f"no code for '{action}'"})
    result = rf.transmit(code, blind["protocol"], blind["pulselength"],
                       repeat=data.get("repeat", 10))
    blind_states[blind_id] = {"action": action, "timestamp": time.time()}
    return result


@app.post("/api/blinds/batch")
async def batch_control(request: Request):
    data = await request.json()
    action = data.get("action")
    results = []
    for blind in db.get_blinds():
        code = {"up": blind["code_up"], "down": blind["code_down"],
                "stop": blind["code_stop"]}.get(action)
        if code is not None:
            r = rf.transmit(code, blind["protocol"], blind["pulselength"], repeat=10)
            blind_states[blind["id"]] = {"action": action, "timestamp": time.time()}
            results.append({"blind": blind["name"], **r})
            await asyncio.sleep(0.1)
    return results


# ── Transmit ──────────────────────────────────────────────────
@app.post("/api/transmit")
async def transmit(request: Request):
    d = await request.json()
    if "code" not in d:
        return JSONResponse(status_code=400, content={"error": "code is required"})
    return rf.transmit(int(d["code"]), int(d.get("protocol", 1)),
                       int(d.get("pulselength", 350)), int(d.get("repeat", 10)),
                       int(d.get("bit_length", 0)))


# ── Signals / history ────────────────────────────────────────
@app.get("/api/signals")
async def get_signals(limit: int = 100, offset: int = 0, direction: str = None):
    return db.get_signal_history(limit, offset, direction)


@app.delete("/api/signals")
async def clear_signals():
    return db.clear_signal_history()


@app.get("/api/stats")
async def get_stats():
    s = db.get_signal_stats()
    s["gpio_available"] = rf.is_gpio_available
    s["backend"] = rf.backend_name
    s["receiver_running"] = rf.running
    s["antennas_enabled"] = rf._antennas_enabled
    s["antenna_auto_shutdown_sec"] = rf._antenna_auto_shutdown_sec
    s["auto_relay"] = rf._auto_relay
    s["hardware_connected"] = rf.hardware_connected
    return s


# ── Analytics ─────────────────────────────────────────────────
@app.get("/api/analytics")
async def get_analytics():
    return db.get_analytics()


@app.get("/api/noise-level")
async def get_noise_level():
    """Return current noise metrics from receiver."""
    status = rf.get_sniff_status() if hasattr(rf, 'get_sniff_status') else {}
    edge_count = status.get("edge_count", 0)
    # Time-based query for last 60 seconds of RX signals
    now = time.time()
    cutoff = now - 60
    recent = db.get_recent_rx_signals(cutoff)
    if not recent:
        return {"noise_level": 0, "snr": 0, "signal_count": 0, "unique_codes": 0, "edge_rate": 0}
    unique = len(set(s["code"] for s in recent))
    matched = sum(1 for s in recent if s.get("matched_blind_id"))
    total = len(recent)
    noise = total - matched
    snr = matched / max(noise, 1) if total > 0 else 0
    return {
        "noise_level": min(100, unique * 5),
        "snr": round(snr, 2),
        "signal_count": total,
        "matched_count": matched,
        "noise_count": noise,
        "unique_codes": unique,
        "edge_rate": edge_count,
    }


# ── Custom signals ────────────────────────────────────────────
@app.get("/api/custom-signals")
async def get_custom_signals():
    return db.get_custom_signals()


@app.post("/api/custom-signals")
async def create_custom_signal(request: Request):
    return db.create_custom_signal(await request.json())


@app.delete("/api/custom-signals/{signal_id}")
async def delete_custom_signal(signal_id: int):
    return db.delete_custom_signal(signal_id)


@app.post("/api/custom-signals/{signal_id}/send")
async def send_custom_signal(signal_id: int):
    sig = db.get_custom_signal_by_id(signal_id)
    if not sig:
        return JSONResponse(status_code=404, content={"error": "signal not found"})
    return rf.transmit(sig["code"], sig["protocol"], sig["pulselength"], sig["repeat_count"])


# ── Signal recordings ────────────────────────────────────────
@app.get("/api/recordings")
async def get_recordings():
    return db.get_recordings()


@app.post("/api/recordings")
async def create_recording(request: Request):
    d = await request.json()
    if not d.get("name"):
        return JSONResponse(status_code=400, content={"error": "name is required"})
    return db.create_recording(d["name"], d.get("signals", []))


@app.delete("/api/recordings/{rec_id}")
async def delete_recording(rec_id: int):
    return db.delete_recording(rec_id)


@app.post("/api/recordings/{rec_id}/play")
async def play_recording(rec_id: int):
    rec = db.get_recording_by_id(rec_id)
    if not rec:
        return JSONResponse(status_code=404, content={"error": "not found"})
    signals = json.loads(rec["signals"]) if isinstance(rec["signals"], str) else rec["signals"]
    results = []
    for sig in signals:
        r = rf.transmit(sig["code"], sig.get("protocol", 1),
                        sig.get("pulselength", 350), sig.get("repeat", 10))
        results.append(r)
        delay = sig.get("delay_ms", 100)
        await asyncio.sleep(delay / 1000)
    return {"played": len(results), "results": results}


# ── Settings ──────────────────────────────────────────────────
@app.get("/api/settings")
async def get_settings():
    return db.get_settings()


@app.put("/api/settings")
async def update_settings(request: Request):
    data = await request.json()
    result = db.update_settings(data)
    if "antennas_enabled" in data:
        rf.set_antennas_enabled(_to_bool(data["antennas_enabled"], default=True))
    if "antenna_auto_shutdown_sec" in data:
        rf.set_antenna_auto_shutdown(data["antenna_auto_shutdown_sec"])
    if "auto_relay" in data:
        rf.set_auto_relay(_to_bool(data["auto_relay"], default=False))
    if "receiver_enabled" in data:
        rf.set_receiver_enabled(_to_bool(data["receiver_enabled"], default=True))
    if "signal_dedup_ms" in data:
        rf.set_dedup_window(data["signal_dedup_ms"])
    gpio_changed = False
    if "rx_gpio" in data:
        new_rx = int(data["rx_gpio"])
        if new_rx != rf.rx_gpio:
            rf.rx_gpio = new_rx
            gpio_changed = True
    if "tx_gpio" in data:
        new_tx = int(data["tx_gpio"])
        if new_tx != rf.tx_gpio:
            rf.tx_gpio = new_tx
            gpio_changed = True
    if gpio_changed:
        rf.stop()
        rf.start_receiver()
        logger.info("GPIO pins updated: RX=%d TX=%d", rf.rx_gpio, rf.tx_gpio)
    return result


# ── Diagnostics ───────────────────────────────────────────────
@app.get("/api/diagnostics")
async def get_diagnostics():
    return rf.diagnose()


@app.post("/api/diagnostics/test-rx")
async def test_rx(request: Request):
    d = await request.json() if request.headers.get("content-length", "0") != "0" else {}
    duration = min(int(d.get("duration", 3)), 10)
    return await asyncio.to_thread(rf.test_rx_activity, duration)


@app.post("/api/diagnostics/test-tx")
async def test_tx():
    return rf.test_tx()


@app.post("/api/diagnostics/loopback")
async def loopback_test():
    return await asyncio.to_thread(rf.loopback_test)


# ── Dooya pairing & brute force ──────────────────────────────
@app.post("/api/dooya/pair")
async def dooya_pair(request: Request):
    d = await request.json() if request.headers.get("content-length", "0") != "0" else {}
    address = int(d["address"]) if d.get("address") else None
    command = d.get("command", "down")
    return await asyncio.to_thread(rf.dooya_pair, address=address, command=command)


@app.post("/api/dooya/brute")
async def dooya_brute(request: Request):
    d = await request.json() if request.headers.get("content-length", "0") != "0" else {}
    code = int(d["code"]) if d.get("code") else None
    return await asyncio.to_thread(rf.dooya_brute_transmit, code=code)


# ── Export / Import ───────────────────────────────────────────
@app.get("/api/export")
async def export_config():
    return db.export_all()


@app.post("/api/import")
async def import_config(request: Request):
    data = await request.json()
    return db.import_all(data)


# ── Sniff mode ────────────────────────────────────────────────
@app.post("/api/sniff/start")
async def start_sniff():
    return rf.start_sniff()


@app.post("/api/sniff/stop")
async def stop_sniff():
    return rf.stop_sniff()


@app.get("/api/sniff/status")
async def sniff_status():
    return rf.get_sniff_status()


@app.get("/api/sniff/frequencies")
async def code_frequencies():
    return rf.get_code_frequencies()


@app.post("/api/sniff/calibrate")
async def calibrate_noise():
    return rf.calibrate_noise()


@app.get("/api/sniff/remotes")
async def detected_remotes():
    return rf.get_detected_remotes()


# ── Raw signal capture & replay ──────────────────────────────
@app.post("/api/raw/capture")
async def raw_capture(request: Request):
    d = await request.json() if (request.headers.get("content-type") or "").startswith("application/json") else {}
    duration = min(int(d.get("duration", 5)), 15)
    return await asyncio.to_thread(rf.capture_raw_signal, duration)


@app.post("/api/raw/replay")
async def raw_replay(request: Request):
    d = await request.json()
    pulses = d.get("pulses", [])
    repeat = int(d.get("repeat", 8))
    if not pulses:
        return {"error": "no pulses provided"}
    return rf.raw_replay(pulses, repeat)


@app.get("/api/health")
async def health():
    return {"status": "ok", "gpio": rf.is_gpio_available, "backend": rf.backend_name,
            "hardware_connected": rf.hardware_connected}


# ── Blind states ──────────────────────────────────────────────
@app.get("/api/blind-states")
async def get_blind_states():
    return blind_states


# ── Groups ────────────────────────────────────────────────────
@app.get("/api/groups")
async def get_groups():
    return db.get_groups()


@app.post("/api/groups")
async def create_group(request: Request):
    return db.create_group(await request.json())


@app.put("/api/groups/{group_id}")
async def update_group(group_id: int, request: Request):
    result = db.update_group(group_id, await request.json())
    return result or JSONResponse(status_code=404, content={"error": "not found"})


@app.delete("/api/groups/{group_id}")
async def delete_group(group_id: int):
    return db.delete_group(group_id)


@app.post("/api/groups/{group_id}/control")
async def control_group(group_id: int, request: Request):
    data = await request.json()
    action = data.get("action")
    groups = db.get_groups()
    group = next((g for g in groups if g["id"] == group_id), None)
    if not group:
        return JSONResponse(status_code=404, content={"error": "group not found"})
    results = []
    for blind in db.get_blinds():
        if blind["id"] in group["blind_ids"]:
            code = {"up": blind["code_up"], "down": blind["code_down"],
                    "stop": blind["code_stop"]}.get(action)
            if code is not None:
                r = rf.transmit(code, blind["protocol"], blind["pulselength"], repeat=10)
                blind_states[blind["id"]] = {"action": action, "timestamp": time.time()}
                results.append({"blind": blind["name"], **r})
                await asyncio.sleep(0.1)
    return results


# ── Schedules ─────────────────────────────────────────────────
@app.get("/api/schedules")
async def get_schedules():
    return db.get_schedules()


@app.post("/api/schedules")
async def create_schedule(request: Request):
    return db.create_schedule(await request.json())


@app.put("/api/schedules/{sched_id}")
async def update_schedule(sched_id: int, request: Request):
    result = db.update_schedule(sched_id, await request.json())
    return result or JSONResponse(status_code=404, content={"error": "not found"})


@app.delete("/api/schedules/{sched_id}")
async def delete_schedule(sched_id: int):
    return db.delete_schedule(sched_id)


@app.post("/api/schedules/{sched_id}/toggle")
async def toggle_schedule(sched_id: int):
    sched = db.get_schedule_by_id(sched_id)
    if not sched:
        return JSONResponse(status_code=404, content={"error": "not found"})
    return db.update_schedule(sched_id, {"enabled": not sched["enabled"]})


@app.post("/api/schedules/{sched_id}/run")
async def run_schedule_now(sched_id: int):
    sched = db.get_schedule_by_id(sched_id)
    if not sched:
        return JSONResponse(status_code=404, content={"error": "not found"})
    return await _execute_schedule(sched)


async def _execute_schedule(sched):
    """Run a schedule's action on its target."""
    action = sched["action"]
    results = []
    if sched["target_type"] == "blind" and sched.get("target_id"):
        blinds = db.get_blinds()
        blind = next((b for b in blinds if b["id"] == sched["target_id"]), None)
        if blind:
            code = {"up": blind["code_up"], "down": blind["code_down"],
                    "stop": blind["code_stop"]}.get(action)
            if code is not None:
                r = rf.transmit(code, blind["protocol"], blind["pulselength"], repeat=10)
                blind_states[blind["id"]] = {"action": action, "timestamp": time.time()}
                results.append({"blind": blind["name"], **r})
    elif sched["target_type"] == "group" and sched.get("group_id"):
        groups = db.get_groups()
        group = next((g for g in groups if g["id"] == sched["group_id"]), None)
        if group:
            for blind in db.get_blinds():
                if blind["id"] in group["blind_ids"]:
                    code = {"up": blind["code_up"], "down": blind["code_down"],
                            "stop": blind["code_stop"]}.get(action)
                    if code is not None:
                        r = rf.transmit(code, blind["protocol"], blind["pulselength"], repeat=10)
                        blind_states[blind["id"]] = {"action": action, "timestamp": time.time()}
                        results.append({"blind": blind["name"], **r})
                        await asyncio.sleep(0.1)
    elif sched["target_type"] == "all":
        for blind in db.get_blinds():
            code = {"up": blind["code_up"], "down": blind["code_down"],
                    "stop": blind["code_stop"]}.get(action)
            if code is not None:
                r = rf.transmit(code, blind["protocol"], blind["pulselength"], repeat=10)
                blind_states[blind["id"]] = {"action": action, "timestamp": time.time()}
                results.append({"blind": blind["name"], **r})
                await asyncio.sleep(0.1)
    db.mark_schedule_run(sched["id"])
    return {"executed": len(results), "results": results}


async def _schedule_loop():
    """Check schedules every 30 seconds and execute if due."""
    DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    while True:
        try:
            now = datetime.now()
            current_time = now.strftime("%H:%M")
            current_day = DAY_NAMES[now.weekday()]
            for sched in db.get_schedules():
                if not sched["enabled"]:
                    continue
                if sched["time"] != current_time:
                    continue
                days = sched.get("days", [])
                if days and current_day not in days:
                    continue
                # Don't run if already ran this minute
                if sched.get("last_run"):
                    last = datetime.fromtimestamp(sched["last_run"])
                    if last.strftime("%Y-%m-%d %H:%M") == now.strftime("%Y-%m-%d %H:%M"):
                        continue
                logger.info("Running schedule '%s' at %s", sched["name"], current_time)
                await _execute_schedule(sched)
        except Exception as e:
            logger.error("Schedule loop error: %s", e)
        await asyncio.sleep(30)
