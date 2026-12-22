from PySide6.QtCore import QObject, QTimer

DEFAULT_TIMES = 3
DEFAULT_WAIT = 5


class AutoRetry(QObject):
    """Relanza las descargas HTTP/FTP y de yt-dlp que terminan con error."""

    def __init__(self, client, settings, parent=None):
        super().__init__(parent)
        self.client = client
        self.settings = settings
        self._attempts = {}
        self._pending = set()

    def _limit(self, gid):
        own = (self.client.media_info(gid) or {}).get("auto_retry", -1)
        return own if own >= 0 else int(self.settings.value("retry/times", DEFAULT_TIMES))

    def reset(self, gid):
        self._attempts.pop(gid, None)

    def process(self, downloads):
        """Programa los reintentos y marca con "retry" las descargas que esperan uno."""
        wait_ms = int(self.settings.value("retry/wait", DEFAULT_WAIT)) * 1000
        for d in downloads:
            gid = d["gid"]
            if d["raw_status"] != "error" or d["is_torrent"] or not d["uris"]:
                continue
            used, limit = self._attempts.get(gid, 0), self._limit(gid)
            if used >= limit:
                continue
            if gid not in self._pending:
                self._pending.add(gid)
                QTimer.singleShot(wait_ms, self, lambda g=gid: self._retry(g))
            d["retry"] = (used + 1, limit)

    def _retry(self, gid):
        self._pending.discard(gid)
        try:
            if self.client.tell_status(gid).get("status") != "error":
                return
            count = self._attempts[gid] = self._attempts.get(gid, 0) + 1
            new_gid = self.client.restart(gid)
        except Exception:
            return      # la descarga ya no existe o aria2c no responde
        self._attempts[new_gid] = count
