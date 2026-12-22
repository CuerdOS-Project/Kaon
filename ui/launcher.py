from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QGridLayout, QMenu, QToolButton, QWidget, QWidgetAction

from resources.icons import icon

COLUMNS = 2
TILE = QSize(112, 96)
ICON = QSize(48, 48)


class LauncherMenu(QMenu):
    """Menú desplegable en mosaico: icono grande y nombre debajo."""

    def __init__(self, entries, parent=None):
        """entries: (icono, nombre, descripción, función)."""
        super().__init__(parent)
        panel = QWidget()
        grid = QGridLayout(panel)
        grid.setContentsMargins(8, 8, 8, 8)
        grid.setSpacing(6)
        for i, (name, label, tip, slot) in enumerate(entries):
            button = QToolButton()
            button.setText(label)
            button.setToolTip(tip)
            button.setIcon(icon(name))
            button.setIconSize(ICON)
            button.setFixedSize(TILE)
            button.setAutoRaise(True)
            button.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            button.clicked.connect(lambda _checked=False, f=slot: self._run(f))
            grid.addWidget(button, i // COLUMNS, i % COLUMNS)
        action = QWidgetAction(self)
        action.setDefaultWidget(panel)
        self.addAction(action)

    def _run(self, slot):
        self.close()
        slot()
