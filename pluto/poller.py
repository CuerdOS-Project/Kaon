import os
import time
import threading

from PySide6.QtCore import QThread, Signal


def parse_download(d, state):
    """
    Normaliza un status de aria2 y distingue archivo vs carpeta.

    kind:
      "folder"   -> torrent con varios archivos (se descarga en una carpeta)
      "file"     -> archivo único (HTTP/FTP/metalink)
      "torrent1" -> torrent de un solo archivo
      "metadata" -> magnet obteniendo metadatos
    """
    gid = d.get("gid", "")
    bt = d.get("bittorrent") or {}
    bt_name = (bt.get("info") or {}).get("name", "")
    files = d.get("files") or []
    base_dir = d.get("dir", "")
    paths = [f.get("path", "") for f in files if f.get("path")]
    is_torrent = bool(bt) or bool(d.get("infoHash"))
    is_folder = is_torrent and len(files) > 1 and bool(bt_name)

    if is_folder:
        target = os.path.join(base_dir, bt_name)
    elif paths:
        target = paths[0]
    else:
        target = ""

    name = bt_name or (os.path.basename(paths[0]) if paths else "") or gid

    if name.startswith("[METADATA]") or (paths and os.path.basename(paths[0]).startswith("[METADATA]")):
        kind = "metadata"
    elif is_folder:
        kind = "folder"
    elif is_torrent:
        kind = "torrent1"
    else:
        kind = "file"

    total = int(d.get("totalLength", 0))
    completed = int(d.get("completedLength", 0))
    speed = int(d.get("downloadSpeed", 0))
    upload = int(d.get("uploadSpeed", 0))

    uris = []
    for f in files[:1]:
        for u in f.get("uris", []) or []:
            if u.get("uri") and u["uri"] not in uris:
                uris.append(u["uri"])

    return {
        "gid": gid, "name": name, "status": state, "raw_status": d.get("status", ""),
        "progress": (completed / total * 100) if total > 0 else 0,
        "speed": speed, "upload": upload,
        "total": total, "completed": completed,
        "dir": base_dir,
        "errorCode": d.get("errorCode", "0"),
        "errorMessage": d.get("errorMessage", ""),
        "is_torrent": is_torrent,
        "is_folder": is_folder,
        "kind": kind,
        "file_count": len(files),
        "target_path": target,
        "file_paths": paths,
        "uris": uris,
        "info_hash": d.get("infoHash", ""),
    }


class RpcPoller(QThread):
    updated = Signal(list)
    global_stat = Signal(dict)

    def __init__(self, client):
        super().__init__()
        self.client = client
        self.running = True
        self._wake = threading.Event()

    def run(self):
        while self.running:
            try:
                downloads = []
                for d in self.client.tell_active():
                    downloads.append(parse_download(d, "active"))
                for d in self.client.tell_waiting(0, 30):
                    downloads.append(parse_download(d, d.get("status", "waiting")))
                for d in self.client.tell_stopped(0, 30):
                    downloads.append(parse_download(d, "stopped"))
                self.updated.emit(downloads)
                try:
                    self.global_stat.emit(self.client.get_global_stat())
                except Exception:
                    pass
            except Exception:
                pass
            self._wake.wait(1.0); self._wake.clear()

    def stop(self):
        self.running = False
        self._wake.set()
