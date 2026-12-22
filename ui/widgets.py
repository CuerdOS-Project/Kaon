import json

from PySide6.QtCore import QProcess, QTimer, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget
)

from pluto.media import cookie_args, find_ffmpeg, find_ytdlp
from resources.i18n import t
from ui.cropview import CropView

COVER_WIDTH, COVER_HEIGHT = 448, 252
COVER_TIMEOUT_MS = 45000


class CollapsibleSection(QWidget):
    """Sección plegable que recuerda en los ajustes si quedó abierta."""

    def __init__(self, title, settings, key, expanded=False, parent=None):
        super().__init__(parent)
        self.settings, self.key = settings, f"ui/section_{key}"
        self.header = QToolButton()
        self.header.setText(title)
        self.header.setCheckable(True)
        self.header.setAutoRaise(True)
        self.header.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.body = QWidget()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.header)
        layout.addWidget(self.body)
        is_open = str(settings.value(self.key, expanded)).lower() == "true"
        self.header.setChecked(is_open)
        self._show(is_open)
        self.header.toggled.connect(self._toggle)

    def _show(self, is_open):
        self.header.setArrowType(Qt.DownArrow if is_open else Qt.RightArrow)
        self.body.setVisible(is_open)

    def _toggle(self, is_open):
        self._show(is_open)
        self.settings.setValue(self.key, is_open)
        self.window().adjustSize()


class CoverPreview(QWidget):
    """Datos y carátula de un enlace: yt-dlp da los datos y ffmpeg convierte la imagen a PNG."""

    cropped = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._proc = None
        self._title = ""
        self.url = ""
        self.image = CropView(COVER_WIDTH, COVER_HEIGHT)
        self.image.changed.connect(self._on_crop)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.PlainText)
        self.reset_btn = QPushButton(t("cover.reset"))
        self.reset_btn.clicked.connect(self.image.reset)
        self.save_btn = QPushButton(t("cover.save"))
        self.save_btn.clicked.connect(self._save)
        hint = QLabel(t("cover.hint"))
        hint.setEnabled(False)
        buttons = QHBoxLayout()
        buttons.addWidget(hint, 1)
        buttons.addWidget(self.reset_btn)
        buttons.addWidget(self.save_btn)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.info)
        layout.addWidget(self.image, 0, Qt.AlignHCenter)
        layout.addLayout(buttons)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fail)
        self.clear()

    def clear(self):
        self.cancel()
        self.url = ""
        self.image.set_pixmap(QPixmap())
        self.info.setText(t("cover.need_url"))
        self.save_btn.setEnabled(False)
        self.reset_btn.setEnabled(False)
        self.cropped.emit()

    def crop(self):
        """Recorte como "x,y,ancho,alto" en fracciones de la imagen; vacío si no hay."""
        part = self.image.fractions()
        return ",".join(f"{v:.4f}" for v in part) if part else ""

    def _on_crop(self):
        self.reset_btn.setEnabled(bool(self.crop()))
        self.cropped.emit()

    def cancel(self):
        self._timer.stop()
        proc, self._proc = self._proc, None
        if proc:
            proc.finished.disconnect()
            proc.kill()
            proc.waitForFinished(500)

    def load(self, url, media):
        self.clear()
        self.url = url
        base = find_ytdlp()
        if not base or not find_ffmpeg():
            self._fail()
            return
        self.info.setText(t("cover.loading"))
        args = base[1:] + ["-J", "--flat-playlist", "--no-warnings", "--ignore-no-formats-error",
                           "--yes-playlist" if media.get("playlist") else "--no-playlist",
                           *cookie_args(media), "--", url]
        self._run(base[0], args, self._on_info)

    def _run(self, program, args, done):
        proc = self._proc = QProcess(self)
        proc.finished.connect(lambda code, _status: self._finished(proc, code, done))
        proc.errorOccurred.connect(
            lambda error: self._fail() if error == QProcess.FailedToStart else None)
        self._timer.start(COVER_TIMEOUT_MS)
        proc.start(program, args)

    def _finished(self, proc, code, done):
        self._timer.stop()
        self._proc = None
        data = bytes(proc.readAllStandardOutput())
        proc.deleteLater()
        if code != 0 or not data:
            self._fail()
        else:
            done(data)

    def _on_info(self, data):
        try:
            info = json.loads(data)
            entry = (info.get("entries") or [info])[0]
            thumbs = entry.get("thumbnails") or info.get("thumbnails") or []
            image_url = entry.get("thumbnail") or info.get("thumbnail") or thumbs[-1]["url"]
        except (ValueError, KeyError, IndexError, AttributeError):
            self._fail()
            return
        if not str(image_url).startswith(("http://", "https://")):
            self._fail()
            return
        self._title = info.get("title") or ""
        seconds = int(info.get("duration") or 0)
        length = f"{seconds // 60}:{seconds % 60:02d}" if seconds else ""
        lines = (self._title, info.get("uploader") or info.get("channel") or "", length)
        self.info.setText("\n".join(x for x in lines if x))
        self._run(find_ffmpeg(), ["-v", "error", "-i", image_url, "-frames:v", "1",
                                  "-f", "image2pipe", "-c:v", "png", "pipe:1"], self._on_image)

    def _on_image(self, data):
        pixmap = QPixmap()
        if not pixmap.loadFromData(data):
            self._fail()
            return
        self.image.set_pixmap(pixmap)
        self.save_btn.setEnabled(True)

    def _fail(self):
        self.cancel()
        self.url = ""       # permite reintentar al volver a la pestaña
        self.info.setText(t("cover.failed"))

    def _save(self):
        name = (self._title or "cover").replace("/", "_")[:120]
        path, _ = QFileDialog.getSaveFileName(
            self, t("cover.save"), f"{name}.png", "PNG (*.png);;JPEG (*.jpg)")
        if path and not self.image.cropped().save(path):
            self.info.setText(t("cover.save_failed"))
