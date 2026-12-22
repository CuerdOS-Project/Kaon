"""Compartir archivos descargados: arrastrarlos a otros programas, copiarlos al portapapeles
(para pegar en el gestor de archivos) o copiarlos a cualquier carpeta o dispositivo."""
import json
import os

from PySide6.QtCore import QFileInfo, QMimeData, QStandardPaths, QStorageInfo, QThread, QUrl, Qt, Signal
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFileIconProvider, QMessageBox, QProgressDialog, QStyle
)

from resources.fileops import CopyCancelled, copy_paths
from resources.i18n import t

INTERNAL_MIME = "application/x-kaon-internal"     # marca los arrastres que salen de Kaon
RECENT_KEY = "copy/recent"
MAX_RECENT = 5

_QUICK = (
    (QStandardPaths.DesktopLocation, "dest.desktop"),
    (QStandardPaths.DocumentsLocation, "dest.documents"),
    (QStandardPaths.MoviesLocation, "dest.videos"),
    (QStandardPaths.MusicLocation, "dest.music"),
    (QStandardPaths.PicturesLocation, "dest.pictures"),
    (QStandardPaths.DownloadLocation, "dest.downloads"),
    (QStandardPaths.HomeLocation, "dest.home"),
)


def file_mime(paths):
    """MIME con las rutas como archivos: lo entienden gestores de archivos, editores, chats..."""
    md = QMimeData()
    urls = [QUrl.fromLocalFile(p) for p in paths]
    md.setUrls(urls)
    encoded = "\n".join(u.toString(QUrl.FullyEncoded) for u in urls)
    md.setData("x-special/gnome-copied-files", ("copy\n" + encoded).encode())   # GNOME/Nemo/Caja...
    md.setData("application/x-kde-cutselection", b"0")                          # KDE/Dolphin: copiar
    md.setText("\n".join(paths))
    return md


def set_clipboard_files(paths):
    QApplication.clipboard().setMimeData(file_mime(paths))


def start_file_drag(source, paths):
    """Inicia un arrastre de archivos desde `source` hacia otra aplicación."""
    paths = [p for p in paths if os.path.exists(p)]
    if not paths:
        return
    md = file_mime(paths)
    md.setData(INTERNAL_MIME, b"1")
    drag = QDrag(source)
    drag.setMimeData(md)
    drag.setPixmap(QFileIconProvider().icon(QFileInfo(paths[0])).pixmap(48, 48))
    drag.exec(Qt.CopyAction | Qt.LinkAction, Qt.CopyAction)


# ---------------------------------------------------------------- destinos
def quick_destinations():
    """[(etiqueta, carpeta)] de carpetas habituales que existen."""
    out, seen = [], set()
    for loc, key in _QUICK:
        p = QStandardPaths.writableLocation(loc)
        if p and os.path.isdir(p) and p not in seen:
            seen.add(p)
            out.append((t(key), p))
    return out


def mounted_devices():
    """[(etiqueta, ruta)] de USB/discos externos montados y con escritura."""
    out = []
    for v in QStorageInfo.mountedVolumes():
        root = v.rootPath()
        if v.isValid() and v.isReady() and not v.isReadOnly() and \
                root.startswith(("/media/", "/run/media/", "/mnt/")):
            name = v.displayName() or os.path.basename(root)
            out.append((f"{name} ({root})", root))
    return out


def _recent(settings):
    try:
        data = json.loads(settings.value(RECENT_KEY, "[]") or "[]")
        return [p for p in data if isinstance(p, str) and os.path.isdir(p)]
    except (TypeError, ValueError):
        return []


def _remember(settings, dest):
    items = [dest] + [p for p in _recent(settings) if p != dest]
    settings.setValue(RECENT_KEY, json.dumps(items[:MAX_RECENT]))


# ---------------------------------------------------------------- copia con progreso
class FileCopyThread(QThread):
    progress = Signal(int, int, str)
    done = Signal(list)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, paths, dest, parent=None):
        super().__init__(parent)
        self.paths, self.dest = list(paths), dest
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            created = copy_paths(self.paths, self.dest,
                                 lambda d, tot, n: self.progress.emit(d, tot, n),
                                 lambda: self._cancel)
            self.done.emit(created)
        except CopyCancelled:
            self.cancelled.emit()
        except ValueError as e:
            self.failed.emit(t("err.copy_into_self") if str(e) == "copy_into_self" else str(e))
        except Exception as e:
            self.failed.emit(str(e))


def copy_with_progress(parent, paths, dest, say, settings=None):
    """Copia `paths` a `dest` en segundo plano, con barra de progreso cancelable."""
    if not paths or not dest:
        return None
    if settings is not None:
        _remember(settings, dest)
    dlg = QProgressDialog(t("copy.progress", dest=dest), t("copy.cancel"), 0, 100, parent)
    dlg.setWindowTitle(t("copy.title"))
    dlg.setWindowModality(Qt.WindowModal)
    dlg.setMinimumDuration(500)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    th = FileCopyThread(paths, dest, parent)
    keep = parent.__dict__.setdefault("_copy_threads", [])
    keep.append(th)

    def finish():
        dlg.close()
        dlg.deleteLater()
        if th in keep:
            keep.remove(th)

    th.progress.connect(lambda d, tot, _n: dlg.setValue(int(d * 100 / tot) if tot else 100))
    th.done.connect(lambda created: (finish(), say(t("status.file_copied_to", n=len(created), dest=dest))))
    th.cancelled.connect(lambda: (finish(), say(t("status.copy_cancelled"))))
    th.failed.connect(lambda msg: (finish(), QMessageBox.warning(parent, t("copy.title"),
                                                                 t("err.copy", error=msg)),
                                   say(t("err.copy", error=msg))))
    dlg.canceled.connect(th.cancel)
    th.finished.connect(th.deleteLater)
    th.start()
    return th


def choose_and_copy(parent, paths, say, settings=None):
    start = (_recent(settings) or [os.path.expanduser("~")])[0] if settings is not None \
        else os.path.expanduser("~")
    dest = QFileDialog.getExistingDirectory(parent, t("copy.choose"), start)
    if dest:
        copy_with_progress(parent, paths, dest, say, settings)


def add_copy_actions(menu, paths, parent, say, settings=None, enabled=True):
    """Añade a `menu` «Copiar archivo» (portapapeles) y «Copiar archivo a ▸ …» (cualquier carpeta)."""
    sty = parent.style()
    paths = list(paths)
    ok = enabled and bool(paths)

    act = menu.addAction(sty.standardIcon(QStyle.SP_FileDialogContentsView), t("menu.copy_file"))
    act.setEnabled(ok)
    act.triggered.connect(lambda checked=False: (set_clipboard_files(paths),
                                                 say(t("status.file_copied_clip"))))

    sub = menu.addMenu(sty.standardIcon(QStyle.SP_DirLinkIcon), t("menu.copy_file_to"))
    sub.setEnabled(ok)
    if not ok:
        return

    def add_dest(label, path):
        a = sub.addAction(sty.standardIcon(QStyle.SP_DirIcon), label)
        a.setToolTip(path)
        a.triggered.connect(lambda checked=False, p=path: copy_with_progress(
            parent, paths, p, say, settings))

    for label, path in quick_destinations():
        add_dest(label, path)
    devices = mounted_devices()
    if devices:
        sub.addSeparator()
        for label, path in devices:
            add_dest(label, path)
    recent = _recent(settings) if settings is not None else []
    if recent:
        sub.addSeparator()
        sub.addAction(t("menu.copy_file_recent")).setEnabled(False)
        for p in recent:
            add_dest(p, p)
    sub.addSeparator()
    other = sub.addAction(sty.standardIcon(QStyle.SP_DialogOpenButton), t("menu.copy_file_other"))
    other.triggered.connect(lambda checked=False: choose_and_copy(parent, paths, say, settings))
