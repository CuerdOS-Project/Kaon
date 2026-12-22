import json

from PySide6.QtCore import QEvent, Qt, Slot
from PySide6.QtGui import QFont, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QMenu, QHeaderView, QProgressBar, QPushButton, QStyle, QTableWidget,
    QTableWidgetItem, QWidget
)

from resources.fileops import download_paths, is_complete
from resources.i18n import t
from resources.utils import fmt_speed
from ui.fileshare import start_file_drag

COL_NAME, COL_PROGRESS, COL_SPEED, COL_UP, COL_STATE, COL_TYPE, COL_FILES, COL_ACTIONS = range(8)
HEADER_KEYS = ["col.name", "col.progress", "col.speed", "col.up",
               "col.state", "col.type", "col.files", "col.actions"]
ROLE_INFO = Qt.UserRole + 1
DEFAULT_WIDTHS = [300, 130, 90, 90, 100, 130, 84, 150]
MIN_WIDTHS = [120, 80, 86, 70, 90, 90, 82, 146]
LEGACY_COMPACT_HIDDEN = {COL_UP, COL_TYPE, COL_FILES}
VIEW_STYLES = {
    "medium": {"row": 36, "button": (34, 30), "progress": 16, "font_delta": 0},
    "large": {"row": 48, "button": (34, 36), "progress": 22, "font_delta": 1},
    "compact": {"row": 28, "button": (24, 22), "progress": 12, "font_delta": -1},
}


class DownloadsTable(QTableWidget):
    """Las columnas siempre ocupan exactamente el ancho visible: se reparten por
    proporción, nunca hay barra horizontal y la proporción se recuerda entre sesiones."""

    def __init__(self, actions, parent=None):
        super().__init__(0, len(HEADER_KEYS), parent)
        self.actions = actions
        self.view_mode = "medium"
        self._base_font = QFont(self.font())
        self._weights = list(DEFAULT_WIDTHS)
        self._fitting = False
        self._row_by_gid = {}
        self.setHorizontalHeaderLabels([t(k) for k in HEADER_KEYS])
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMinimumWidth(sum(MIN_WIDTHS) + 30)

        hh = self.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setSectionsMovable(True)
        hh.setStretchLastSection(False)
        hh.setMinimumSectionSize(50)
        hh.setContextMenuPolicy(Qt.CustomContextMenu)
        hh.customContextMenuRequested.connect(self._on_header_menu)
        hh.sectionResized.connect(self._on_section_resized)

        self.setSelectionBehavior(QTableWidget.SelectRows)
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.verticalHeader().setVisible(False)
        self.setShowGrid(True)

        # Arrastrar filas terminadas hacia otro programa o carpeta copia el archivo.
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)
        self.setDefaultDropAction(Qt.CopyAction)

        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu)
        self.cellDoubleClicked.connect(self._on_double_click)

    # ---------- ajuste de columnas ----------
    def _visible(self):
        hh = self.horizontalHeader()
        order = (hh.logicalIndex(v) for v in range(hh.count()))
        return [c for c in order if not hh.isSectionHidden(c)]

    def _distribute(self, total, columns):
        widths, free, remaining = {}, list(columns), total
        while free:
            wsum = sum(self._weights[c] for c in free)
            low = [c for c in free if remaining * self._weights[c] / wsum < MIN_WIDTHS[c]]
            if not low:
                break
            for c in low:
                widths[c] = MIN_WIDTHS[c]
                remaining -= MIN_WIDTHS[c]
                free.remove(c)
        if free:
            wsum = sum(self._weights[c] for c in free)
            for c in free:
                widths[c] = max(int(remaining * self._weights[c] / wsum), MIN_WIDTHS[c])
            widths[free[-1]] += remaining - sum(widths[c] for c in free)
        return widths

    def _apply_widths(self, widths):
        hh = self.horizontalHeader()
        self._fitting = True
        try:
            for c, w in widths.items():
                hh.resizeSection(c, max(w, MIN_WIDTHS[c]))
        finally:
            self._fitting = False

    def _fit(self):
        total, columns = self.viewport().width(), self._visible()
        if total > 0 and columns:
            self._apply_widths(self._distribute(total, columns))

    def viewportEvent(self, event):
        handled = super().viewportEvent(event)
        if event.type() == QEvent.Resize:
            self._fit()
        return handled

    def _on_section_resized(self, logical, _old, new):
        hh = self.horizontalHeader()
        if self._fitting or hh.isSectionHidden(logical):
            return
        columns = self._visible()
        i = columns.index(logical)
        neighbours = columns[i + 1:] or columns[:i][::-1]
        widths = {c: hh.sectionSize(c) for c in columns}
        widths[logical] = max(new, MIN_WIDTHS[logical])
        excess = sum(widths.values()) - self.viewport().width()
        for c in neighbours:
            take = min(excess, widths[c] - MIN_WIDTHS[c]) if excess > 0 else excess
            widths[c] -= take
            excess -= take
            if excess <= 0:
                break
        if excess > 0:
            widths[logical] -= excess
        for c in columns:
            self._weights[c] = widths[c]
        self._apply_widths(widths)

    # ---------- columnas ----------
    def _set_visible(self, logical, visible):
        self._fitting = True
        self.horizontalHeader().setSectionHidden(logical, not visible)
        self._fitting = False
        self._fit()

    def _on_header_menu(self, pos):
        hh = self.horizontalHeader()
        menu = QMenu(self)
        for logical in range(self.columnCount()):
            act = menu.addAction(t(HEADER_KEYS[logical]))
            act.setCheckable(True)
            act.setChecked(not hh.isSectionHidden(logical))
            act.setEnabled(logical != COL_NAME)
            act.toggled.connect(lambda checked, c=logical: self._set_visible(c, checked))
        menu.addSeparator()
        menu.addAction(t("menu.reset_columns"), self.reset_columns)
        menu.exec(hh.mapToGlobal(pos))

    def reset_columns(self):
        hh = self.horizontalHeader()
        self._fitting = True
        for logical in range(self.columnCount()):
            hh.setSectionHidden(logical, False)
            hh.moveSection(hh.visualIndex(logical), logical)
        self._fitting = False
        self._weights = list(DEFAULT_WIDTHS)
        self._fit()

    def set_view_mode(self, mode):
        mode = {"original": "medium", "detailed": "large"}.get(mode, mode)
        if mode not in VIEW_STYLES:
            mode = "medium"
        self.view_mode = mode
        hh = self.horizontalHeader()
        if mode == "compact":
            # Desoculta las columnas que ocultaba el modo compacto de la versión anterior.
            self._fitting = True
            for column in LEGACY_COMPACT_HIDDEN:
                hh.setSectionHidden(column, False)
            self._fitting = False

        style = VIEW_STYLES[mode]
        font = QFont(self._base_font)
        point_size = font.pointSize()
        if point_size > 0:
            font.setPointSize(max(8, point_size + style["font_delta"]))
        self.setFont(font)
        for row in range(self.rowCount()):
            self._apply_view_to_row(row)
        self._fit()

    def _apply_view_to_row(self, row):
        style = VIEW_STYLES[self.view_mode]
        self.setRowHeight(row, style["row"])
        cell = self.cellWidget(row, COL_PROGRESS)
        progress = cell.findChild(QProgressBar) if cell else None
        if progress:
            progress.setFixedHeight(style["progress"])
        actions = self.cellWidget(row, COL_ACTIONS)
        if actions:
            width, height = style["button"]
            for button in actions.findChildren(QPushButton):
                button.setFixedSize(width, height)
        cell = self.cellWidget(row, COL_FILES)
        files_button = cell.findChild(QPushButton) if cell else None
        if files_button:
            width, height = style["button"]
            files_button.setFixedSize(width, height)

    def save_layout(self):
        hh = self.horizontalHeader()
        return json.dumps({
            "order": [hh.logicalIndex(v) for v in range(hh.count())],
            "hidden": [c for c in range(hh.count()) if hh.isSectionHidden(c)],
            "weights": self._weights,
        })

    def restore_layout(self, raw):
        n = self.columnCount()
        try:
            data = json.loads(raw)
            order, hidden = list(data["order"]), set(data["hidden"])
            weights = [max(int(w), 1) for w in data["weights"]]
            if sorted(order) != list(range(n)) or len(weights) != n:
                return
        except (TypeError, ValueError, KeyError):
            return
        hh = self.horizontalHeader()
        self._fitting = True
        for visual, logical in enumerate(order):
            hh.moveSection(hh.visualIndex(logical), visual)
        for c in range(n):
            hh.setSectionHidden(c, c in hidden and c != COL_NAME)
        self._fitting = False
        self._weights = weights
        self._fit()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.rowCount() == 0:          # ayuda cuando la lista está vacía
            painter = QPainter(self.viewport())
            painter.setPen(self.palette().color(self.palette().ColorRole.PlaceholderText))
            painter.drawText(self.viewport().rect(), Qt.AlignCenter | Qt.TextWordWrap, t("table.empty_hint"))
            painter.end()

    # ---------- arrastrar archivos ----------
    def draggable_paths(self):
        """Archivos/carpetas existentes de las filas seleccionadas que ya terminaron."""
        paths = []
        for row in sorted({i.row() for i in self.selectedIndexes()}):
            item = self.item(row, COL_NAME)
            info = item.data(ROLE_INFO) if item else None
            if info and is_complete(info):
                paths += [p for p in download_paths(info) if p not in paths]
        return paths

    def startDrag(self, supported_actions):
        paths = self.draggable_paths()
        if paths:
            start_file_drag(self, paths)

    # ---------- helpers ----------
    def gid_at(self, row):
        it = self.item(row, COL_NAME)
        return it.data(Qt.UserRole) if it else None

    def row_for_gid(self, gid):
        for row in range(self.rowCount()):
            if self.gid_at(row) == gid:
                return row
        return -1

    # ---------- eventos ----------
    @Slot(object)
    def _on_context_menu(self, pos):
        row = self.rowAt(pos.y())
        if row < 0:
            self.clearSelection()
            self.actions.win.show_empty_menu(self.viewport().mapToGlobal(pos))
            return
        self.selectRow(row)
        gid = self.gid_at(row)
        if gid:
            self.actions.show_menu(gid, self.viewport().mapToGlobal(pos))

    @Slot(int, int)
    def _on_double_click(self, row, _col):
        gid = self.gid_at(row)
        if gid:
            self.actions.open_default(gid)

    def _btn_gid(self):
        return self.sender().property("gid")

    def _on_toggle(self):
        gid = self._btn_gid()
        row = self.row_for_gid(gid)
        if row < 0:
            return
        d = self.item(row, COL_NAME).data(ROLE_INFO)
        if d["raw_status"] == "error":
            self.actions.retry(gid)
        else:
            self.actions.toggle(gid, d["status"])

    def _on_options(self):
        self.actions.edit_options(self._btn_gid())

    def _on_files(self):
        self.actions.select_files(self._btn_gid())

    def _on_menu_button(self):
        btn = self.sender()
        self.actions.show_menu(btn.property("gid"),
                               btn.mapToGlobal(btn.rect().bottomLeft()))

    def _on_remove(self):
        self.actions.remove(self._btn_gid())

    # ---------- actualización ----------
    @Slot(list)
    def update_downloads(self, downloads):
        incoming = {d["gid"]: d for d in downloads if d.get("gid")}
        self.setUpdatesEnabled(False)
        try:
            for gid, d in incoming.items():
                row = self._row_by_gid.get(gid, -1)
                if row >= 0 and row < self.rowCount():
                    if self.item(row, COL_NAME).data(ROLE_INFO) != d:
                        self._update_row(row, d)
                else:
                    row = self.rowCount(); self.insertRow(row); self._build_row(row, d); self._update_row(row, d); self._row_by_gid[gid] = row
            stale = [(self._row_by_gid[gid], gid) for gid in list(self._row_by_gid) if gid not in incoming]
            for row, gid in sorted(stale, reverse=True):
                self.removeRow(row)
                self._row_by_gid.pop(gid, None)
            # QTableWidget shifts row indexes after removals; rebuild the small index once per batch.
            self._row_by_gid = {self.gid_at(r): r for r in range(self.rowCount()) if self.gid_at(r)}
        finally:
            self.setUpdatesEnabled(True)
            self.viewport().update()

    def _mk_btn(self, icon=None, text=None, tip="", slot=None, gid=""):
        b = QPushButton()
        if icon is not None:
            b.setIcon(self.style().standardIcon(icon))
        if text:
            b.setText(text)
        b.setFixedWidth(34)
        b.setFlat(True)
        b.setToolTip(tip)
        b.setProperty("gid", gid)
        if slot:
            b.clicked.connect(slot)
        return b

    @staticmethod
    def _centered(widget, stretch=False):
        """Centra el control dentro de los límites de su columna."""
        cell = QWidget()
        layout = QHBoxLayout(cell)
        layout.setContentsMargins(6, 0, 6, 0)
        layout.addWidget(widget, 1 if stretch else 0,
                         Qt.AlignVCenter if stretch else Qt.AlignCenter)
        return cell

    def _build_row(self, row, d):
        gid = d["gid"]
        name_item = QTableWidgetItem(d["name"])
        name_item.setData(Qt.UserRole, gid)
        self.setItem(row, COL_NAME, name_item)

        pb = QProgressBar(); pb.setRange(0, 100); pb.setTextVisible(True); pb.setFormat("%p%")
        pb.setAlignment(Qt.AlignCenter)
        self.setCellWidget(row, COL_PROGRESS, self._centered(pb, stretch=True))

        for col in (COL_SPEED, COL_UP, COL_STATE, COL_TYPE):
            self.setItem(row, col, QTableWidgetItem(""))

        btn_files = self._mk_btn(QStyle.SP_DirIcon, tip=t("tip.files_btn"),
                                 slot=self._on_files, gid=gid)
        self.setCellWidget(row, COL_FILES, self._centered(btn_files))

        w = QWidget(); h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0); h.setSpacing(2)
        btn_toggle = self._mk_btn(QStyle.SP_MediaPause, tip=t("tip.toggle"),
                                  slot=self._on_toggle, gid=gid)
        btn_toggle.setObjectName("toggle")
        h.addWidget(btn_toggle)
        btn_options = self._mk_btn(QStyle.SP_FileDialogDetailedView, tip=t("tip.options"),
                                   slot=self._on_options, gid=gid)
        btn_options.setObjectName("options")
        h.addWidget(btn_options)
        h.addWidget(self._mk_btn(text="⋮", tip=t("tip.more"),
                                 slot=self._on_menu_button, gid=gid))
        h.addWidget(self._mk_btn(QStyle.SP_DialogCloseButton, tip=t("tip.remove"),
                                 slot=self._on_remove, gid=gid))
        self.setCellWidget(row, COL_ACTIONS, w)
        self._apply_view_to_row(row)

    TYPE_KEYS = {
        "folder": "type.folder",
        "file": "type.file",
        "torrent1": "type.torrent1",
        "metadata": "type.metadata",
    }
    STATE_KEYS = {
        "active": "state.active",
        "waiting": "state.waiting",
        "paused": "state.paused",
    }

    def _update_row(self, row, d):
        sty = self.style()
        name_item = self.item(row, COL_NAME)
        name_item.setData(ROLE_INFO, d)
        name_item.setText(d["name"])
        icon = QStyle.SP_DirIcon if d["kind"] == "folder" else QStyle.SP_FileIcon
        name_item.setIcon(sty.standardIcon(icon))
        name_item.setToolTip(t("tip.row", gid=d["gid"], path=d["target_path"] or d["dir"]))

        cell = self.cellWidget(row, COL_PROGRESS)
        pb = cell.findChild(QProgressBar) if cell else None
        if pb:
            pb.setValue(int(d["progress"]))

        self.item(row, COL_SPEED).setText(fmt_speed(d["speed"]))
        self.item(row, COL_UP).setText(fmt_speed(d["upload"]))

        if "retry" in d:
            text = t("state.retrying", n=d["retry"][0], total=d["retry"][1])
        elif d["status"] == "stopped":
            text = t("state.error", code=d["errorCode"]) if d["errorCode"] != "0" \
                else t("state.complete")
        else:
            text = t(self.STATE_KEYS[d["status"]]) if d["status"] in self.STATE_KEYS else d["status"]
        self.item(row, COL_STATE).setText(text)
        self.item(row, COL_STATE).setToolTip(d["errorMessage"] if d["errorCode"] != "0" else "")

        if d["kind"] == "folder":
            type_text = t("type.folder_n", n=d["file_count"])
        else:
            type_text = t(self.TYPE_KEYS.get(d["kind"], "type.file"))
        self.item(row, COL_TYPE).setText(type_text)

        btn_files = self.cellWidget(row, COL_FILES)
        if btn_files:
            btn_files.setEnabled(d["is_torrent"] and d["file_count"] > 1)

        w = self.cellWidget(row, COL_ACTIONS)
        if w:
            failed = d["raw_status"] == "error"
            stopped = d["status"] == "stopped"
            running = d["status"] in ("active", "waiting")
            btn = w.findChild(QPushButton, "toggle")
            icon = QStyle.SP_BrowserReload if failed else \
                QStyle.SP_MediaPause if running else QStyle.SP_MediaPlay
            btn.setIcon(sty.standardIcon(icon))
            btn.setEnabled(not stopped or (failed and bool(d["uris"])))
            w.findChild(QPushButton, "options").setEnabled(not stopped)
