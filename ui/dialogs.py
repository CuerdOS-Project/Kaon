import os
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
    QLineEdit, QPushButton, QSpinBox, QCheckBox, QFileDialog, QListWidget,
    QListWidgetItem, QAbstractItemView, QTextBrowser, QTabWidget, QWidget,
    QScrollArea, QStyle, QPlainTextEdit, QFrame
)

from resources.i18n import t
from resources.constants import (
    APP_NAME, APP_SUBTITLE, APP_VERSION, APP_AUTHOR, APP_LICENSE, APP_URL
)
from resources.utils import fmt_size, fmt_speed, fmt_eta, open_path


# ------------------------------------------------------------
class InsertUrlDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("dlg.url.title"))
        self.resize(500, 140)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.addWidget(QLabel(t("dlg.url.prompt")))
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText(t("dlg.url.ph"))
        self.url_input.returnPressed.connect(self.accept)
        layout.addWidget(self.url_input)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)
        self.url_input.setFocus()

    def get_url(self):
        return self.url_input.text().strip()


class InsertMagnetDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("dlg.magnet.title"))
        self.resize(500, 160)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.addWidget(QLabel(t("dlg.magnet.prompt")))
        self.magnet_input = QLineEdit()
        self.magnet_input.setPlaceholderText("magnet:?xt=urn:btih:...")
        self.magnet_input.returnPressed.connect(self.accept)
        layout.addWidget(self.magnet_input)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)
        self.magnet_input.setFocus()

    def get_magnet(self):
        return self.magnet_input.text().strip()


# ------------------------------------------------------------
class PerDownloadOptionsDialog(QDialog):
    def __init__(self, parent=None, defaults=None):
        super().__init__(parent)
        self.setWindowTitle(t("dlg.perdl.title"))
        self.resize(480, 400)
        defaults = defaults or {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)

        self.dir_edit = QLineEdit(defaults.get("dir", ""))
        btn_dir = QPushButton("...")
        btn_dir.setFixedWidth(34)
        btn_dir.clicked.connect(self._choose_dir)
        h = QHBoxLayout(); h.setSpacing(6); h.addWidget(self.dir_edit); h.addWidget(btn_dir)
        form.addRow(t("lbl.dest_dir"), h)

        self.out_edit = QLineEdit()
        self.out_edit.setPlaceholderText(t("ph.rename"))
        form.addRow(t("lbl.filename"), self.out_edit)

        self.split_spin = QSpinBox(); self.split_spin.setRange(1, 16)
        self.split_spin.setValue(int(defaults.get("split", 5)))
        form.addRow(t("lbl.conn_file"), self.split_spin)

        self.conn_spin = QSpinBox(); self.conn_spin.setRange(1, 16)
        self.conn_spin.setValue(int(defaults.get("max-connection-per-server", 5)))
        form.addRow(t("lbl.conn_server"), self.conn_spin)

        self.speed_edit = QLineEdit(defaults.get("max-download-limit", "0"))
        self.speed_edit.setPlaceholderText(t("ph.speed_limit_short"))
        form.addRow(t("lbl.limit_down"), self.speed_edit)

        self.ua_edit = QLineEdit(defaults.get("user-agent", ""))
        self.ua_edit.setPlaceholderText(t("ph.ua_opt"))
        form.addRow("User-Agent:", self.ua_edit)

        self.ref_edit = QLineEdit(defaults.get("referer", ""))
        self.ref_edit.setPlaceholderText(t("ph.ref_opt"))
        form.addRow("Referer:", self.ref_edit)

        self.continue_cb = QCheckBox(t("cb.continue"))
        self.continue_cb.setChecked(defaults.get("continue", "true") == "true")
        form.addRow("", self.continue_cb)

        self.seed_cb = QCheckBox(t("cb.seeding"))
        self.seed_cb.setChecked(defaults.get("seed-time", "0") != "0")
        form.addRow("", self.seed_cb)

        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _choose_dir(self):
        d = QFileDialog.getExistingDirectory(
            self, t("dlg.dest_dir"), self.dir_edit.text() or os.path.expanduser("~"))
        if d:
            self.dir_edit.setText(d)

    def get_options(self):
        opts = {
            "split": str(self.split_spin.value()),
            "max-connection-per-server": str(self.conn_spin.value()),
            "continue": "true" if self.continue_cb.isChecked() else "false",
            "seed-time": "60" if self.seed_cb.isChecked() else "0",
        }
        for key, widget in (("dir", self.dir_edit), ("out", self.out_edit),
                            ("max-download-limit", self.speed_edit),
                            ("user-agent", self.ua_edit), ("referer", self.ref_edit)):
            if widget.text().strip():
                opts[key] = widget.text().strip()
        return opts


# ------------------------------------------------------------
class TorrentFileSelectorDialog(QDialog):
    def __init__(self, files, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("dlg.files.title"))
        self.resize(620, 460)
        self.files = files

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)
        layout.addWidget(QLabel(t("dlg.files.prompt", n=len(files))))

        self.list_widget = QListWidget()
        self.list_widget.setSelectionMode(QAbstractItemView.NoSelection)
        for f in files:
            idx = int(f.get("index", 0))
            path = f.get("path", "")
            length = int(f.get("length", 0))
            display_path = path if len(path) < 80 else "..." + path[-77:]
            item = QListWidgetItem(f"[{idx}]  {display_path}  ({fmt_size(length)})")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if f.get("selected", "true") == "true" else Qt.Unchecked)
            item.setData(Qt.UserRole, idx)
            self.list_widget.addItem(item)
        layout.addWidget(self.list_widget)

        btn_layout = QHBoxLayout()
        btn_all = QPushButton(t("btn.select_all"))
        btn_all.clicked.connect(lambda: self._set_all(True))
        btn_none = QPushButton(t("btn.select_none"))
        btn_none.clicked.connect(lambda: self._set_all(False))
        btn_layout.addWidget(btn_all); btn_layout.addWidget(btn_none); btn_layout.addStretch()
        layout.addLayout(btn_layout)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _set_all(self, checked):
        for i in range(self.list_widget.count()):
            self.list_widget.item(i).setCheckState(Qt.Checked if checked else Qt.Unchecked)

    def get_selected_indices(self):
        return [self.list_widget.item(i).data(Qt.UserRole)
                for i in range(self.list_widget.count())
                if self.list_widget.item(i).checkState() == Qt.Checked]


# ------------------------------------------------------------
class ActiveDownloadOptionsDialog(QDialog):
    def __init__(self, gid, current, is_torrent=False, parent=None, external=False):
        super().__init__(parent)
        self.gid = gid
        self.is_torrent = is_torrent
        self.setWindowTitle(t("dlg.active.title", gid=gid[:12]))
        self.resize(460, 360)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)

        self.speed_edit = QLineEdit(current.get("max-download-limit", "0"))
        self.speed_edit.setPlaceholderText(t("ph.speed_limit_short"))
        form.addRow(t("lbl.limit_down"), self.speed_edit)

        self.up_edit = QLineEdit(current.get("max-upload-limit", "0"))
        self.up_edit.setPlaceholderText(t("ph.no_limit"))
        form.addRow(t("lbl.limit_up"), self.up_edit)

        dir_edit = QLineEdit(current.get("dir", ""))
        dir_edit.setReadOnly(True)
        form.addRow(t("lbl.current_dir"), dir_edit)

        self.split_spin = QSpinBox(); self.split_spin.setRange(1, 16)
        self.split_spin.setValue(int(current.get("split", 5)))
        form.addRow(t("lbl.conn_file"), self.split_spin)

        self.peers_spin = QSpinBox(); self.peers_spin.setRange(1, 500)
        self.peers_spin.setValue(int(current.get("bt-max-peers", 55) or 55))
        self.peers_spin.setEnabled(is_torrent)
        form.addRow(t("lbl.max_peers"), self.peers_spin)

        self.seed_edit = QLineEdit(current.get("seed-time", "0"))
        self.seed_edit.setPlaceholderText(t("ph.no_seed"))
        self.seed_edit.setEnabled(is_torrent)
        form.addRow(t("lbl.seed_min"), self.seed_edit)

        self.ratio_edit = QLineEdit(current.get("seed-ratio", "1.0"))
        self.ratio_edit.setPlaceholderText(t("ph.no_ratio"))
        self.ratio_edit.setEnabled(is_torrent)
        form.addRow(t("lbl.seed_ratio"), self.ratio_edit)

        if external:
            for widget in (self.up_edit, self.split_spin):
                widget.setEnabled(False)
        layout.addLayout(form)
        note = QLabel(t("dlg.active.note_external" if external else "dlg.active.note"))
        note.setWordWrap(True)
        layout.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def get_options(self):
        opts = {"split": str(self.split_spin.value())}
        if self.speed_edit.text().strip():
            opts["max-download-limit"] = self.speed_edit.text().strip()
        if self.up_edit.text().strip():
            opts["max-upload-limit"] = self.up_edit.text().strip()
        if self.is_torrent:
            opts["bt-max-peers"] = str(self.peers_spin.value())
            if self.seed_edit.text().strip():
                opts["seed-time"] = self.seed_edit.text().strip()
            if self.ratio_edit.text().strip():
                opts["seed-ratio"] = self.ratio_edit.text().strip()
        return opts


# ------------------------------------------------------------
class DownloadDetailsDialog(QDialog):
    KIND_KEYS = {
        "folder": "kind.folder",
        "file": "kind.file",
        "torrent1": "kind.torrent1",
        "metadata": "kind.metadata",
    }

    def __init__(self, status_data, info, parent=None):
        super().__init__(parent)
        self.info = info
        self.setWindowTitle(t("dlg.details.title", name=info["name"][:40]))
        self.resize(680, 560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        tabs = QTabWidget()

        # --- General ---
        info_widget = QWidget()
        form = QFormLayout(info_widget)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)

        def row(label, value):
            text = str(value)
            if len(text) > 45:
                # QLabel con ajuste de línea dentro de un QScrollArea calcula mal su altura y
                # oculta las líneas siguientes; un cuadro de texto de solo lectura no.
                box = QPlainTextEdit(text)
                box.setReadOnly(True)
                box.setFrameShape(QFrame.NoFrame)
                box.setLineWrapMode(QPlainTextEdit.WidgetWidth)
                box.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                box.viewport().setAutoFillBackground(False)
                lines = min(10, text.count("\n") + len(text) // 48 + 1)
                box.setFixedHeight(box.fontMetrics().lineSpacing() * lines + 10)
                form.addRow(label, box)
                return
            lbl = QLabel(text)
            lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            form.addRow(label, lbl)

        total = int(status_data.get("totalLength", 0))
        comp = int(status_data.get("completedLength", 0))
        speed = int(status_data.get("downloadSpeed", 0))
        up = int(status_data.get("uploadLength", 0))
        eta = (total - comp) / speed if speed > 0 and total > comp else None
        pct = (comp / total * 100) if total else 0

        row(t("detail.name"), info["name"])
        row(t("detail.type"), t(self.KIND_KEYS.get(info["kind"], "kind.file")))
        row(t("detail.files"), info["file_count"])
        row("GID:", info["gid"])
        row(t("detail.state"), status_data.get("status", ""))
        row(t("detail.dir"), info["dir"])
        row(t("detail.path"), info["target_path"] or "—")
        row(t("detail.progress"), f"{pct:.1f}%")
        row(t("detail.total"), fmt_size(total))
        row(t("detail.downloaded"), fmt_size(comp))
        row(t("detail.uploaded"), fmt_size(up))
        if comp:
            row(t("detail.ratio"), f"{up / comp:.2f}")
        row(t("detail.down_speed"), fmt_speed(speed))
        row(t("detail.up_speed"), fmt_speed(int(status_data.get("uploadSpeed", 0))))
        row(t("detail.eta"), fmt_eta(eta))
        row(t("detail.connections"), status_data.get("connections", "0"))
        if info["is_torrent"]:
            row(t("detail.seeders"), status_data.get("numSeeders", "N/A"))
            row("Info hash:", info["info_hash"] or "—")
        if info["uris"]:
            row("URL:", info["uris"][0])
        if info["errorCode"] not in ("0", "", None):
            row(t("detail.error"), f"{info['errorCode']} — {info['errorMessage']}")

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(info_widget)
        tabs.addTab(scroll, t("tab.general"))

        # --- Archivos ---
        files_widget = QWidget()
        fl = QVBoxLayout(files_widget)
        fl.setContentsMargins(6, 6, 6, 6)
        self.files_list = QListWidget()
        sty = self.style()
        files = status_data.get("files", [])
        for f in files:
            path = f.get("path", "")
            length = int(f.get("length", 0))
            fcomp = int(f.get("completedLength", 0))
            fpct = (fcomp / length * 100) if length else 0
            shown = os.path.relpath(path, info["dir"]) if info["dir"] and path.startswith(info["dir"]) else path
            item = QListWidgetItem(sty.standardIcon(QStyle.SP_FileIcon),
                                   f"{shown}   ({fmt_size(length)} · {fpct:.1f}%)")
            item.setToolTip(t("tip.path", path=path))
            item.setData(Qt.UserRole, path)
            if f.get("selected", "true") == "false":
                item.setForeground(Qt.gray)
            self.files_list.addItem(item)
        self.files_list.itemDoubleClicked.connect(
            lambda it: open_path(it.data(Qt.UserRole)))
        fl.addWidget(QLabel(t("detail.files_hint")))
        fl.addWidget(self.files_list)
        tabs.addTab(files_widget, t("tab.files", n=len(files)))

        layout.addWidget(tabs)

        h = QHBoxLayout()
        btn_dir = QPushButton(t("menu.open_download_dir"))
        btn_dir.clicked.connect(lambda: open_path(info["dir"]))
        h.addWidget(btn_dir)
        if info["is_folder"]:
            btn_folder = QPushButton(t("menu.open_torrent_folder"))
            btn_folder.clicked.connect(lambda: open_path(info["target_path"]))
            h.addWidget(btn_folder)
        h.addStretch()
        layout.addLayout(h)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
