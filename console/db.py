"""The console's own small database (SQLite, one file). Institutes, plans, the latest status of each, open problems, alert
settings and a history of every change. Each institute also keeps its own copy of its licence, so if this file were
ever lost, re-adding the institutes brings their licences back (console/service.py import)."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS institutes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL, slug TEXT NOT NULL UNIQUE, url TEXT NOT NULL, public_url TEXT, token TEXT NOT NULL,
  contact_person TEXT, contact_phone TEXT, contact_email TEXT, price TEXT, billing_notes TEXT, notes TEXT,
  plan_code TEXT, extra_modules TEXT, expires_on TEXT, warn_days INTEGER NOT NULL DEFAULT 15, grace_days INTEGER NOT NULL DEFAULT 14,
  read_only INTEGER NOT NULL DEFAULT 0, read_only_reason TEXT, licence_contact TEXT, licence_pushed_at TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
  institute_id INTEGER PRIMARY KEY REFERENCES institutes(id) ON DELETE CASCADE,
  taken_at TEXT NOT NULL, ok INTEGER NOT NULL, latency_ms INTEGER, error TEXT, data TEXT, last_ok_at TEXT
);
CREATE TABLE IF NOT EXISTS plans (
  code TEXT PRIMARY KEY, name TEXT NOT NULL, modules TEXT NOT NULL, price_note TEXT, position INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS issues (
  key TEXT PRIMARY KEY, institute_id INTEGER, kind TEXT NOT NULL, message TEXT NOT NULL,
  first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, notified_at TEXT, resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS history (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, institute_id INTEGER, action TEXT NOT NULL, detail TEXT
);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS notices (
  id INTEGER PRIMARY KEY AUTOINCREMENT, institute_id INTEGER NOT NULL REFERENCES institutes(id) ON DELETE CASCADE, remote_id TEXT NOT NULL,
  invoice_id INTEGER REFERENCES invoices(id) ON DELETE SET NULL, remove_when_paid INTEGER NOT NULL DEFAULT 0, messages TEXT NOT NULL,
  tone TEXT NOT NULL, popup INTEGER NOT NULL DEFAULT 1, starts_on TEXT, ends_on TEXT, created_at TEXT NOT NULL,
  removed_at TEXT, removed_why TEXT, remove_error TEXT
);
CREATE TABLE IF NOT EXISTS broadcasts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, message TEXT NOT NULL, audience TEXT NOT NULL, tone TEXT NOT NULL, days INTEGER NOT NULL,
  who TEXT NOT NULL, results TEXT NOT NULL, created_at TEXT NOT NULL, removed_at TEXT
);
CREATE TABLE IF NOT EXISTS daily_stats (
  institute_id INTEGER NOT NULL REFERENCES institutes(id) ON DELETE CASCADE, day TEXT NOT NULL,
  checks INTEGER NOT NULL DEFAULT 0, up_checks INTEGER NOT NULL DEFAULT 0, latency_sum INTEGER NOT NULL DEFAULT 0,
  students INTEGER, staff INTEGER, users INTEGER, signed_in_7d INTEGER, storage_bytes INTEGER, disk_used_pct REAL, version TEXT,
  PRIMARY KEY (institute_id, day)
);
CREATE TABLE IF NOT EXISTS billing_profiles (
  institute_id INTEGER PRIMARY KEY REFERENCES institutes(id) ON DELETE CASCADE,
  amount TEXT NOT NULL DEFAULT '0', cycle_months INTEGER NOT NULL DEFAULT 1, next_period_start TEXT,
  invoice_days_before INTEGER NOT NULL DEFAULT 15, auto_invoice INTEGER NOT NULL DEFAULT 1, description TEXT,
  contact_name TEXT, contact_email TEXT, contact_phone TEXT, remind_email INTEGER NOT NULL DEFAULT 1,
  remind_whatsapp INTEGER NOT NULL DEFAULT 1, note TEXT, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invoices (
  id INTEGER PRIMARY KEY AUTOINCREMENT, institute_id INTEGER NOT NULL REFERENCES institutes(id) ON DELETE CASCADE,
  number TEXT NOT NULL UNIQUE, issued_on TEXT NOT NULL, due_on TEXT NOT NULL, period_start TEXT, period_end TEXT,
  lines TEXT NOT NULL, total TEXT NOT NULL, paid TEXT NOT NULL DEFAULT '0', status TEXT NOT NULL DEFAULT 'ISSUED',
  note TEXT, auto INTEGER NOT NULL DEFAULT 0, extended INTEGER NOT NULL DEFAULT 0, reminders TEXT NOT NULL DEFAULT '[]',
  cancelled_reason TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS payments (
  id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
  institute_id INTEGER NOT NULL, received_on TEXT NOT NULL, amount TEXT NOT NULL, method TEXT NOT NULL, reference TEXT,
  note TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tickets (
  id INTEGER PRIMARY KEY AUTOINCREMENT, institute_id INTEGER NOT NULL REFERENCES institutes(id) ON DELETE CASCADE,
  remote_id TEXT NOT NULL, number INTEGER NOT NULL, subject TEXT NOT NULL, status TEXT NOT NULL, page TEXT, browser TEXT,
  screenshot TEXT, messages TEXT NOT NULL, remote_updated_at TEXT, created_at TEXT, synced_at TEXT NOT NULL,
  UNIQUE (institute_id, remote_id)
);
CREATE TABLE IF NOT EXISTS videos (
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, description TEXT, youtube_id TEXT NOT NULL,
  position INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS customers (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, contact_person TEXT, phone TEXT, email TEXT, address TEXT,
  notes TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, number TEXT NOT NULL UNIQUE,
  customer_id INTEGER REFERENCES customers(id) ON DELETE SET NULL, customer TEXT NOT NULL, issued_on TEXT NOT NULL, until_on TEXT,
  lines TEXT NOT NULL, discount_type TEXT NOT NULL DEFAULT 'NONE', discount_value TEXT NOT NULL DEFAULT '0', tax_label TEXT,
  tax_percent TEXT NOT NULL DEFAULT '0', paid TEXT NOT NULL DEFAULT '0', method TEXT, reference TEXT, notes TEXT,
  status TEXT NOT NULL DEFAULT 'ISSUED', cancelled_reason TEXT, from_id INTEGER, to_id INTEGER, payments TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
"""

DEFAULT_PLANS = [
    ("basic", "Basic", ["fees", "exams", "messaging", "parents"], "Students, teaching, attendance, results, fees, exams, messages, parents", 1),
    ("standard", "Standard", ["fees", "exams", "messaging", "parents", "payroll", "library", "gate", "quality", "obe", "store"],
     "Basic + HR & payroll, library, gate, quality, OBE, store", 2),
    ("full", "Full", None, "Every module", 3),
]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DB:
    def __init__(self, path: str) -> None:
        self.path = path
        self.lock = threading.Lock()
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        new = not os.path.exists(path)
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        self._upgrade()
        if new:
            try:
                os.chmod(path, 0o600)                 # it holds the institutes' keys
            except OSError:
                pass
        if not self.one("SELECT count(*) AS n FROM plans")["n"]:
            from app.licence.catalog import ALL

            for code, name, mods, note, pos in DEFAULT_PLANS:
                self.run("INSERT INTO plans (code, name, modules, price_note, position) VALUES (?, ?, ?, ?, ?)",
                         code, name, json.dumps(list(ALL) if mods is None else mods), note, pos)

    def _upgrade(self) -> None:
        """Columns added after the first version: added once to an existing file (nothing else changes)."""
        for table, col, ddl in (("institutes", "kind", "kind TEXT NOT NULL DEFAULT 'lms'"),       # 'lms' or 'school' (school_vist)
                                ("plans", "kind", "kind TEXT NOT NULL DEFAULT 'lms'")):
            have = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if col not in have:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")

    def run(self, sql: str, *args) -> int:
        with self.lock:
            cur = self.conn.execute(sql, args)
            return cur.lastrowid

    def all(self, sql: str, *args) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql: str, *args) -> dict | None:
        with self.lock:
            r = self.conn.execute(sql, args).fetchone()
            return dict(r) if r else None

    def log(self, action: str, detail: str = "", institute_id: int | None = None) -> None:
        self.run("INSERT INTO history (at, institute_id, action, detail) VALUES (?, ?, ?, ?)", now(), institute_id, action, detail[:1000])

    def get(self, k: str, default=None):
        r = self.one("SELECT v FROM kv WHERE k = ?", k)
        return json.loads(r["v"]) if r else default

    def put(self, k: str, v) -> None:
        self.run("INSERT INTO kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", k, json.dumps(v))
