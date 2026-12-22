from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

MIN_DRAG = 8


class CropView(QWidget):
    """Imagen sobre la que se arrastra un rectángulo de recorte."""

    changed = Signal()

    def __init__(self, width, height, parent=None):
        super().__init__(parent)
        self.setFixedSize(width, height)
        self.setCursor(Qt.CrossCursor)
        self.set_pixmap(QPixmap())

    def set_pixmap(self, pixmap):
        self.pixmap = pixmap
        self.selection = QRectF()       # en coordenadas del widget
        self._origin = None
        self.update()

    def _area(self):
        size = self.pixmap.size().scaled(self.size(), Qt.KeepAspectRatio)
        return QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                      size.width(), size.height())

    def fractions(self):
        """(x, y, ancho, alto) entre 0 y 1 respecto a la imagen, o None sin recorte."""
        if self.selection.isEmpty():
            return None
        area = self._area()
        return ((self.selection.x() - area.x()) / area.width(),
                (self.selection.y() - area.y()) / area.height(),
                self.selection.width() / area.width(),
                self.selection.height() / area.height())

    def cropped(self):
        part = self.fractions()
        if not part:
            return self.pixmap
        x, y, w, h = part
        width, height = self.pixmap.width(), self.pixmap.height()
        return self.pixmap.copy(int(x * width), int(y * height), int(w * width), int(h * height))

    def reset(self):
        self.selection = QRectF()
        self.update()
        self.changed.emit()

    def _clamp(self, point):
        area = self._area()
        return QPointF(min(max(point.x(), area.left()), area.right()),
                       min(max(point.y(), area.top()), area.bottom()))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self.pixmap.isNull():
            self._origin = self._clamp(event.position())

    def mouseMoveEvent(self, event):
        if self._origin is not None:
            self.selection = QRectF(self._origin, self._clamp(event.position())).normalized()
            self.update()

    def mouseReleaseEvent(self, event):
        if self._origin is None:
            return
        self._origin = None
        if min(self.selection.width(), self.selection.height()) < MIN_DRAG:
            self.selection = QRectF()
        self.update()
        self.changed.emit()

    def paintEvent(self, _event):
        if self.pixmap.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        area = self._area()
        painter.drawPixmap(area, self.pixmap, QRectF(self.pixmap.rect()))
        if not self.selection.isEmpty():
            shade = QPainterPath()
            shade.addRect(area)
            shade.addRect(self.selection)
            painter.fillPath(shade, QColor(0, 0, 0, 150))
            painter.setPen(QPen(Qt.white, 1))
            painter.drawRect(self.selection)
