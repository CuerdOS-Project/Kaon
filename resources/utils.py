import os
import shutil

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from resources.i18n import t


def fmt_size(b):
    b = int(b)
    if b < 1024:
        return f"{b} B"
    if b < 1024 ** 2:
        return f"{b / 1024:.1f} KB"
    if b < 1024 ** 3:
        return f"{b / 1024 ** 2:.1f} MB"
    return f"{b / 1024 ** 3:.2f} GB"


def fmt_speed(bps):
    bps = int(bps)
    if bps < 1024:
        return f"{bps} B/s"
    if bps < 1024 ** 2:
        return f"{bps / 1024:.1f} KB/s"
    return f"{bps / 1024 ** 2:.1f} MB/s"


def fmt_stats(gs):
    return t("stats.line",
             down=fmt_speed(gs.get("downloadSpeed", 0)), up=fmt_speed(gs.get("uploadSpeed", 0)),
             active=gs.get("numActive", "0"), waiting=gs.get("numWaiting", "0"),
             stopped=gs.get("numStopped", "0"))


def fmt_eta(seconds):
    if seconds is None or seconds < 0:
        return "—"
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m {s:02d}s"
    return f"{s}s"


def open_path(path):
    """Abre un archivo o carpeta con la aplicación predeterminada."""
    if not path or not os.path.exists(path):
        return False
    return QDesktopServices.openUrl(QUrl.fromLocalFile(path))


def delete_download_files(paths, base_dir, folder=None):
    """
    Borra del disco los archivos de una descarga (y sus ficheros .aria2).
    Si `folder` se indica (torrent multiarchivo), se borra la carpeta entera.
    Nunca borra fuera de `base_dir`.
    """
    base = os.path.abspath(base_dir)

    def inside(p):
        ap = os.path.abspath(p)
        return ap != base and ap.startswith(base + os.sep)

    deleted = 0
    if folder and os.path.isdir(folder) and inside(folder):
        shutil.rmtree(folder, ignore_errors=True)
        deleted += 1
        if os.path.exists(folder + ".aria2"):
            os.remove(folder + ".aria2")
    for p in paths:
        for candidate in (p, p + ".aria2"):
            if os.path.isfile(candidate) and inside(candidate):
                try:
                    os.remove(candidate)
                    deleted += 1
                except OSError:
                    pass
    return deleted
