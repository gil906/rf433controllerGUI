import sqlite3
import json
import time
from pathlib import Path


class Database:
    _signal_insert_count = 0

    def __init__(self, db_path):
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    def _conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def init(self):
        conn = self._conn()
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS blinds (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                location TEXT DEFAULT '',
                code_up INTEGER,
                code_down INTEGER,
                code_stop INTEGER,
                protocol INTEGER DEFAULT 1,
                pulselength INTEGER DEFAULT 350,
                code_type TEXT DEFAULT 'static',
                rolling_code_state TEXT DEFAULT '{}',
                notes TEXT DEFAULT '',
                created_at REAL DEFAULT (strftime('%s','now')),
                updated_at REAL DEFAULT (strftime('%s','now'))
            );
            CREATE TABLE IF NOT EXISTS signal_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL DEFAULT (strftime('%s','now')),
                direction TEXT NOT NULL,
                code INTEGER,
                protocol INTEGER,
                pulselength INTEGER,
                matched_blind_id INTEGER,
                matched_action TEXT,
                raw_data TEXT DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            CREATE TABLE IF NOT EXISTS custom_signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                code INTEGER NOT NULL,
                protocol INTEGER DEFAULT 1,
                pulselength INTEGER DEFAULT 350,
                repeat_count INTEGER DEFAULT 10,
                notes TEXT DEFAULT '',
                created_at REAL DEFAULT (strftime('%s','now'))
            );
            CREATE TABLE IF NOT EXISTS signal_recordings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                signals TEXT DEFAULT '[]',
                created_at REAL DEFAULT (strftime('%s','now'))
            );
            CREATE TABLE IF NOT EXISTS blind_groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                icon TEXT DEFAULT '🏠',
                blind_ids TEXT DEFAULT '[]',
                created_at REAL DEFAULT (strftime('%s','now'))
            );
            CREATE TABLE IF NOT EXISTS schedules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                target_type TEXT NOT NULL DEFAULT 'blind',
                target_id INTEGER,
                group_id INTEGER,
                action TEXT NOT NULL DEFAULT 'down',
                time TEXT DEFAULT '08:00',
                days TEXT DEFAULT '[]',
                enabled INTEGER DEFAULT 1,
                last_run REAL,
                created_at REAL DEFAULT (strftime('%s','now'))
            );
            CREATE INDEX IF NOT EXISTS idx_signal_history_ts ON signal_history(timestamp);
            CREATE INDEX IF NOT EXISTS idx_signal_history_dir_ts ON signal_history(direction, timestamp);
        """)
        defaults = {
            "rx_gpio": "27",
            "tx_gpio": "17",
            "antennas_enabled": "true",
            "antenna_auto_shutdown_sec": "0",
            "auto_relay": "false",
            "relay_delay_ms": "50",
            "receiver_enabled": "true",
            "rolling_code_enabled": "false",
            "audio_alerts": "true",
            "signal_dedup_ms": "500",
        }
        for k, v in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v)
            )
        conn.commit()
        conn.close()

    # ── Blinds ────────────────────────────────────────────────
    def get_blinds(self):
        conn = self._conn()
        rows = conn.execute("SELECT * FROM blinds ORDER BY name").fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def get_blind_by_id(self, blind_id):
        conn = self._conn()
        row = conn.execute("SELECT * FROM blinds WHERE id=?", (blind_id,)).fetchone()
        conn.close()
        return dict(row) if row else None

    def create_blind(self, data):
        conn = self._conn()
        cur = conn.execute(
            """INSERT INTO blinds
               (name,location,code_up,code_down,code_stop,
                protocol,pulselength,code_type,notes)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                data["name"], data.get("location", ""),
                data.get("code_up"), data.get("code_down"), data.get("code_stop"),
                data.get("protocol", 1), data.get("pulselength", 350),
                data.get("code_type", "static"), data.get("notes", ""),
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM blinds WHERE id=?", (cur.lastrowid,)).fetchone()
        conn.close()
        return dict(row)

    def update_blind(self, blind_id, data):
        conn = self._conn()
        fields, values = [], []
        for key in [
            "name", "location", "code_up", "code_down", "code_stop",
            "protocol", "pulselength", "code_type", "notes", "rolling_code_state",
        ]:
            if key in data:
                fields.append(f"{key}=?")
                values.append(
                    json.dumps(data[key]) if key == "rolling_code_state" else data[key]
                )
        if not fields:
            row = conn.execute("SELECT * FROM blinds WHERE id=?", (blind_id,)).fetchone()
            conn.close()
            return dict(row) if row else None
        fields.append("updated_at=?")
        values.append(time.time())
        values.append(blind_id)
        conn.execute(f"UPDATE blinds SET {','.join(fields)} WHERE id=?", values)
        conn.commit()
        row = conn.execute("SELECT * FROM blinds WHERE id=?", (blind_id,)).fetchone()
        conn.close()
        return dict(row) if row else None

    def delete_blind(self, blind_id):
        conn = self._conn()
        conn.execute("DELETE FROM blinds WHERE id=?", (blind_id,))
        # Clean up group references
        groups = conn.execute("SELECT id, blind_ids FROM blind_groups").fetchall()
        for g in groups:
            ids = json.loads(g["blind_ids"]) if isinstance(g["blind_ids"], str) else g["blind_ids"]
            if blind_id in ids:
                ids = [i for i in ids if i != blind_id]
                conn.execute("UPDATE blind_groups SET blind_ids=? WHERE id=?",
                             (json.dumps(ids), g["id"]))
        # Clean up schedule references
        conn.execute(
            "DELETE FROM schedules WHERE target_type='blind' AND target_id=?",
            (blind_id,))
        conn.commit()
        conn.close()
        return {"status": "deleted", "id": blind_id}

    def find_blind_by_code(self, code):
        conn = self._conn()
        row = conn.execute(
            """SELECT id,name,
                      CASE WHEN code_up=? THEN 'up'
                           WHEN code_down=? THEN 'down'
                           WHEN code_stop=? THEN 'stop' END AS action
               FROM blinds WHERE code_up=? OR code_down=? OR code_stop=? LIMIT 1""",
            (code, code, code, code, code, code),
        ).fetchone()
        conn.close()
        return dict(row) if row else None

    # ── Signal history ────────────────────────────────────────
    def log_signal(self, direction, code, protocol, pulselength,
                   matched_blind_id=None, matched_action=None, raw_data=None):
        conn = self._conn()
        conn.execute(
            """INSERT INTO signal_history
               (direction,code,protocol,pulselength,matched_blind_id,matched_action,raw_data)
               VALUES (?,?,?,?,?,?,?)""",
            (direction, code, protocol, pulselength, matched_blind_id,
             matched_action, json.dumps(raw_data or {})),
        )
        Database._signal_insert_count += 1
        if Database._signal_insert_count % 1000 == 0:
            conn.execute(
                """DELETE FROM signal_history WHERE id NOT IN
                   (SELECT id FROM signal_history ORDER BY timestamp DESC LIMIT 50000)"""
            )
        conn.commit()
        conn.close()

    def get_signal_history(self, limit=100, offset=0, direction=None):
        conn = self._conn()
        q = "SELECT * FROM signal_history"
        p = []
        if direction:
            q += " WHERE direction=?"
            p.append(direction)
        q += " ORDER BY timestamp DESC LIMIT ? OFFSET ?"
        p.extend([limit, offset])
        rows = conn.execute(q, p).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def get_recent_rx_signals(self, since_timestamp):
        """Get all RX signals since a given timestamp."""
        conn = self._conn()
        rows = conn.execute(
            "SELECT * FROM signal_history WHERE direction='rx' AND timestamp>=? ORDER BY timestamp DESC",
            (since_timestamp,),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def clear_signal_history(self):
        conn = self._conn()
        conn.execute("DELETE FROM signal_history")
        conn.commit()
        conn.close()
        return {"status": "cleared"}

    def get_signal_stats(self):
        conn = self._conn()
        total = conn.execute("SELECT COUNT(*) as c FROM signal_history").fetchone()["c"]
        rx = conn.execute("SELECT COUNT(*) as c FROM signal_history WHERE direction='rx'").fetchone()["c"]
        tx = conn.execute("SELECT COUNT(*) as c FROM signal_history WHERE direction='tx'").fetchone()["c"]
        blinds_ct = conn.execute("SELECT COUNT(*) as c FROM blinds").fetchone()["c"]
        last = conn.execute("SELECT * FROM signal_history ORDER BY timestamp DESC LIMIT 1").fetchone()
        conn.close()
        return {
            "total_signals": total, "rx_count": rx, "tx_count": tx,
            "blind_count": blinds_ct,
            "last_signal": dict(last) if last else None,
        }

    # ── Custom signals ────────────────────────────────────────
    def get_custom_signals(self):
        conn = self._conn()
        rows = conn.execute("SELECT * FROM custom_signals ORDER BY name").fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def get_custom_signal_by_id(self, signal_id):
        conn = self._conn()
        row = conn.execute("SELECT * FROM custom_signals WHERE id=?", (signal_id,)).fetchone()
        conn.close()
        return dict(row) if row else None

    def create_custom_signal(self, data):
        conn = self._conn()
        cur = conn.execute(
            """INSERT INTO custom_signals (name,code,protocol,pulselength,repeat_count,notes)
               VALUES (?,?,?,?,?,?)""",
            (data["name"], data["code"], data.get("protocol", 1),
             data.get("pulselength", 350), data.get("repeat_count", 10),
             data.get("notes", "")),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM custom_signals WHERE id=?", (cur.lastrowid,)).fetchone()
        conn.close()
        return dict(row)

    def delete_custom_signal(self, signal_id):
        conn = self._conn()
        conn.execute("DELETE FROM custom_signals WHERE id=?", (signal_id,))
        conn.commit()
        conn.close()
        return {"status": "deleted", "id": signal_id}

    # ── Signal recordings ─────────────────────────────────────
    def get_recordings(self):
        conn = self._conn()
        rows = conn.execute("SELECT * FROM signal_recordings ORDER BY created_at DESC").fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def get_recording_by_id(self, rec_id):
        conn = self._conn()
        row = conn.execute("SELECT * FROM signal_recordings WHERE id=?", (rec_id,)).fetchone()
        conn.close()
        return dict(row) if row else None

    def create_recording(self, name, signals):
        conn = self._conn()
        cur = conn.execute(
            "INSERT INTO signal_recordings (name,signals) VALUES (?,?)",
            (name, json.dumps(signals)),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM signal_recordings WHERE id=?", (cur.lastrowid,)).fetchone()
        conn.close()
        return dict(row)

    def delete_recording(self, rec_id):
        conn = self._conn()
        conn.execute("DELETE FROM signal_recordings WHERE id=?", (rec_id,))
        conn.commit()
        conn.close()
        return {"status": "deleted"}

    # ── Settings ──────────────────────────────────────────────
    def get_settings(self):
        conn = self._conn()
        rows = conn.execute("SELECT * FROM settings").fetchall()
        conn.close()
        return {r["key"]: r["value"] for r in rows}

    def update_settings(self, data):
        conn = self._conn()
        for k, v in data.items():
            sv = str(v).lower() if isinstance(v, bool) else str(v)
            conn.execute("INSERT OR REPLACE INTO settings (key,value) VALUES (?,?)", (k, sv))
        conn.commit()
        conn.close()
        return self.get_settings()

    # ── Export / Import ───────────────────────────────────────
    def export_all(self):
        return {
            "blinds": self.get_blinds(),
            "custom_signals": self.get_custom_signals(),
            "groups": self.get_groups(),
            "schedules": self.get_schedules(),
            "recordings": self.get_recordings(),
            "settings": self.get_settings(),
            "exported_at": time.time(),
        }

    def import_all(self, data):
        conn = self._conn()
        imported = {"blinds": 0, "custom_signals": 0, "settings": 0}
        for b in data.get("blinds", []):
            existing = conn.execute(
                "SELECT id FROM blinds WHERE name=? AND code_up IS ? AND code_down IS ?",
                (b["name"], b.get("code_up"), b.get("code_down")),
            ).fetchone()
            if existing:
                conn.execute(
                    """UPDATE blinds SET location=?,code_stop=?,protocol=?,pulselength=?,
                       code_type=?,notes=?,updated_at=? WHERE id=?""",
                    (b.get("location", ""), b.get("code_stop"),
                     b.get("protocol", 1), b.get("pulselength", 350),
                     b.get("code_type", "static"), b.get("notes", ""),
                     time.time(), existing["id"]),
                )
            else:
                conn.execute(
                    """INSERT INTO blinds
                       (name,location,code_up,code_down,code_stop,protocol,pulselength,code_type,notes)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (b["name"], b.get("location", ""), b.get("code_up"), b.get("code_down"),
                     b.get("code_stop"), b.get("protocol", 1), b.get("pulselength", 350),
                     b.get("code_type", "static"), b.get("notes", "")),
                )
            imported["blinds"] += 1
        for s in data.get("custom_signals", []):
            existing = conn.execute(
                "SELECT id FROM custom_signals WHERE name=? AND code=?",
                (s["name"], s["code"]),
            ).fetchone()
            if not existing:
                conn.execute(
                    """INSERT INTO custom_signals
                       (name,code,protocol,pulselength,repeat_count,notes)
                       VALUES (?,?,?,?,?,?)""",
                    (s["name"], s["code"], s.get("protocol", 1), s.get("pulselength", 350),
                     s.get("repeat_count", 10), s.get("notes", "")),
                )
            imported["custom_signals"] += 1
        for k, v in data.get("settings", {}).items():
            sv = str(v).lower() if isinstance(v, bool) else str(v)
            conn.execute("INSERT OR REPLACE INTO settings (key,value) VALUES (?,?)", (k, sv))
            imported["settings"] += 1
        imported["groups"] = 0
        for g in data.get("groups", []):
            existing = conn.execute(
                "SELECT id FROM blind_groups WHERE name=?", (g["name"],)
            ).fetchone()
            if not existing:
                blind_ids = g.get("blind_ids", [])
                conn.execute(
                    "INSERT INTO blind_groups (name, icon, blind_ids) VALUES (?,?,?)",
                    (g["name"], g.get("icon", "🏠"), json.dumps(blind_ids)),
                )
            imported["groups"] += 1
        imported["schedules"] = 0
        for s in data.get("schedules", []):
            existing = conn.execute(
                "SELECT id FROM schedules WHERE name=? AND time=? AND action=?",
                (s["name"], s.get("time", "08:00"), s.get("action", "down")),
            ).fetchone()
            if not existing:
                conn.execute(
                    """INSERT INTO schedules (name, target_type, target_id, group_id, action, time, days, enabled)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (s["name"], s.get("target_type", "blind"), s.get("target_id"),
                     s.get("group_id"), s.get("action", "down"),
                     s.get("time", "08:00"), json.dumps(s.get("days", [])),
                     1 if s.get("enabled", True) else 0),
                )
            imported["schedules"] += 1
        imported["recordings"] = 0
        for r in data.get("recordings", []):
            existing = conn.execute(
                "SELECT id FROM signal_recordings WHERE name=?", (r["name"],)
            ).fetchone()
            if not existing:
                signals = r.get("signals", [])
                if isinstance(signals, list):
                    signals = json.dumps(signals)
                conn.execute(
                    "INSERT INTO signal_recordings (name, signals) VALUES (?,?)",
                    (r["name"], signals),
                )
            imported["recordings"] += 1
        conn.commit()
        conn.close()
        return imported

    # ── Blind Groups ─────────────────────────────────────────
    def get_groups(self):
        conn = self._conn()
        rows = conn.execute("SELECT * FROM blind_groups ORDER BY name").fetchall()
        conn.close()
        result = []
        for r in rows:
            d = dict(r)
            d["blind_ids"] = json.loads(d["blind_ids"]) if isinstance(d["blind_ids"], str) else d["blind_ids"]
            result.append(d)
        return result

    def create_group(self, data):
        conn = self._conn()
        cur = conn.execute(
            "INSERT INTO blind_groups (name, icon, blind_ids) VALUES (?,?,?)",
            (data["name"], data.get("icon", "🏠"), json.dumps(data.get("blind_ids", []))),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM blind_groups WHERE id=?", (cur.lastrowid,)).fetchone()
        conn.close()
        d = dict(row)
        d["blind_ids"] = json.loads(d["blind_ids"])
        return d

    def update_group(self, group_id, data):
        conn = self._conn()
        fields, values = [], []
        for key in ["name", "icon", "blind_ids"]:
            if key in data:
                fields.append(f"{key}=?")
                values.append(json.dumps(data[key]) if key == "blind_ids" else data[key])
        if not fields:
            conn.close()
            return None
        values.append(group_id)
        conn.execute(f"UPDATE blind_groups SET {','.join(fields)} WHERE id=?", values)
        conn.commit()
        row = conn.execute("SELECT * FROM blind_groups WHERE id=?", (group_id,)).fetchone()
        conn.close()
        if not row:
            return None
        d = dict(row)
        d["blind_ids"] = json.loads(d["blind_ids"])
        return d

    def delete_group(self, group_id):
        conn = self._conn()
        conn.execute("DELETE FROM blind_groups WHERE id=?", (group_id,))
        # Clean up schedule references
        conn.execute(
            "DELETE FROM schedules WHERE target_type='group' AND group_id=?",
            (group_id,))
        conn.commit()
        conn.close()
        return {"status": "deleted", "id": group_id}

    # ── Schedules ────────────────────────────────────────────
    def get_schedules(self):
        conn = self._conn()
        rows = conn.execute("SELECT * FROM schedules ORDER BY time").fetchall()
        conn.close()
        result = []
        for r in rows:
            d = dict(r)
            d["days"] = json.loads(d["days"]) if isinstance(d["days"], str) else d["days"]
            result.append(d)
        return result

    def get_schedule_by_id(self, sched_id):
        conn = self._conn()
        row = conn.execute("SELECT * FROM schedules WHERE id=?", (sched_id,)).fetchone()
        conn.close()
        if not row:
            return None
        d = dict(row)
        d["days"] = json.loads(d["days"]) if isinstance(d["days"], str) else d["days"]
        return d

    def create_schedule(self, data):
        conn = self._conn()
        cur = conn.execute(
            """INSERT INTO schedules (name, target_type, target_id, group_id, action, time, days, enabled)
               VALUES (?,?,?,?,?,?,?,?)""",
            (data["name"], data.get("target_type", "blind"), data.get("target_id"),
             data.get("group_id"), data.get("action", "down"),
             data.get("time", "08:00"), json.dumps(data.get("days", [])),
             1 if data.get("enabled", True) else 0),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM schedules WHERE id=?", (cur.lastrowid,)).fetchone()
        conn.close()
        d = dict(row)
        d["days"] = json.loads(d["days"])
        return d

    def update_schedule(self, sched_id, data):
        conn = self._conn()
        fields, values = [], []
        for key in ["name", "target_type", "target_id", "group_id", "action", "time", "days", "enabled"]:
            if key in data:
                fields.append(f"{key}=?")
                val = data[key]
                if key == "days":
                    val = json.dumps(val)
                elif key == "enabled":
                    val = 1 if val else 0
                values.append(val)
        if not fields:
            conn.close()
            return None
        values.append(sched_id)
        conn.execute(f"UPDATE schedules SET {','.join(fields)} WHERE id=?", values)
        conn.commit()
        row = conn.execute("SELECT * FROM schedules WHERE id=?", (sched_id,)).fetchone()
        conn.close()
        if not row:
            return None
        d = dict(row)
        d["days"] = json.loads(d["days"])
        return d

    def delete_schedule(self, sched_id):
        conn = self._conn()
        conn.execute("DELETE FROM schedules WHERE id=?", (sched_id,))
        conn.commit()
        conn.close()
        return {"status": "deleted", "id": sched_id}

    def mark_schedule_run(self, sched_id):
        conn = self._conn()
        conn.execute("UPDATE schedules SET last_run=? WHERE id=?", (time.time(), sched_id))
        conn.commit()
        conn.close()

    # ── Analytics ─────────────────────────────────────────────
    def get_analytics(self):
        conn = self._conn()
        # Hourly heatmap (last 7 days)
        hourly = conn.execute("""
            SELECT CAST(strftime('%H', timestamp, 'unixepoch', 'localtime') AS INTEGER) AS hour,
                   COUNT(*) AS count,
                   SUM(CASE WHEN direction='rx' THEN 1 ELSE 0 END) AS rx,
                   SUM(CASE WHEN direction='tx' THEN 1 ELSE 0 END) AS tx
            FROM signal_history
            WHERE timestamp > strftime('%s','now') - 604800
            GROUP BY hour ORDER BY hour
        """).fetchall()

        # Protocol distribution
        protocols = conn.execute("""
            SELECT protocol, COUNT(*) AS count
            FROM signal_history
            WHERE timestamp > strftime('%s','now') - 604800
            GROUP BY protocol ORDER BY count DESC
        """).fetchall()

        # Top codes (last 7 days)
        top_codes = conn.execute("""
            SELECT code, COUNT(*) AS count, direction,
                   MAX(timestamp) AS last_seen
            FROM signal_history
            WHERE timestamp > strftime('%s','now') - 604800
            GROUP BY code ORDER BY count DESC LIMIT 20
        """).fetchall()

        # Daily counts (last 30 days)
        daily = conn.execute("""
            SELECT date(timestamp, 'unixepoch', 'localtime') AS day,
                   COUNT(*) AS count,
                   SUM(CASE WHEN direction='rx' THEN 1 ELSE 0 END) AS rx,
                   SUM(CASE WHEN direction='tx' THEN 1 ELSE 0 END) AS tx
            FROM signal_history
            WHERE timestamp > strftime('%s','now') - 2592000
            GROUP BY day ORDER BY day
        """).fetchall()

        # Noise ratio: signals that didn't match any blind vs matched
        noise_data = conn.execute("""
            SELECT
                SUM(CASE WHEN matched_blind_id IS NOT NULL THEN 1 ELSE 0 END) AS matched,
                SUM(CASE WHEN matched_blind_id IS NULL THEN 1 ELSE 0 END) AS unmatched,
                COUNT(*) AS total
            FROM signal_history
            WHERE direction='rx' AND timestamp > strftime('%s','now') - 86400
        """).fetchone()

        # Unique codes per hour (noise indicator)
        noise_hourly = conn.execute("""
            SELECT CAST(strftime('%H', timestamp, 'unixepoch', 'localtime') AS INTEGER) AS hour,
                   COUNT(DISTINCT code) AS unique_codes,
                   COUNT(*) AS total
            FROM signal_history
            WHERE direction='rx' AND timestamp > strftime('%s','now') - 86400
            GROUP BY hour ORDER BY hour
        """).fetchall()

        conn.close()
        return {
            "hourly": [dict(r) for r in hourly],
            "protocols": [dict(r) for r in protocols],
            "top_codes": [dict(r) for r in top_codes],
            "daily": [dict(r) for r in daily],
            "noise": dict(noise_data) if noise_data else {"matched": 0, "unmatched": 0, "total": 0},
            "noise_hourly": [dict(r) for r in noise_hourly],
        }
