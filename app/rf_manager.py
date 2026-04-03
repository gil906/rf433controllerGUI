"""
RF 433 MHz Manager — gpiod v2 backend for Raspberry Pi 5.
Multi-strategy decoder with code frequency analysis.
"""

import threading
import time
import os
import logging
import statistics
from collections import deque, Counter

logger = logging.getLogger(__name__)

RF_PROTOCOLS = {
    1: {"pulselength": 350, "sync": [1, 31], "zero": [1, 3], "one": [3, 1], "name": "Standard (rc-switch)"},
    2: {"pulselength": 650, "sync": [1, 10], "zero": [1, 2], "one": [2, 1], "name": "Long pulse"},
    3: {"pulselength": 100, "sync": [30, 71], "zero": [4, 11], "one": [9, 6], "name": "Short pulse"},
    4: {"pulselength": 380, "sync": [1, 6], "zero": [1, 3], "one": [3, 1], "name": "Garage door"},
    5: {"pulselength": 500, "sync": [6, 14], "zero": [1, 2], "one": [2, 1], "name": "Medium pulse"},
    # Dooya/Kincmo AC2100 blinds — 1:2 ratio, various sync patterns
    6: {"pulselength": 340, "sync": [1, 12], "zero": [1, 2], "one": [2, 1], "name": "Dooya (sync 12)"},
    7: {"pulselength": 340, "sync": [1, 10], "zero": [1, 2], "one": [2, 1], "name": "Dooya (sync 10)"},
    8: {"pulselength": 360, "sync": [1, 14], "zero": [1, 2], "one": [2, 1], "name": "Dooya (sync 14)"},
    9: {"pulselength": 330, "sync": [1, 8], "zero": [1, 2], "one": [2, 1], "name": "Kincmo (sync 8)"},
    10: {"pulselength": 350, "sync": [1, 12], "zero": [1, 3], "one": [3, 1], "name": "Dooya (1:3 ratio)"},
}

GPIOD_OK = False
try:
    import gpiod
    from gpiod.line import Direction, Value, Edge, Bias
    GPIOD_OK = True
    logger.info("gpiod v%s loaded", gpiod.__version__)
except ImportError:
    logger.warning("gpiod not available")


def _busy_wait_us(us):
    """Microsecond-accurate busy-wait. time.sleep has ~55µs error on Pi 5."""
    end = time.perf_counter() + us / 1_000_000
    while time.perf_counter() < end:
        pass


class GpiodTransmitter:
    def __init__(self, chip_path, gpio):
        self.chip_path = chip_path
        self.gpio = gpio
        self._req = None

    def open(self):
        self._req = gpiod.request_lines(
            self.chip_path, consumer="rf433tx",
            config={self.gpio: gpiod.LineSettings(
                direction=Direction.OUTPUT, output_value=Value.INACTIVE)})

    def transmit(self, code, protocol=1, pulselength=350, repeat=10, bit_length=0):
        if not self._req:
            raise RuntimeError("TX not opened")
        proto = RF_PROTOCOLS.get(protocol, RF_PROTOCOLS[1])
        pl = pulselength or proto["pulselength"]
        # Auto-detect bit length from code value if not specified
        if bit_length <= 0:
            if code <= 0:
                bit_length = 24
            else:
                bit_length = max(24, code.bit_length())
                # Round up to common sizes: 24, 28, 32, 40, 48
                for common in [24, 28, 32, 40, 48, 64]:
                    if bit_length <= common:
                        bit_length = common
                        break
        logger.info("TX: code=%d (0x%X) proto=%d pl=%d bits=%d repeat=%d",
                     code, code, protocol, pl, bit_length, repeat)
        set_val = self._req.set_value
        gpio = self.gpio
        for _ in range(repeat):
            # Send sync first (some protocols expect sync before data)
            set_val(gpio, Value.ACTIVE)
            _busy_wait_us(pl * proto["sync"][0])
            set_val(gpio, Value.INACTIVE)
            _busy_wait_us(pl * proto["sync"][1])
            # Send data bits MSB first
            for i in range(bit_length - 1, -1, -1):
                bit = proto["one"] if (code >> i) & 1 else proto["zero"]
                set_val(gpio, Value.ACTIVE)
                _busy_wait_us(pl * bit[0])
                set_val(gpio, Value.INACTIVE)
                _busy_wait_us(pl * bit[1])
        set_val(gpio, Value.INACTIVE)
        return True

    def raw_transmit(self, pulses, repeat=5):
        """Replay raw pulse train. pulses = list of (state, duration_us)."""
        if not self._req:
            raise RuntimeError("TX not opened")
        set_val = self._req.set_value
        gpio = self.gpio
        logger.info("TX raw: %d pulses, repeat=%d", len(pulses), repeat)
        for _ in range(repeat):
            for state, dur_us in pulses:
                set_val(gpio, Value.ACTIVE if state else Value.INACTIVE)
                _busy_wait_us(dur_us)
            set_val(gpio, Value.INACTIVE)
            _busy_wait_us(10000)  # 10ms gap between repeats
        set_val(gpio, Value.INACTIVE)
        return True

    def close(self):
        if self._req:
            try:
                self._req.set_value(self.gpio, Value.INACTIVE)
                self._req.release()
            except Exception:
                pass
            self._req = None


class GpiodReceiver:
    """Edge-detection 433MHz receiver with multi-strategy decoding."""

    def __init__(self, chip_path, gpio):
        self.chip_path = chip_path
        self.gpio = gpio
        self._req = None
        self.rx_code = 0
        self.rx_code_timestamp = 0
        self.rx_proto = 0
        self.rx_pulselength = 0
        self._running = False
        self._thread = None
        self._edge_count = 0
        self._edges_buf = []
        self._last_edge_ns = 0
        # For frequency analysis
        self._recent_codes = deque(maxlen=200)
        # Sniff mode
        self.sniff_active = False
        self._sniff_packets = deque(maxlen=50)
        self._raw_edges_sniff = deque(maxlen=20000)
        # Noise baseline & spike detection
        self._noise_baseline = Counter()
        self._baseline_window = deque(maxlen=500)
        self._signal_codes = Counter()
        self._burst_tracker = {}  # code -> [timestamps]
        self._detected_remotes = []
        self._last_proto = 1
        self._last_pulse = 350
        # Configurable thresholds
        self.sync_gap_min_us = 3000
        self.sync_gap_max_us = 50000
        self.min_edges_per_packet = 20

    def open(self):
        self._req = gpiod.request_lines(
            self.chip_path, consumer="rf433rx",
            config={self.gpio: gpiod.LineSettings(
                direction=Direction.INPUT,
                edge_detection=Edge.BOTH,
                bias=Bias.PULL_UP)})

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._edge_loop, daemon=True)
        self._thread.start()

    def _edge_loop(self):
        while self._running:
            try:
                if self._req.wait_edge_events(timeout=0.5):
                    events = self._req.read_edge_events()
                    for ev in events:
                        self._edge_count += 1
                        now_ns = ev.timestamp_ns
                        is_rising = ev.event_type == gpiod.EdgeEvent.Type.RISING_EDGE
                        if self._last_edge_ns == 0:
                            self._last_edge_ns = now_ns
                            continue
                        dur_us = (now_ns - self._last_edge_ns) / 1000
                        self._last_edge_ns = now_ns

                        # Sniff mode: record raw edges
                        if self.sniff_active:
                            self._raw_edges_sniff.append({
                                "t": now_ns / 1e9,
                                "level": 1 if is_rising else 0,
                                "dur_us": round(dur_us),
                            })

                        if dur_us > self.sync_gap_max_us:
                            # Very long gap — reset, probably just silence
                            self._edges_buf = []
                        elif dur_us > self.sync_gap_min_us:
                            # Sync gap — try to decode the accumulated edges
                            if len(self._edges_buf) >= self.min_edges_per_packet:
                                self._try_decode_packet(self._edges_buf, dur_us)
                            self._edges_buf = []
                        else:
                            self._edges_buf.append((1 if is_rising else 0, dur_us))
                            # Safety limit
                            if len(self._edges_buf) > 500:
                                self._edges_buf = self._edges_buf[-200:]
            except Exception as exc:
                if self._running:
                    logger.error("RX edge error: %s", exc)
                    time.sleep(0.1)

    def _try_decode_packet(self, edges, sync_dur):
        """Try multiple decode strategies on a packet."""
        results = []

        # Strategy 1: Pair consecutive edges and use ratio decode
        for bit_count_expect in [24, 28, 32, 40, 16]:
            code = self._decode_ratio(edges, bit_count_expect)
            if code and code > 100:
                results.append(code)

        # Strategy 2: Protocol-specific timing
        for pnum, proto in RF_PROTOCOLS.items():
            code = self._decode_protocol(edges, proto)
            if code and code > 100:
                results.append(code)

        # Strategy 3: Duration-threshold decode (adaptive)
        code = self._decode_adaptive(edges)
        if code and code > 100:
            results.append(code)

        if not results:
            return

        now = time.time()
        unique = list(set(results))

        # Track in rolling baseline (always, even when not sniffing)
        for code in unique:
            self._baseline_window.append(code)
            # Burst tracking: store timestamps per code
            if code not in self._burst_tracker:
                self._burst_tracker[code] = deque(maxlen=30)
            self._burst_tracker[code].append(now)

        # Record for frequency analysis
        for code in results:
            self._recent_codes.append(code)

        if self.sniff_active:
            for code in unique:
                self._signal_codes[code] += 1
            self._sniff_packets.append({
                "timestamp": now,
                "edge_count": len(edges),
                "sync_us": round(sync_dur),
                "candidates": unique,
                "edges_sample": [(e[0], round(e[1])) for e in edges[:60]],
            })

        # Auto-detect remotes: find burst codes (many hits in short window)
        self._check_for_remote_burst(unique, now)

        # Pick the best code: most frequent in recent history
        best = self._pick_best_code(results)
        if best:
            self.rx_code = best["code"]
            self.rx_code_timestamp = time.time()
            self.rx_proto = best.get("protocol", 1)
            self.rx_pulselength = best.get("pulselength", 350)
            self._last_proto = self.rx_proto
            self._last_pulse = self.rx_pulselength

    def _check_for_remote_burst(self, codes, now):
        """Detect remote button press = same code appearing many times in <2s."""
        # Periodic cleanup: remove stale codes older than 30s
        if len(self._burst_tracker) > 200:
            stale = [c for c, ts in self._burst_tracker.items()
                     if not ts or now - ts[-1] > 30]
            for c in stale:
                del self._burst_tracker[c]
        for code in codes:
            ts_list = self._burst_tracker.get(code)
            if not ts_list:
                continue
            # Count hits in last 2 seconds
            recent = [t for t in ts_list if now - t < 2.0]
            if len(recent) >= 4:
                # This code appeared 4+ times in 2s — likely a real remote
                noise_count = self._noise_baseline.get(code, 0)
                total_count = self._recent_codes.count(code)
                confidence = min(1.0, len(recent) * 0.15)
                if noise_count > 0:
                    spike = total_count / max(noise_count, 0.5)
                    confidence = min(1.0, confidence + (spike * 0.05))
                is_new = not any(d["code"] == code for d in self._detected_remotes)
                if is_new:
                    self._detected_remotes.append({
                        "code": code,
                        "count": total_count,
                        "burst_count": len(recent),
                        "noise_baseline": noise_count,
                        "confidence": round(confidence, 2),
                        "is_remote": True,
                        "protocol": getattr(self, '_last_proto', 1),
                        "pulselength": getattr(self, '_last_pulse', 350),
                        "detected_at": now,
                    })
                    logger.info("Remote detected! code=%d burst=%d conf=%.0f%%", code, len(recent), confidence * 100)
                else:
                    for d in self._detected_remotes:
                        if d["code"] == code:
                            d["burst_count"] = max(d["burst_count"], len(recent))
                            d["count"] = max(d["count"], total_count)
                            d["confidence"] = round(max(d["confidence"], confidence), 2)
                            d["detected_at"] = now

    def update_noise_baseline(self):
        """Snapshot current code frequencies as the noise floor."""
        self._noise_baseline = Counter(self._baseline_window)
        return dict(self._noise_baseline.most_common(20))

    def get_detected_remotes(self):
        """Return auto-detected remote codes sorted by confidence."""
        now = time.time()
        # Keep detections for 5 minutes
        self._detected_remotes = [
            d for d in self._detected_remotes if now - d["detected_at"] < 300
        ]
        # Also include high-frequency codes from smart analysis
        analysis = self.get_smart_analysis()
        existing_codes = {d["code"] for d in self._detected_remotes}
        for a in analysis:
            if a["code"] not in existing_codes and a["is_likely_remote"]:
                self._detected_remotes.append({
                    "code": a["code"],
                    "count": a["signal_count"],
                    "burst_count": 0,
                    "noise_baseline": a["noise_count"],
                    "confidence": round(min(1.0, a["spike_ratio"] * 0.1), 2),
                    "is_remote": True,
                    "protocol": self._last_proto,
                    "pulselength": self._last_pulse,
                    "detected_at": now,
                })
        return sorted(self._detected_remotes, key=lambda x: -x["confidence"])

    def get_smart_analysis(self):
        """Return analysis comparing signal codes vs noise baseline."""
        noise = self._noise_baseline
        signal = Counter(self._recent_codes)
        analysis = []
        for code, count in signal.most_common(30):
            noise_count = noise.get(code, 0)
            spike_ratio = count / max(noise_count, 0.5)
            analysis.append({
                "code": code,
                "signal_count": count,
                "noise_count": noise_count,
                "spike_ratio": round(spike_ratio, 1),
                "is_likely_remote": spike_ratio > 3 and count >= 3,
            })
        return analysis

    def _decode_ratio(self, edges, expected_bits):
        """Pair edges and decode using hi/(hi+lo) ratio."""
        pairs = []
        for i in range(0, len(edges) - 1, 2):
            pairs.append((edges[i][1], edges[i + 1][1]))
        if len(pairs) < expected_bits - 2:
            return None
        code = 0
        bits = 0
        for hi, lo in pairs[:expected_bits]:
            total = hi + lo
            if total < 100:
                continue
            ratio = hi / total
            if 0.6 < ratio < 0.95:
                code = (code << 1) | 1
                bits += 1
            elif 0.05 < ratio < 0.4:
                code = (code << 1) | 0
                bits += 1
            elif 0.4 <= ratio <= 0.6:
                # Ambiguous — could go either way, but let's try
                code = (code << 1) | (1 if ratio > 0.5 else 0)
                bits += 1
            else:
                return None
        return code if bits >= 16 else None

    def _decode_protocol(self, edges, proto):
        """Decode using specific protocol timing expectations."""
        pl = proto["pulselength"]
        tolerance = 0.6  # 60% tolerance

        pairs = []
        for i in range(0, len(edges) - 1, 2):
            pairs.append((edges[i][1], edges[i + 1][1]))
        if len(pairs) < 16:
            return None

        code = 0
        bits = 0
        for hi, lo in pairs:
            # Expected zero: hi = pl*zero[0], lo = pl*zero[1]
            zero_hi = pl * proto["zero"][0]
            zero_lo = pl * proto["zero"][1]
            one_hi = pl * proto["one"][0]
            one_lo = pl * proto["one"][1]

            zero_match = (abs(hi - zero_hi) < zero_hi * tolerance and
                          abs(lo - zero_lo) < zero_lo * tolerance)
            one_match = (abs(hi - one_hi) < one_hi * tolerance and
                         abs(lo - one_lo) < one_lo * tolerance)

            if one_match and not zero_match:
                code = (code << 1) | 1
                bits += 1
            elif zero_match and not one_match:
                code = (code << 1) | 0
                bits += 1
            elif one_match and zero_match:
                # Both match — use ratio
                total = hi + lo
                code = (code << 1) | (1 if hi / total > 0.5 else 0)
                bits += 1
            else:
                if bits >= 16:
                    break
                return None
        return code if bits >= 16 else None

    def _decode_adaptive(self, edges):
        """Cluster edge durations to find short/long, then decode."""
        durations = [e[1] for e in edges if 50 < e[1] < 3000]
        if len(durations) < 32:
            return None

        # Simple 2-means clustering
        durations.sort()
        mid = len(durations) // 2
        short_vals = durations[:mid]
        long_vals = durations[mid:]
        if not short_vals or not long_vals:
            return None

        short_mean = statistics.mean(short_vals)
        long_mean = statistics.mean(long_vals)
        threshold = (short_mean + long_mean) / 2

        if long_mean < short_mean * 1.5:
            return None

        # Pair and decode
        pairs = []
        for i in range(0, len(edges) - 1, 2):
            pairs.append((edges[i][1], edges[i + 1][1]))

        code = 0
        bits = 0
        for hi, lo in pairs:
            if hi < 50 or lo < 50:
                continue
            if hi > threshold and lo < threshold:
                code = (code << 1) | 1
                bits += 1
            elif hi < threshold and lo > threshold:
                code = (code << 1) | 0
                bits += 1
            else:
                if bits >= 16:
                    break
                continue
        return code if bits >= 16 else None

    def _pick_best_code(self, new_candidates):
        """Find the most frequent code in recent history."""
        if not new_candidates:
            return None
        counter = Counter(self._recent_codes)
        # Boost candidates that appear in this packet
        for c in new_candidates:
            counter[c] = counter.get(c, 0) + 2

        best_code, best_count = counter.most_common(1)[0]
        if best_count >= 2 and best_code in new_candidates:
            return {"code": best_code, "frequency": best_count}
        # Fallback: if nothing repeats, use first candidate from this packet
        if new_candidates:
            return {"code": new_candidates[0], "frequency": 1}
        return None

    def get_code_frequencies(self, top=20):
        """Return most frequent recently-seen codes with noise comparison."""
        counter = Counter(self._recent_codes)
        results = []
        for code, cnt in counter.most_common(top):
            noise = self._noise_baseline.get(code, 0)
            spike = cnt / max(noise, 0.5)
            results.append({
                "code": code, "count": cnt,
                "noise_count": noise, "spike_ratio": round(spike, 1),
                "is_likely_remote": spike > 3 and cnt >= 3,
            })
        return results

    def get_sniff_frequencies(self, top=30):
        """Return codes captured ONLY during the sniff session, ranked by count."""
        results = []
        for code, cnt in self._signal_codes.most_common(top):
            noise = self._noise_baseline.get(code, 0)
            spike = cnt / max(noise, 0.5)
            results.append({
                "code": code, "count": cnt,
                "noise_count": noise, "spike_ratio": round(spike, 1),
                "is_likely_remote": spike > 3 and cnt >= 3,
            })
        return results

    def get_sniff_data(self):
        return {
            "packets": list(self._sniff_packets),
            "raw_edge_count": len(self._raw_edges_sniff),
            "detected_remotes": self.get_detected_remotes(),
            "smart_analysis": self.get_smart_analysis(),
        }

    def clear_sniff(self):
        self._sniff_packets.clear()
        self._raw_edges_sniff.clear()
        self._recent_codes.clear()
        self._signal_codes.clear()
        self._detected_remotes.clear()
        self._burst_tracker.clear()

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)

    def close(self):
        self.stop()
        if self._req:
            try:
                self._req.release()
            except Exception:
                pass
            self._req = None

    @property
    def edge_count(self):
        return self._edge_count


class RFManager:
    def __init__(self, rx_gpio=27, tx_gpio=17, gpiochip=0, db=None):
        self.rx_gpio = rx_gpio
        self.tx_gpio = tx_gpio
        self.gpiochip = gpiochip
        self.chip_path = f"/dev/gpiochip{gpiochip}"
        self.db = db
        self.running = False
        self.backend_name = "mock"
        self._signal_buffer = deque(maxlen=5000)
        self._rx_thread = None
        self._receiver = None
        self._transmitter = None
        self._tx_lock = threading.Lock()
        self._last_signal = None
        self._auto_relay = False
        self._receiver_enabled = True
        self._antennas_enabled = True
        self._antenna_auto_shutdown_sec = 0
        self._dedup_window_sec = 0.4
        self._last_activity_ts = time.time()
        self._init_errors = []
        # Hardware connection detection
        self._hw_connected = None  # None = unknown (startup grace period)
        self._hw_last_edge_count = 0
        self._hw_last_check_time = 0
        self._hw_check_interval = 30  # seconds

    def start_receiver(self):
        if self.running:
            return
        self.running = True
        self._init_gpio()
        if self._receiver and self.backend_name != "mock" and not self._receiver._running:
            self._receiver.start()
        self._rx_thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._rx_thread.start()
        logger.info("RF Manager started (backend=%s chip=%s)", self.backend_name, self.chip_path)

    def _init_gpio(self):
        self._init_errors = []
        if not GPIOD_OK:
            self._init_errors.append("gpiod library not installed")
            self.backend_name = "mock"
            return
        if not os.path.exists(self.chip_path):
            self._init_errors.append(f"{self.chip_path} not found")
            self.backend_name = "mock"
            return
        self.backend_name = "gpiod"
        if not self._antennas_enabled:
            self._shutdown_antennas()
            return
        self._ensure_antennas_awake()
        if not (self._transmitter or self._receiver):
            self.backend_name = "mock"

    def stop(self):
        self.running = False
        self._shutdown_antennas()

    def _touch_activity(self):
        self._last_activity_ts = time.time()

    def _shutdown_antennas(self):
        if self._receiver:
            try:
                self._receiver.close()
            except Exception:
                pass
            self._receiver = None
        with self._tx_lock:
            if self._transmitter:
                try:
                    self._transmitter.close()
                except Exception:
                    pass
                self._transmitter = None

    def _ensure_antennas_awake(self):
        if not GPIOD_OK:
            self.backend_name = "mock"
            return
        if not os.path.exists(self.chip_path):
            self.backend_name = "mock"
            return
        self.backend_name = "gpiod"
        if not self._transmitter:
            try:
                self._transmitter = GpiodTransmitter(self.chip_path, self.tx_gpio)
                self._transmitter.open()
                logger.info("TX opened on %s GPIO %d", self.chip_path, self.tx_gpio)
            except Exception as exc:
                self._init_errors.append(f"TX (GPIO {self.tx_gpio}): {exc}")
                self._transmitter = None
        if self._receiver_enabled and not self._receiver:
            try:
                self._receiver = GpiodReceiver(self.chip_path, self.rx_gpio)
                self._receiver.open()
                logger.info("RX opened on %s GPIO %d", self.chip_path, self.rx_gpio)
                if self.running:
                    self._receiver.start()
            except Exception as exc:
                self._init_errors.append(f"RX (GPIO {self.rx_gpio}): {exc}")
                self._receiver = None
        if self._receiver and self.running and not self._receiver._running:
            self._receiver.start()

    def _poll_loop(self):
        last_ts = None
        last_code_time = 0
        self._hw_last_check_time = time.time()
        self._hw_last_edge_count = self._receiver.edge_count if self._receiver else 0
        while self.running:
            now = time.time()
            if (
                self._antennas_enabled
                and self._antenna_auto_shutdown_sec > 0
                and now - self._last_activity_ts >= self._antenna_auto_shutdown_sec
            ):
                logger.info("Auto-shutdown antennas after %ds inactivity", self._antenna_auto_shutdown_sec)
                self.set_antennas_enabled(False)

            # Periodic hardware connection check
            if now - self._hw_last_check_time >= self._hw_check_interval:
                self._check_hardware_connection(now)

            if self._receiver and self._receiver_enabled:
                if self._receiver.rx_code_timestamp != last_ts:
                    last_ts = self._receiver.rx_code_timestamp
                    code = self._receiver.rx_code
                    protocol = self._receiver.rx_proto
                    pulselength = self._receiver.rx_pulselength
                    now = time.time()

                    if code <= 0:
                        time.sleep(0.01)
                        continue
                    if now - last_code_time < self._dedup_window_sec and code == (self._last_signal or {}).get("code"):
                        time.sleep(0.01)
                        continue
                    last_code_time = now

                    signal = {
                        "type": "rx", "code": code, "protocol": protocol,
                        "pulselength": pulselength, "timestamp": now,
                    }
                    match = self.db.find_blind_by_code(code) if self.db else None
                    if match:
                        signal["matched_blind"] = match["name"]
                        signal["matched_action"] = match["action"]
                        signal["matched_blind_id"] = match["id"]
                    if self.db:
                        self.db.log_signal("rx", code, protocol, pulselength,
                                           match["id"] if match else None,
                                           match["action"] if match else None)
                    self._signal_buffer.append(signal)
                    self._last_signal = signal
                    self._touch_activity()
                    if self._auto_relay:
                        self.transmit(code, protocol, pulselength, repeat=5)
            time.sleep(0.01)

    def _check_hardware_connection(self, now):
        """Compare edge count delta to determine if RF hardware is connected."""
        if self._receiver and self._receiver_enabled and self._antennas_enabled:
            current_edges = self._receiver.edge_count
            delta = current_edges - self._hw_last_edge_count
            prev_status = self._hw_connected
            self._hw_connected = delta > 0
            self._hw_last_edge_count = current_edges
            if prev_status is not None and prev_status != self._hw_connected:
                logger.info("RF hardware %s (edge delta=%d over %ds)",
                            "connected" if self._hw_connected else "disconnected",
                            delta, self._hw_check_interval)
        elif not self._antennas_enabled:
            # Antennas are off — can't determine connection status
            self._hw_connected = None
        else:
            self._hw_connected = False
        self._hw_last_check_time = now

    @property
    def hardware_connected(self):
        """True if RF modules appear connected, False if not, None if unknown."""
        return self._hw_connected

    def transmit(self, code, protocol=1, pulselength=350, repeat=10, bit_length=0):
        if not self._antennas_enabled:
            self.set_antennas_enabled(True)
        else:
            self._ensure_antennas_awake()

        signal = {
            "type": "tx", "code": code, "protocol": protocol,
            "pulselength": pulselength, "timestamp": time.time(), "repeat": repeat,
        }
        with self._tx_lock:
            if self._transmitter and self.backend_name != "mock":
                try:
                    signal["success"] = bool(
                        self._transmitter.transmit(code, protocol, pulselength, repeat, bit_length))
                except Exception as exc:
                    signal["error"] = str(exc)
                    signal["success"] = False
            else:
                signal["mock"] = True
                signal["success"] = True
        signal["backend"] = self.backend_name
        if self.db:
            self.db.log_signal("tx", code, protocol, pulselength)
        self._signal_buffer.append(signal)
        self._last_signal = signal
        self._touch_activity()
        return signal

    # ── sniff mode ────────────────────────────────────────────
    def start_sniff(self):
        if not self._antennas_enabled:
            self.set_antennas_enabled(True)
        else:
            self._ensure_antennas_awake()
        if self._receiver:
            self._receiver.clear_sniff()
            self._receiver.sniff_active = True
            self._touch_activity()
            return {"status": "sniffing"}
        return {"error": "receiver not available"}

    def stop_sniff(self):
        if self._receiver:
            self._receiver.sniff_active = False
            data = self._receiver.get_sniff_data()
            # Use the sniff-specific counter for final results (not rolling recent_codes)
            freqs = self._receiver.get_sniff_frequencies()
            return {"status": "stopped", "data": data, "frequencies": freqs}
        return {"error": "receiver not available"}

    def get_sniff_status(self):
        if self._receiver:
            return {
                "active": self._receiver.sniff_active,
                "data": self._receiver.get_sniff_data(),
                "frequencies": self._receiver.get_code_frequencies(),
                "edge_count": self._receiver.edge_count,
            }
        return {"active": False, "error": "no receiver"}

    def calibrate_noise(self):
        """Take a snapshot of current noise as baseline."""
        if self._receiver:
            baseline = self._receiver.update_noise_baseline()
            return {"status": "calibrated", "noise_codes": len(baseline), "top_noise": list(baseline.items())[:10]}
        return {"error": "no receiver"}

    def get_detected_remotes(self):
        if self._receiver:
            remotes = self._receiver.get_detected_remotes()
            analysis = self._receiver.get_smart_analysis()
            return {"remotes": remotes, "analysis": analysis}
        return {"remotes": [], "analysis": []}

    def get_code_frequencies(self, top=20):
        if self._receiver:
            return self._receiver.get_code_frequencies(top)
        return []

    # ── raw signal capture & replay ──────────────────────────────
    def capture_raw_signal(self, duration=5):
        """Capture raw edges, find repeating patterns, return clean pulse train."""
        if not self._antennas_enabled:
            self.set_antennas_enabled(True)
        else:
            self._ensure_antennas_awake()
        if not self._receiver or not self._receiver._req:
            return {"error": "receiver not available"}

        # Temporarily stop the receiver thread (need exclusive access to gpiod)
        was_running = self._receiver._running
        self._receiver._running = False
        if self._receiver._thread:
            self._receiver._thread.join(timeout=2)
        time.sleep(0.05)
        # Drain any pending events
        try:
            if self._receiver._req.wait_edge_events(timeout=0.01):
                self._receiver._req.read_edge_events()
        except Exception:
            pass

        try:
            req = self._receiver._req
            gpio = self.rx_gpio

            # Capture raw edges
            edges = []
            start = time.monotonic()
            start_ns = time.monotonic_ns()
            while time.monotonic() - start < duration:
                if req.wait_edge_events(timeout=0.05):
                    for ev in req.read_edge_events():
                        edges.append((ev.timestamp_ns, 1 if ev.event_type == gpiod.line.Edge.RISING else 0))

            if len(edges) < 20:
                return {"error": f"Only {len(edges)} edges captured", "edges": len(edges)}

            # Convert to intervals
            intervals = []
            for i in range(1, len(edges)):
                dt_us = (edges[i][0] - edges[i-1][0]) / 1000.0
                intervals.append((dt_us, edges[i][1]))

            # Find signal bursts using fine-grained windowing (50ms windows)
            edge_times_rel = [(e[0] - edges[0][0]) / 1e9 for e in edges]
            windows = {}
            for t in edge_times_rel:
                w = int(t / 0.05)
                windows[w] = windows.get(w, 0) + 1
            avg_rate = statistics.mean(windows.values()) if windows else 0

            # Baseline noise: find 10ms windows with typical activity
            window_rates = sorted(windows.values())
            baseline_p50 = window_rates[len(window_rates) // 2] if window_rates else 0
            baseline_p75 = window_rates[int(len(window_rates) * 0.75)] if window_rates else 0

            # Look for sync gaps > 3ms and extract packets
            sync_gaps = [(i, iv[0]) for i, iv in enumerate(intervals) if iv[0] > 3000]
            
            # Try to find repeating packets between sync gaps
            packet_hashes = {}  # hash -> [(start_idx, pulses)]
            raw_packets = []
            
            for gi in range(len(sync_gaps) - 1):
                s_idx = sync_gaps[gi][0] + 1
                e_idx = sync_gaps[gi + 1][0]
                pkt_ivs = intervals[s_idx:e_idx]
                if len(pkt_ivs) < 20 or len(pkt_ivs) > 200:
                    continue
                
                # Quantize to 50µs bins for pattern matching
                quant = tuple(round(iv[0] / 50) for iv in pkt_ivs)
                # Use a loose hash: quantize further and take length
                loose_key = (len(pkt_ivs), sum(1 for q in quant if q > 10))
                
                if loose_key not in packet_hashes:
                    packet_hashes[loose_key] = []
                packet_hashes[loose_key].append({
                    "start": s_idx,
                    "end": e_idx,
                    "sync_gap": sync_gaps[gi][1],
                    "intervals": [(round(iv[0]), iv[1]) for iv in pkt_ivs],
                    "quant": quant,
                })

            # Find the most repeated packet structure
            best_group = None
            best_count = 0
            for key, pkts in packet_hashes.items():
                if len(pkts) > best_count:
                    best_count = len(pkts)
                    best_group = pkts

            result = {
                "total_edges": len(edges),
                "duration": duration,
                "edge_rate": len(edges) / duration,
                "sync_gaps": len(sync_gaps),
                "baseline_edges_per_50ms": round(baseline_p50, 1),
                "packet_groups": len(packet_hashes),
                "best_repeat_count": best_count,
            }

            if best_group and best_count >= 2:
                # Build raw pulse train from the best (middle) packet
                mid = best_group[len(best_group) // 2]
                sync_us = round(mid["sync_gap"])
                
                # Build pulse train: start with sync, then data
                pulses = [(1, sync_us)]  # sync HIGH
                for dur_us, is_rising in mid["intervals"]:
                    # The interval ends at a rising or falling edge
                    # If next edge is rising, current interval was LOW
                    pulses.append((0 if is_rising else 1, dur_us))
                
                result["raw_pulses"] = pulses
                result["pulse_count"] = len(pulses)
                result["packet_duration_us"] = sum(p[1] for p in pulses)
                
                # Also try protocol-aware decode
                pkt_ivs = [iv[0] for iv in mid["intervals"]]
                short_p = [x for x in pkt_ivs if 150 < x < 600]
                long_p = [x for x in pkt_ivs if 600 < x < 2000]
                if short_p and long_p:
                    result["short_pulse_mean"] = round(statistics.mean(short_p))
                    result["long_pulse_mean"] = round(statistics.mean(long_p))
                    result["ratio"] = round(statistics.mean(long_p) / statistics.mean(short_p), 1)
                
                result["status"] = "captured"
                logger.info("Raw capture: found repeating packet (%dx), %d pulses",
                            best_count, len(pulses))
            else:
                # Fallback: try auto-correlation on the full edge stream
                # Look for periodicity in edge timestamps
                result["status"] = "no_clear_repeat"
                result["hint"] = "No repeating packet found. Try pressing remote more times, or hold button continuously."
                
                # Still return the raw edge data for analysis
                result["edge_histogram"] = {}
                for iv in intervals:
                    bucket = round(iv[0] / 25) * 25
                    if bucket <= 3000:
                        result["edge_histogram"][str(bucket)] = result["edge_histogram"].get(str(bucket), 0) + 1

            return result

        except Exception as exc:
            logger.error("Raw capture error: %s", exc)
            return {"error": str(exc)}
        finally:
            # MUST restart the receiver thread (stopping it kills the thread)
            if was_running:
                if self._receiver._thread:
                    self._receiver._thread.join(timeout=2)
                self._receiver.start()
                logger.info("Receiver thread restarted after raw capture")

    def raw_replay(self, pulses, repeat=8):
        """Replay a raw pulse train captured from capture_raw_signal."""
        if not self._antennas_enabled:
            self.set_antennas_enabled(True)
        else:
            self._ensure_antennas_awake()
        if not self._transmitter:
            return {"error": "transmitter not available"}
        with self._tx_lock:
            try:
                success = self._transmitter.raw_transmit(pulses, repeat)
                return {"status": "transmitted", "pulses": len(pulses), "repeat": repeat}
            except Exception as exc:
                return {"error": str(exc)}

    # ── diagnostics ───────────────────────────────────────────
    def diagnose(self):
        diag = {
            "backend": self.backend_name,
            "gpiochip": self.chip_path,
            "init_errors": self._init_errors,
            "receiver_running": self.running,
            "receiver_enabled": self._receiver_enabled,
            "antennas_enabled": self._antennas_enabled,
            "antenna_auto_shutdown_sec": self._antenna_auto_shutdown_sec,
            "auto_relay": self._auto_relay,
            "rx_gpio": self.rx_gpio,
            "tx_gpio": self.tx_gpio,
            "rx_edge_count": self._receiver.edge_count if self._receiver else 0,
            "tx_ready": self._transmitter is not None,
            "rx_ready": self._receiver is not None,
            "hardware_connected": self._hw_connected,
            "gpiod_available": GPIOD_OK,
            "gpiod_version": getattr(gpiod, "__version__", "?") if GPIOD_OK else None,
            "pi_model": self._read_pi_model(),
            "cpu_info": self._read_cpu_model(),
            "paths": {},
        }
        for p in [self.chip_path, "/dev/gpiomem", "/proc/device-tree", "/proc/device-tree/model"]:
            diag["paths"][p] = os.path.exists(p)
        chips = []
        if GPIOD_OK:
            for f in sorted(os.listdir("/dev")):
                if f.startswith("gpiochip"):
                    cp = f"/dev/{f}"
                    info = {"path": cp}
                    try:
                        with gpiod.Chip(cp) as c:
                            ci = c.get_info()
                            info["label"] = ci.label
                            info["num_lines"] = ci.num_lines
                    except Exception as exc:
                        info["error"] = str(exc)
                    chips.append(info)
        diag["gpiochips"] = chips
        return diag

    def test_rx_activity(self, duration=3):
        results = {"duration": duration}
        if self._receiver:
            before = self._receiver.edge_count
            time.sleep(duration)
            after = self._receiver.edge_count
            delta = after - before
            results["method"] = "gpiod_edge_events"
            results["edge_transitions"] = delta
            results["activity_detected"] = delta > 5
        else:
            results["method"] = "none"
            results["error"] = "Receiver not initialized"
            results["activity_detected"] = False
        return results

    def test_tx(self):
        return self.transmit(code=1234567, protocol=1, pulselength=350, repeat=3)

    def loopback_test(self, timeout=4):
        """TX a known code and check if RX decodes it. Proves decode pipeline."""
        if not self._antennas_enabled:
            self.set_antennas_enabled(True)
        else:
            self._ensure_antennas_awake()
        if not self._transmitter or not self._receiver:
            return {"success": False, "error": "TX or RX not available"}
        test_code = 5592405  # 0x555555 — easy pattern
        # Clear recent codes and remember start
        self._receiver._recent_codes.clear()
        before_ts = self._receiver.rx_code_timestamp
        before_edge = self._receiver.edge_count
        # Transmit with high repeat count to ensure reception
        self.transmit(test_code, protocol=1, pulselength=350, repeat=20)
        # Wait and check if receiver got it
        time.sleep(min(timeout, 4))
        after_edge = self._receiver.edge_count
        got_code = self._receiver.rx_code
        got_ts = self._receiver.rx_code_timestamp
        new_codes = list(self._receiver._recent_codes)
        found = test_code in new_codes or got_code == test_code
        return {
            "success": found,
            "test_code": test_code,
            "received_code": got_code if got_ts != before_ts else None,
            "new_edges": after_edge - before_edge,
            "codes_seen": len(new_codes),
            "unique_codes": list(set(new_codes))[:20],
            "match": found,
        }

    def dooya_pair(self, address=None, command="down", protocols=None):
        """Attempt Dooya motor pairing by continuously transmitting a command.
        
        Dooya pairing: power-cycle motor, then send DOWN within 15 seconds.
        Motor jogs to confirm. Uses all Dooya protocol variants if not specified.
        """
        if not self._antennas_enabled:
            self.set_antennas_enabled(True)
        else:
            self._ensure_antennas_awake()
        if not self._transmitter:
            return {"error": "transmitter not available"}
        if address is None:
            import random
            address = random.randint(0x100000, 0xFFFFF0)
        # Dooya commands (common patterns)
        commands = {
            "up":   [0x11, 0x01, 0x88, 0x80],
            "down": [0x33, 0x03, 0xCC, 0xC0],
            "stop": [0x55, 0x05, 0xAA, 0xA0],
        }
        cmd_list = commands.get(command, commands["down"])
        proto_list = protocols or [6, 7, 8, 9, 10]
        pulse_list = [320, 330, 340, 350, 360]
        bit_lengths = [24, 28, 32, 40]
        results = []
        for proto in proto_list:
            for pl in pulse_list:
                for bl in bit_lengths:
                    for cmd in cmd_list:
                        code = (address << 8 | cmd) if bl > 24 else (address >> 8 << 8 | cmd)
                        code = code & ((1 << bl) - 1)  # mask to bit length
                        try:
                            self._transmitter.transmit(code, proto, pl, repeat=8, bit_length=bl)
                            results.append({"code": code, "proto": proto, "pl": pl, "bits": bl})
                        except Exception as e:
                            logger.error("Pair TX error: %s", e)
                        time.sleep(0.15)
        return {"status": "done", "address": address, "combinations": len(results), "results": results[:10]}

    def dooya_brute_transmit(self, code=None, command="stop"):
        """Try a code across all Dooya protocol variants, pulse lengths, and bit sizes."""
        if not self._antennas_enabled:
            self.set_antennas_enabled(True)
        else:
            self._ensure_antennas_awake()
        if not self._transmitter:
            return {"error": "transmitter not available"}
        if code is None or code <= 0:
            import random
            code = random.randint(0x100000, 0xFFFFFF)
        results = []
        for proto in [6, 7, 8, 9, 10]:
            for pl in [320, 330, 340, 350, 360]:
                for bl in [24, 28, 32, 40]:
                    try:
                        self._transmitter.transmit(code, proto, pl, repeat=8, bit_length=bl)
                        results.append({"proto": proto, "pl": pl, "bits": bl})
                    except Exception:
                        pass
                    time.sleep(0.12)
        return {"status": "done", "code": code, "combinations": len(results)}

    def get_buffered_signals(self, since=None):
        if since:
            return [s for s in self._signal_buffer if s["timestamp"] > since]
        return list(self._signal_buffer)

    def get_last_signal(self):
        return self._last_signal

    def set_auto_relay(self, enabled):
        self._auto_relay = enabled

    def set_dedup_window(self, ms):
        """Set dedup window in milliseconds."""
        try:
            self._dedup_window_sec = max(0, int(ms)) / 1000.0
        except (TypeError, ValueError):
            self._dedup_window_sec = 0.4

    def set_receiver_enabled(self, enabled):
        self._receiver_enabled = bool(enabled)
        if not self._receiver_enabled and self._receiver:
            try:
                self._receiver.close()
            except Exception:
                pass
            self._receiver = None
        elif self._receiver_enabled and self.running and self._antennas_enabled:
            self._ensure_antennas_awake()

    def set_antennas_enabled(self, enabled):
        self._antennas_enabled = bool(enabled)
        if not self._antennas_enabled:
            self._shutdown_antennas()
            return
        self._touch_activity()
        if self.running:
            self._ensure_antennas_awake()

    def set_antenna_auto_shutdown(self, timeout_sec):
        try:
            timeout = int(timeout_sec)
        except (TypeError, ValueError):
            timeout = 0
        self._antenna_auto_shutdown_sec = max(0, timeout)
        self._touch_activity()

    @property
    def is_gpio_available(self):
        return self.backend_name != "mock"

    @staticmethod
    def _read_pi_model():
        try:
            with open("/proc/device-tree/model") as f:
                return f.read().strip().rstrip("\x00")
        except Exception:
            return None

    @staticmethod
    def _read_cpu_model():
        try:
            with open("/proc/cpuinfo") as f:
                for line in f:
                    if line.startswith("model name") or line.startswith("Model"):
                        return line.split(":", 1)[1].strip()
        except Exception:
            pass
        return None
