import json
import os
import time
from urllib.parse import urlsplit

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QHeaderView, QLabel,
    QLineEdit, QMenu, QMessageBox, QStyle, QTableWidget, QTableWidgetItem, QTabWidget,
    QVBoxLayout, QWidget
)

from resources.fileops import download_paths
from resources.i18n import t
from resources.utils import delete_download_files, fmt_size, open_path
from ui.fileshare import add_copy_actions, start_file_drag

ROLE_ENTRY = Qt.UserRole + 1
SOURCE_KEYS = {"aria2": "hist.src.aria2", "helper": "hist.src.helper", "media": "hist.src.media"}
FILE_HEADERS = ("hist.col.name", "hist.col.exists", "hist.col.source", "hist.col.size", "hist.col.date")
SOURCE_HEADERS = ("hist.col.source", "hist.col.url", "hist.col.name", "hist.col.state", "hist.col.engine")


def source_name(url):
    """De dónde viene la descarga: magnet o el dominio del enlace."""
    if url.startswith("magnet:"):
        return "Magnet"
    return (urlsplit(url).hostname or "—").removeprefix("www.")


class _HistoryTable(QTableWidget):
    """Permite arrastrar los archivos del historial a otros programas."""

    def __init__(self, headers, stretch, paths_for_selection, parent=None):
        super().__init__(0, len(headers), parent)
        self._paths_for_selection = paths_for_selection
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)
        self.setHorizontalHeaderLabels([t(k) for k in headers])
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.verticalHeader().setVisible(False)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        hh = self.horizontalHeader()
        for column in range(len(headers)):
            hh.setSectionResizeMode(
                column, QHeaderView.Stretch if column == stretch else QHeaderView.ResizeToContents)

    def startDrag(self, supported_actions):
        start_file_drag(self, self._paths_for_selection())


class HistoryPanel(QWidget):
    def __init__(self, db, window):
        super().__init__(window)
        self.db, self.win = db, window

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # la ventana principal coloca estos dos en la barra superior, solo en esta pestaña
        self.search = QLineEdit()
        self.search.setPlaceholderText(t("hist.search"))
        self.search.setClearButtonEnabled(True)
        self.filter = QComboBox()
        self.filter.addItem(t("hist.filter.all"), "")
        self.filter.addItem(t("hist.filter.complete"), "complete")
        self.filter.addItem(t("hist.filter.error"), "error")

        self.files = _HistoryTable(FILE_HEADERS, 0, self._selected_paths)
        self.sources = _HistoryTable(SOURCE_HEADERS, 1, self._selected_paths)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.files, t("hist.tab.files"))
        self.tabs.addTab(self.sources, t("hist.tab.sources"))
        for table in (self.files, self.sources):
            table.customContextMenuRequested.connect(self._context_menu)
            table.cellDoubleClicked.connect(lambda *_: self.open_file())
        root.addWidget(self.tabs, 1)
        QShortcut(QKeySequence.Delete, self, self.delete_selected,
                  context=Qt.WidgetWithChildrenShortcut)

        self.info = QLabel()
        self.info.setEnabled(False)
        self.info.setWordWrap(True)
        root.addWidget(self.info)

        self._timer = QTimer(self)             # búsqueda con pequeño retardo al escribir
        self._timer.setSingleShot(True)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self.reload)
        self.search.textChanged.connect(lambda *_: self._timer.start())
        self.filter.currentIndexChanged.connect(self.reload)

    # ---------- datos ----------
    def reload(self):
        rows = self.db.query(self.search.text(), self.filter.currentData() or "")
        for table in (self.files, self.sources):
            table.setRowCount(len(rows))
        for r, e in enumerate(rows):
            exists = e["status"] == "complete" and bool(e["path"]) and os.path.exists(e["path"])
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(e["finished_at"]))
            state = t("hist.status.complete" if e["status"] == "complete" else "hist.status.error")
            source = source_name(e["url"])
            self._fill(self.files, r, e, e["path"] or t("hist.missing"), (
                e["name"], t("hist.yes" if exists else "hist.no"), source,
                fmt_size(e["size"]) if e["size"] else "—", when))
            self._fill(self.sources, r, e, e["error"] or e["url"], (
                source, e["url"], e["name"], state,
                t(SOURCE_KEYS.get(e["source"], "hist.src.aria2"))))
        text = t("hist.count", shown=len(rows), total=self.db.count()) + "   " \
            + t("hist.db_path", path=self.db.path)
        self.info.setText(text if self.db.ok else t("hist.db_error"))

    @staticmethod
    def _fill(table, row, entry, tip, cells):
        for column, text in enumerate(cells):
            item = QTableWidgetItem(text)
            item.setToolTip(tip)
            if column == 0:
                item.setData(ROLE_ENTRY, entry)
            table.setItem(row, column, item)

    def _entries(self):
        table = self.tabs.currentWidget()
        rows = sorted({i.row() for i in table.selectedIndexes()})
        return [table.item(row, 0).data(ROLE_ENTRY) for row in rows]

    def _entry_paths(self, e):
        if e["status"] != "complete":
            return []
        info = {"target_path": e["path"], "file_paths": [e["path"]] if e["path"] else [],
                "is_folder": bool(e["path"]) and os.path.isdir(e["path"])}
        return download_paths(info)

    def _selected_paths(self):
        paths = []
        for e in self._entries():
            paths += [p for p in self._entry_paths(e) if p not in paths]
        return paths

    # ---------- acciones ----------
    def open_file(self):
        paths = self._selected_paths()
        if paths:
            open_path(paths[0])

    def open_folder(self):
        for e in self._entries():
            target = e["path"] if e["path"] and os.path.exists(e["path"]) else e["dir"]
            folder = target if os.path.isdir(target) else os.path.dirname(target)
            if folder and os.path.isdir(folder):
                open_path(folder)
                return

    def redownload(self):
        n = 0
        for e in self._entries():
            if not e["url"]:
                continue
            opts = {"dir": e["dir"]} if e["dir"] and os.path.isdir(e["dir"]) else {}
            try:
                media = json.loads(e["media"]) if e["media"] else None
            except ValueError:
                media = None
            if media:
                self.win.add_media(e["url"], media, opts)
            else:
                self.win.add_url(e["url"], opts)
            n += 1
        if n:
            self.win.set_status(t("hist.redownload", n=n))

    def delete_selected(self):
        sel = self._entries()
        if sel:
            self.db.delete([e["id"] for e in sel])
            self.reload()

    def _shown_entries(self):
        table = self.tabs.currentWidget()
        return [table.item(row, 0).data(ROLE_ENTRY) for row in range(table.rowCount())]

    @staticmethod
    def _disk_targets(e):
        """(carpeta, archivos) que esta entrada tiene todavía en disco."""
        path = e["path"]
        if e["status"] != "complete":
            # con fallo solo se borra un parcial reconocible de aria2
            return None, [path] if path and os.path.isfile(path + ".aria2") else []
        if e["kind"] == "folder":
            return (path, []) if path and os.path.isdir(path) else (None, [])
        try:
            files = json.loads(e.get("files") or "[]")
        except ValueError:
            files = []
        return None, [p for p in files or [path] if p and os.path.isfile(p)]

    def delete_files(self, entries):
        """Borra del disco lo descargado y quita las entradas del historial."""
        if not entries:
            return
        targets = [(e, *self._disk_targets(e)) for e in entries]
        paths = [p for _e, folder, files in targets for p in ([folder] if folder else files)]
        shown = "\n".join(paths[:8]) + ("\n…" if len(paths) > 8 else "")
        key = "hist.delete_files_msg" if paths else "hist.delete_nofiles_msg"
        r = QMessageBox.warning(
            self, t("hist.title"), t(key, n=len(entries), files=len(paths), list=shown),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if r != QMessageBox.Yes:
            return
        done, failed = [], []
        for e, folder, files in targets:
            try:
                delete_download_files(files, e["dir"], folder=folder)
                left = [p for p in ([folder] if folder else files) if os.path.exists(p)]
            except OSError as error:
                left = [str(error)]
            if left:        # la entrada se conserva para poder reintentarlo
                failed += left
                continue
            done.append(e["id"])
            self._forget_download(e["gid"])
        self.db.delete(done)
        self.reload()
        if failed:
            self.win.set_status(t("status.delete_error", error="; ".join(failed)))
        else:
            self.win.set_status(t("status.deleted", n=len(done)))

    def _forget_download(self, gid):
        """Quita también de la lista la descarga ya terminada."""
        try:
            if self.win.client.tell_status(gid).get("status") in ("complete", "error"):
                self.win.client.remove_result(gid)
        except Exception:
            pass        # ya no estaba en la lista

    def _add_delete_actions(self, menu, selected):
        """Opciones de borrado a la vista: cada una aparece solo si tiene sobre qué actuar."""
        sty = self.style()
        shown = self._shown_entries()

        def has_files(entries):
            return any(folder or files for folder, files in map(self._disk_targets, entries))

        options = []        # (texto, icono, función)
        if selected:
            if has_files(selected):
                options.append((t("hist.btn.delete_files", n=len(selected)), QStyle.SP_TrashIcon,
                                lambda: self.delete_files(selected)))
            options.append((t("hist.btn.delete"), QStyle.SP_DialogCloseButton, self.delete_selected))
        if len(shown) > len(selected) and has_files(shown):
            options.append((t("hist.btn.delete_files_shown", n=len(shown)), QStyle.SP_TrashIcon,
                            lambda: self.delete_files(shown)))
        if self.db.count() > 0:
            options.append((t("hist.btn.clear"), QStyle.SP_DialogResetButton, self.clear_all))
        if options and not menu.isEmpty():
            menu.addSeparator()
        for text, icon, slot in options:
            menu.addAction(sty.standardIcon(icon), text).triggered.connect(
                lambda _checked=False, f=slot: f())

    def clear_all(self):
        if QMessageBox.question(self, t("hist.title"), t("hist.clear_confirm"),
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self.db.clear()
            self.reload()

    def _context_menu(self, pos):
        table = self.sender()
        row = table.rowAt(pos.y())
        if row >= 0 and not table.item(row, 0).isSelected():
            table.selectRow(row)
        entries = self._entries() if row >= 0 else []
        urls = [e["url"] for e in entries if e["url"]]
        sty = self.style()
        menu = QMenu(self)

        def add(key, icon, slot, enabled):
            action = menu.addAction(sty.standardIcon(icon), t(key))
            action.setEnabled(enabled)
            action.triggered.connect(lambda _checked=False: slot())

        if not entries:
            table.clearSelection()
            self._add_delete_actions(menu, entries)
            if not menu.isEmpty():
                menu.exec(table.viewport().mapToGlobal(pos))
            return

        add("hist.btn.open", QStyle.SP_FileIcon, self.open_file, bool(entries and self._selected_paths()))
        add("hist.btn.folder", QStyle.SP_DirOpenIcon, self.open_folder,
            any(e["dir"] and os.path.isdir(e["dir"]) for e in entries))
        add("hist.btn.redownload", QStyle.SP_BrowserReload, self.redownload, bool(urls))
        menu.addSeparator()
        add_copy_actions(menu, self._selected_paths(), self.win, self.win.set_status,
                         self.win.settings)
        add("menu.copy_link", QStyle.SP_FileLinkIcon,
            lambda: QApplication.clipboard().setText("\n".join(urls)), bool(urls))
        self._add_delete_actions(menu, entries)
        menu.exec(table.viewport().mapToGlobal(pos))
