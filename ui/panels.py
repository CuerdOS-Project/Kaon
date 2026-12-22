"""Constructores de paneles laterales y consola. Asignan widgets al `win`."""
import os

from PySide6.QtWidgets import (
    QCheckBox, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget
)
from PySide6.QtCore import Qt

from resources.i18n import t


def _scroll_page():
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    w = QWidget()
    layout = QVBoxLayout(w)
    layout.setContentsMargins(4, 8, 4, 8)
    layout.setSpacing(10)
    return scroll, w, layout


def _form(group):
    f = QFormLayout(group)
    f.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
    f.setHorizontalSpacing(10)
    f.setVerticalSpacing(8)
    return f


def build_basic_panel(win):
    scroll, w, layout = _scroll_page()

    g_dir = QGroupBox(t("grp.dir"))
    f_dir = _form(g_dir)
    win.dir_edit = QLineEdit(os.path.expanduser("~/Descargas"))
    btn_dir = QPushButton("...")
    btn_dir.setFixedWidth(34)
    btn_dir.clicked.connect(win.choose_global_dir)
    dh = QHBoxLayout(); dh.setSpacing(6); dh.addWidget(win.dir_edit); dh.addWidget(btn_dir)
    f_dir.addRow(t("lbl.dest"), dh)
    layout.addWidget(g_dir)

    g_limits = QGroupBox(t("grp.limits"))
    f_lim = _form(g_limits)
    win.speed_global = QLineEdit("0")
    win.speed_global.setPlaceholderText(t("ph.speed_limit"))
    win.speed_global.editingFinished.connect(win.apply_global_options)
    f_lim.addRow(t("lbl.download"), win.speed_global)

    win.speed_up_global = QLineEdit("0")
    win.speed_up_global.setPlaceholderText(t("ph.no_limit"))
    win.speed_up_global.editingFinished.connect(win.apply_global_options)
    f_lim.addRow(t("lbl.upload"), win.speed_up_global)

    win.concurrent_spin = QSpinBox(); win.concurrent_spin.setRange(1, 20)
    win.concurrent_spin.setValue(5)
    win.concurrent_spin.valueChanged.connect(win.apply_global_options)
    f_lim.addRow(t("lbl.concurrent"), win.concurrent_spin)
    layout.addWidget(g_limits)

    g_opts = QGroupBox(t("grp.on_add"))
    v = QVBoxLayout(g_opts); v.setContentsMargins(8, 12, 8, 8)
    win.ask_options_cb = QCheckBox(t("cb.ask_options"))
    v.addWidget(win.ask_options_cb)
    layout.addWidget(g_opts)

    layout.addStretch()
    scroll.setWidget(w)
    return scroll


def build_advanced_panel(win):
    scroll, w, layout = _scroll_page()

    g_conn = QGroupBox(t("grp.connections"))
    f = _form(g_conn)
    win.split_spin = QSpinBox(); win.split_spin.setRange(1, 16); win.split_spin.setValue(5)
    win.split_spin.valueChanged.connect(win.apply_global_options)
    f.addRow(t("lbl.per_file"), win.split_spin)

    win.conn_spin = QSpinBox(); win.conn_spin.setRange(1, 16); win.conn_spin.setValue(5)
    win.conn_spin.valueChanged.connect(win.apply_global_options)
    f.addRow(t("lbl.per_server"), win.conn_spin)
    layout.addWidget(g_conn)

    g_http = QGroupBox(t("grp.http"))
    f2 = _form(g_http)
    win.ua_global = QLineEdit()
    win.ua_global.setPlaceholderText(t("ph.ua"))
    win.ua_global.editingFinished.connect(win.apply_global_options)
    f2.addRow("User-Agent:", win.ua_global)

    win.ref_global = QLineEdit()
    win.ref_global.setPlaceholderText(t("ph.optional"))
    win.ref_global.editingFinished.connect(win.apply_global_options)
    f2.addRow("Referer:", win.ref_global)
    layout.addWidget(g_http)

    win.btn_apply_global = QPushButton(t("btn.apply_global"))
    win.btn_apply_global.clicked.connect(win.apply_global_options)
    layout.addWidget(win.btn_apply_global)

    layout.addStretch()
    scroll.setWidget(w)
    return scroll
