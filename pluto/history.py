"""Historial de descargas en una base de datos SQLite (sqlite3 de la biblioteca estándar).

Nunca interrumpe la aplicación: si la base no se puede abrir, `ok` queda en False y las
operaciones no hacen nada."""
import json
import os
import sqlite3
import threading

SCHEMA_VERSION = 2
SCHEMA = """
CREATE TABLE IF NOT EXISTS downloads (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    gid         TEXT    NOT NULL UNIQUE,
    name        TEXT    NOT NULL,
    url         TEXT    NOT NULL DEFAULT '',
    path        TEXT    NOT NULL DEFAULT '',
    dir         TEXT    NOT NULL DEFAULT '',
    kind        TEXT    NOT NULL DEFAULT 'file',
    source      TEXT    NOT NULL DEFAULT 'aria2',
    size        INTEGER NOT NULL DEFAULT 0,
    status      TEXT    NOT NULL,
    error       TEXT    NOT NULL DEFAULT '',
    media       TEXT    NOT NULL DEFAULT '',
    added_at    INTEGER NOT NULL,
    finished_at INTEGER NOT NULL,
    files       TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_downloads_finished ON downloads(finished_at DESC);
"""
COLUMNS = ("gid", "name", "url", "path", "dir", "kind", "source", "size", "status",
           "error", "media", "added_at", "finished_at", "files")


def default_db_path():
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "kaon", "history.db")


def _like(text):
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def entry_from_info(info, added_at, finished_at, media=None):
    """Convierte una descarga normalizada (poller.parse_download) en una fila del historial.
    Devuelve None si no debe guardarse (cancelada por el usuario o solo metadatos)."""
    raw = info.get("raw_status") or ""
    if raw == "removed" or info.get("kind") == "metadata":
        return None
    gid = info["gid"]
    failed = raw == "error" or info.get("errorCode", "0") != "0"
    if info.get("is_torrent") and info.get("info_hash"):
        url = f"magnet:?xt=urn:btih:{info['info_hash']}"
    else:
        url = info["uris"][0] if info.get("uris") else ""
    if media is not None:
        source = "media"
    elif gid.startswith("kaon-"):
        source = "helper"
    else:
        source = "aria2"
    return {
        "gid": gid, "name": info.get("name") or gid, "url": url,
        "path": info.get("target_path") or "", "dir": info.get("dir") or "",
        "kind": info.get("kind") or "file", "source": source,
        "size": int(info.get("total") or info.get("completed") or 0),
        "status": "error" if failed else "complete",
        "error": (info.get("errorMessage") or "") if failed else "",
        "media": json.dumps(media) if media else "",
        "added_at": int(added_at), "finished_at": int(finished_at),
        "files": json.dumps(info.get("file_paths") or []),
    }


class HistoryDB:
    def __init__(self, path=None):
        self.path = path or default_db_path()
        self.ok = False
        self._lock = threading.Lock()
        self._conn = None
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            self._conn = sqlite3.connect(self.path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            with self._lock, self._conn:
                self._conn.executescript(SCHEMA)
                columns = [r["name"] for r in self._conn.execute("PRAGMA table_info(downloads)")]
                if "files" not in columns:      # base creada por una versión anterior
                    self._conn.execute("ALTER TABLE downloads ADD COLUMN files TEXT NOT NULL DEFAULT ''")
                self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            self.ok = True
        except (OSError, sqlite3.Error):
            self.close()

    # ---------- escritura ----------
    def record(self, entry):
        """Guarda una descarga terminada. Devuelve True si es nueva (el gid es único)."""
        if not self.ok:
            return False
        try:
            with self._lock, self._conn:
                cur = self._conn.execute(
                    f"INSERT OR IGNORE INTO downloads ({','.join(COLUMNS)}) "
                    f"VALUES ({','.join('?' * len(COLUMNS))})",
                    [entry[c] for c in COLUMNS])
                return cur.rowcount > 0
        except sqlite3.Error:
            return False

    def delete(self, ids):
        ids = [int(i) for i in ids]
        if not self.ok or not ids:
            return 0
        try:
            with self._lock, self._conn:
                cur = self._conn.execute(
                    f"DELETE FROM downloads WHERE id IN ({','.join('?' * len(ids))})", ids)
                return cur.rowcount
        except sqlite3.Error:
            return 0

    def clear(self):
        if not self.ok:
            return 0
        try:
            with self._lock, self._conn:
                n = self._conn.execute("DELETE FROM downloads").rowcount
            with self._lock:
                self._conn.execute("VACUUM")
            return n
        except sqlite3.Error:
            return 0

    def prune(self, max_entries):
        """Conserva solo las `max_entries` más recientes (0 = sin límite)."""
        if not self.ok or max_entries <= 0:
            return 0
        try:
            with self._lock, self._conn:
                return self._conn.execute(
                    "DELETE FROM downloads WHERE id NOT IN "
                    "(SELECT id FROM downloads ORDER BY finished_at DESC, id DESC LIMIT ?)",
                    (int(max_entries),)).rowcount
        except sqlite3.Error:
            return 0

    # ---------- lectura ----------
    def query(self, search="", status="", limit=1000):
        if not self.ok:
            return []
        where, args = [], []
        if status in ("complete", "error"):
            where.append("status = ?")
            args.append(status)
        for word in search.split():
            where.append("(name LIKE ? ESCAPE '\\' OR url LIKE ? ESCAPE '\\' OR path LIKE ? ESCAPE '\\')")
            args += [_like(word)] * 3
        sql = "SELECT * FROM downloads" + (" WHERE " + " AND ".join(where) if where else "") \
            + " ORDER BY finished_at DESC, id DESC LIMIT ?"
        try:
            with self._lock:
                return [dict(r) for r in self._conn.execute(sql, args + [int(limit)])]
        except sqlite3.Error:
            return []

    def count(self):
        if not self.ok:
            return 0
        try:
            with self._lock:
                return self._conn.execute("SELECT COUNT(*) FROM downloads").fetchone()[0]
        except sqlite3.Error:
            return 0

    def close(self):
        if self._conn is not None:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass
        self._conn = None
        self.ok = False
