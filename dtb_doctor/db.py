"""SQLite database layer for DTB Doctor reference cache."""
from __future__ import annotations

import csv
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any, Optional

DEFAULT_DB_PATH = Path.home() / ".cache" / "dtb-doctor" / "vault.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    commit_hash TEXT,
    synced_at TEXT,
    vault_path TEXT
);

CREATE TABLE IF NOT EXISTS consoles (
    folder TEXT PRIMARY KEY,
    aliases TEXT,
    board_marking TEXT,
    panel_init TEXT,
    resolution TEXT,
    pmic TEXT,
    os_folders TEXT,
    andr36oid_profile TEXT
);

CREATE TABLE IF NOT EXISTS panels (
    panel_init TEXT PRIMARY KEY,
    init_len INTEGER,
    resolution TEXT,
    panel_compatible TEXT,
    files INTEGER,
    consoles TEXT,
    andr36oid_profile TEXT
);

CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    source_group TEXT,
    console TEXT,
    os TEXT,
    console_label TEXT,
    label_as_shared TEXT,
    file_type TEXT,
    bytes INTEGER,
    sha256 TEXT,
    duplicate_of TEXT,
    root_model TEXT,
    root_compatible TEXT,
    soc TEXT,
    panel_compatible TEXT,
    resolution TEXT,
    pixel_clock_hz TEXT,
    refresh_hz TEXT,
    dsi_lanes TEXT,
    panel_init TEXT,
    lcd_reset_pin TEXT,
    lcd_power TEXT,
    lcd_supply_uv TEXT,
    pmic TEXT,
    charge_voltage_mv TEXT,
    charge_current_ma TEXT,
    joypad_compatible TEXT,
    stick_mux TEXT,
    button_gpios TEXT,
    mmc_status TEXT,
    wifi_chip TEXT,
    same_panel_as_andr36oid TEXT,
    andr36oid_check TEXT,
    andr36oid_profile TEXT,
    ram TEXT,
    upstream_path TEXT
);

CREATE TABLE IF NOT EXISTS sha256sums (
    sha256 TEXT PRIMARY KEY,
    path TEXT
);

CREATE TABLE IF NOT EXISTS features (
    path TEXT PRIMARY KEY,
    sha256 TEXT,
    compatible TEXT,
    model TEXT,
    soc TEXT,
    panel_compatible TEXT,
    panel_init TEXT,
    resolution TEXT,
    pmic TEXT,
    joypad_compatible TEXT,
    wifi_chip TEXT,
    audio_codecs TEXT,
    usb_compatibles TEXT,
    regulator_count INTEGER,
    gpio_count INTEGER,
    phandle_count INTEGER,
    node_count INTEGER,
    extracted_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_files_sha256 ON files(sha256);
CREATE INDEX IF NOT EXISTS idx_files_console ON files(console);
CREATE INDEX IF NOT EXISTS idx_files_soc ON files(soc);
CREATE INDEX IF NOT EXISTS idx_features_sha256 ON features(sha256);
CREATE INDEX IF NOT EXISTS idx_features_compatible ON features(compatible);
"""


class Database:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self):
        self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False

    def get_sync_state(self) -> dict[str, Any]:
        row = self.conn.execute("SELECT * FROM sync_state WHERE id = 1").fetchone()
        if row is None:
            return {}
        return dict(row)

    def set_sync_state(self, commit_hash: str, vault_path: str):
        from datetime import datetime, timezone
        synced_at = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO sync_state (id, commit_hash, synced_at, vault_path) VALUES (1, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET commit_hash=excluded.commit_hash, synced_at=excluded.synced_at, vault_path=excluded.vault_path",
            (commit_hash, synced_at, vault_path),
        )
        self.conn.commit()

    def clear_all(self):
        self.conn.execute("DELETE FROM files")
        self.conn.execute("DELETE FROM consoles")
        self.conn.execute("DELETE FROM panels")
        self.conn.execute("DELETE FROM sha256sums")
        self.conn.execute("DELETE FROM features")
        self.conn.commit()

    def sync_transactional(self, index_tsv: Path, consoles_tsv: Path, panels_tsv: Path, sha256sums: Path, commit_hash: str, vault_path: str):
        """Perform atomic database synchronization using SQLite transactions.
        
        All imports happen within a single transaction. On any failure, all changes are rolled back.
        """
        import csv
        
        cursor = self.conn.cursor()
        try:
            # Begin exclusive transaction
            cursor.execute("BEGIN IMMEDIATE")
            
            # Clear all existing data
            cursor.execute("DELETE FROM files")
            cursor.execute("DELETE FROM consoles")
            cursor.execute("DELETE FROM panels")
            cursor.execute("DELETE FROM sha256sums")
            cursor.execute("DELETE FROM features")
            
            # Import index.tsv
            with open(index_tsv, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f, delimiter="\t")
                rows = list(reader)
            if rows:
                keys = list(rows[0].keys())
                placeholders = ",".join("?" for _ in keys)
                sql = f"INSERT OR REPLACE INTO files ({','.join(keys)}) VALUES ({placeholders})"
                vals = [[r.get(k, "") for k in keys] for r in rows]
                cursor.executemany(sql, vals)
            
            # Import consoles.tsv
            with open(consoles_tsv, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f, delimiter="\t")
                rows = list(reader)
            if rows:
                keys = list(rows[0].keys())
                placeholders = ",".join("?" for _ in keys)
                sql = f"INSERT OR REPLACE INTO consoles ({','.join(keys)}) VALUES ({placeholders})"
                vals = [[r.get(k, "") for k in keys] for r in rows]
                cursor.executemany(sql, vals)
            
            # Import panels.tsv
            with open(panels_tsv, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f, delimiter="\t")
                rows = list(reader)
            if rows:
                keys = list(rows[0].keys())
                placeholders = ",".join("?" for _ in keys)
                sql = f"INSERT OR REPLACE INTO panels ({','.join(keys)}) VALUES ({placeholders})"
                vals = [[r.get(k, "") for k in keys] for r in rows]
                cursor.executemany(sql, vals)
            
            # Import SHA256SUMS
            sha_rows = []
            with open(sha256sums, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    parts = line.split(None, 1)
                    if len(parts) == 2:
                        sha_rows.append(parts)
            if sha_rows:
                cursor.executemany(
                    "INSERT OR REPLACE INTO sha256sums (sha256, path) VALUES (?, ?)",
                    sha_rows
                )
            
            # Update sync state
            cursor.execute(
                "INSERT OR REPLACE INTO sync_state (id, commit_hash, synced_at, vault_path) VALUES (1, ?, datetime('now'), ?)",
                (commit_hash, vault_path)
            )
            
            # Commit transaction
            self.conn.commit()
            
        except Exception as e:
            # Rollback on any error
            self.conn.rollback()
            raise RuntimeError(f"Transactional sync failed: {e}")

    def import_index_tsv(self, tsv_path: Path):
        rows = []
        with open(tsv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f, delimiter="\t")
            for row in reader:
                rows.append(row)
        if not rows:
            return
        # Batch insert
        keys = list(rows[0].keys())
        placeholders = ",".join("?" for _ in keys)
        sql = f"INSERT OR REPLACE INTO files ({','.join(keys)}) VALUES ({placeholders})"
        vals = [[r.get(k, "") for k in keys] for r in rows]
        self.conn.executemany(sql, vals)
        self.conn.commit()

    def import_consoles_tsv(self, tsv_path: Path):
        rows = []
        with open(tsv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f, delimiter="\t")
            for row in reader:
                rows.append(row)
        if not rows:
            return
        keys = list(rows[0].keys())
        placeholders = ",".join("?" for _ in keys)
        sql = f"INSERT OR REPLACE INTO consoles ({','.join(keys)}) VALUES ({placeholders})"
        vals = [[r.get(k, "") for k in keys] for r in rows]
        self.conn.executemany(sql, vals)
        self.conn.commit()

    def import_panels_tsv(self, tsv_path: Path):
        rows = []
        with open(tsv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f, delimiter="\t")
            for row in reader:
                rows.append(row)
        if not rows:
            return
        keys = list(rows[0].keys())
        placeholders = ",".join("?" for _ in keys)
        sql = f"INSERT OR REPLACE INTO panels ({','.join(keys)}) VALUES ({placeholders})"
        vals = [[r.get(k, "") for k in keys] for r in rows]
        self.conn.executemany(sql, vals)
        self.conn.commit()

    def import_sha256sums(self, sums_path: Path):
        rows = []
        with open(sums_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                parts = line.split(None, 1)
                if len(parts) == 2:
                    rows.append(parts)
        self.conn.executemany(
            "INSERT OR REPLACE INTO sha256sums (sha256, path) VALUES (?, ?)",
            rows,
        )
        self.conn.commit()

    def search_by_sha256(self, sha256: str) -> list[sqlite3.Row]:
        c = self.conn.execute("SELECT * FROM files WHERE sha256 = ?", (sha256,))
        return c.fetchall()

    def search_by_compatible(self, compat: str) -> list[sqlite3.Row]:
        c = self.conn.execute(
            "SELECT * FROM files WHERE root_compatible LIKE ?", (f"%{compat}%",)
        )
        return c.fetchall()

    def search_by_soc(self, soc: str) -> list[sqlite3.Row]:
        c = self.conn.execute("SELECT * FROM files WHERE soc = ?", (soc,))
        return c.fetchall()

    def search_by_panel_init(self, panel_init: str) -> list[sqlite3.Row]:
        c = self.conn.execute(
            "SELECT * FROM files WHERE panel_init = ?", (panel_init,)
        )
        return c.fetchall()

    def search_by_pmic(self, pmic: str) -> list[sqlite3.Row]:
        c = self.conn.execute("SELECT * FROM files WHERE pmic = ?", (pmic,))
        return c.fetchall()

    def search_by_joypad(self, joypad: str) -> list[sqlite3.Row]:
        c = self.conn.execute(
            "SELECT * FROM files WHERE joypad_compatible LIKE ?", (f"%{joypad}%",)
        )
        return c.fetchall()

    def search_by_resolution(self, resolution: str) -> list[sqlite3.Row]:
        c = self.conn.execute(
            "SELECT * FROM files WHERE resolution = ?", (resolution,)
        )
        return c.fetchall()

    def list_consoles(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM consoles ORDER BY folder").fetchall()

    def list_panels(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM panels ORDER BY panel_init").fetchall()

    def get_file(self, path: str) -> Optional[sqlite3.Row]:
        c = self.conn.execute("SELECT * FROM files WHERE path = ?", (path,))
        return c.fetchone()

    def insert_feature(self, path: str, sha256: str, feats: dict[str, Any]):
        from datetime import datetime, timezone
        self.conn.execute(
            """INSERT OR REPLACE INTO features (
                path, sha256, compatible, model, soc, panel_compatible,
                panel_init, resolution, pmic, joypad_compatible, wifi_chip,
                audio_codecs, usb_compatibles, regulator_count, gpio_count,
                phandle_count, node_count, extracted_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                path,
                sha256,
                feats.get("compatible", ""),
                feats.get("model", ""),
                feats.get("soc", ""),
                feats.get("panel_compatible", ""),
                feats.get("panel_init", ""),
                feats.get("resolution", ""),
                feats.get("pmic", ""),
                feats.get("joypad_compatible", ""),
                feats.get("wifi_chip", ""),
                json.dumps(feats.get("audio_codecs", [])),
                json.dumps(feats.get("usb_compatibles", [])),
                feats.get("regulator_count", 0),
                feats.get("gpio_count", 0),
                feats.get("phandle_count", 0),
                feats.get("node_count", 0),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        self.conn.commit()

    def get_feature(self, sha256: str) -> Optional[dict[str, Any]]:
        row = self.conn.execute(
            "SELECT * FROM features WHERE sha256 = ?", (sha256,)
        ).fetchone()
        if row is None:
            return None
        d = dict(row)
        for k in ("audio_codecs", "usb_compatibles"):
            if d.get(k):
                try:
                    d[k] = json.loads(d[k])
                except Exception:
                    d[k] = []
        return d
