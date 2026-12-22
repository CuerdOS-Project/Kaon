import os
import shutil
import signal
import subprocess
import sys
import time

from PySide6.QtCore import QProcess, QSettings, QSize, QTimer, Qt, Slot
from PySide6.QtGui import (
    QIcon,
    QAction, QActionGroup, QDragEnterEvent, QDropEvent, QKeySequence, QTextCursor
)
from PySide6.QtWidgets import (
    QComboBox, QSizePolicy,
    QApplication, QDialog, QFileDialog, QLabel, QMainWindow, QMenu, QMessageBox, QPushButton,
    QSplitter, QStatusBar, QStyle, QTabWidget, QToolBar, QToolBox, QToolButton, QVBoxLayout,
    QWidget
)

from resources import i18n
from pluto.aria2_client import Aria2Client
from resources.constants import APP_NAME, RPC_PORT
from ui.about_dialog import AboutDialog
from ui.media_dialog import MediaDownloadDialog
from ui.dialogs import InsertMagnetDialog, InsertUrlDialog, PerDownloadOptionsDialog
from ui.download_actions import DownloadActions
from ui.fileshare import INTERNAL_MIME
from ui.history_panel import HistoryPanel
from ui.launcher import LauncherMenu
from ui.downloads_table import DownloadsTable
from pluto.external import DownloadRouter
from resources.i18n import t
from resources.icons import icon
from resources.links import extract_links, is_media_url, is_music_url, is_playlist_url, prewarm, site_label
from ui.panels import build_advanced_panel, build_basic_panel
from pluto.history import HistoryDB, entry_from_info
from pluto.poller import RpcPoller
from pluto.retry import AutoRetry
from ui.settings_dialog import PreferencesDialog
from resources.utils import fmt_stats, open_path

ARIA2_POLL_MS = 25
SPEED_PRESETS = ("0", "256K", "512K", "1M", "2M", "5M", "10M")
ARIA2_POLL_TRIES = 400


class DownloadManager(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1100, 720)
        self.setAcceptDrops(True)

        self.settings = QSettings("Kaon", "DownloadManager")
        self.history = HistoryDB()
        self._first_seen, self._recorded = {}, set()
        self.client = DownloadRouter(Aria2Client())
        self.aria2_process = None
        self.actions = DownloadActions(self)
        self.auto_retry = AutoRetry(self.client, self.settings, self)
        self._loading = True
        self._closing = False

        self._build_ui()
        self._build_toolbar()
        self._build_menus()
        self._build_statusbar()
        self._load_settings()
        self._loading = False

        self.poller = RpcPoller(self.client)
        self.poller.updated.connect(self._on_poll)
        self.poller.global_stat.connect(self.update_global_stat)
        QTimer.singleShot(0, self.ensure_aria2_running)
        QTimer.singleShot(1500, prewarm)

    # ------------------------------------------------------------
    # UI
    # ------------------------------------------------------------
    @Slot(list)
    def _on_poll(self, downloads):
        self.auto_retry.process(downloads)
        self.table.update_downloads(downloads)
        self._record_history(downloads)

    def _history_enabled(self):
        return str(self.settings.value("history/enabled", True)).lower() not in ("false", "0")

    def _record_history(self, downloads):
        """Guarda en la base de datos cada descarga que termina (una sola vez por gid)."""
        now, added = int(time.time()), False
        enabled = self._history_enabled()
        for d in downloads:
            gid = d["gid"]
            self._first_seen.setdefault(gid, now)
            if d["status"] != "stopped" or gid in self._recorded or "retry" in d:
                continue
            self._recorded.add(gid)
            if not enabled:
                continue
            entry = entry_from_info(d, self._first_seen[gid], now, self.client.media_info(gid))
            if entry and self.history.record(entry):
                added = True
        if added:
            try:
                self.history.prune(int(self.settings.value("history/max", 0) or 0))
            except (TypeError, ValueError):
                pass
            self._on_view_changed(self.views.currentIndex())

    # ------------------------------------------------------------
    # Pegar enlaces (Ctrl+V y menú del espacio libre)
    # ------------------------------------------------------------
    def clipboard_links(self):
        """(enlaces, archivos locales) que hay en el portapapeles."""
        md = QApplication.clipboard().mimeData()
        links, files = [], []
        if md is None:
            return links, files
        if md.hasUrls():
            for u in md.urls():
                if u.isLocalFile():
                    files.append(u.toLocalFile())
                elif u.toString() not in links:
                    links.append(u.toString())
        for l in extract_links(md.text() if md.hasText() else ""):
            if l not in links:
                links.append(l)
        if not files and md.hasText():        # rutas pegadas como texto (un .torrent, por ejemplo)
            files = [l.strip() for l in md.text().splitlines()
                     if l.strip().startswith("/") and os.path.isfile(l.strip())]
        return links, files

    def paste_link(self, force=None):
        """force: None (detectar), 'normal' (archivo), 'media' (vídeo con yt-dlp) o 'audio'."""
        links, files = self.clipboard_links()
        if not links and not files:
            self.set_status(t("paste.none"))
            return
        for f in files:
            self._handle_local_file(f)
        self._handle_links(links, force)

    def _handle_links(self, links, force=None):
        """Punto único de entrada de enlaces (pegar, arrastrar, diálogo URL): los de vídeo/audio
        compatibles con yt-dlp abren las opciones de descarga; el resto va como archivo normal."""
        if not links:
            return
        if force == "normal":
            normal, media = links, []
        elif force in ("media", "audio"):
            normal, media = [], links
        else:
            media = [l for l in links if is_media_url(l)]
            normal = [l for l in links if l not in media]
        if normal:
            opts = self._maybe_ask_options()
            if opts is not None:
                for url in normal:
                    self.add_url(url, opts)
        if media:
            self._paste_media(media, force)

    def _paste_media(self, urls, force=None):
        """Enlaces de vídeo/audio: según Preferencias se pregunta, se usan las últimas opciones o
        se descargan como archivo normal. Con una orden explícita (menú) siempre se pregunta."""
        mode = str(self.settings.value("paste/media_mode", "dialog"))
        audio = force == "audio" or (force is None and all(is_music_url(u) for u in urls))
        if force is None and mode == "normal":
            opts = self._maybe_ask_options()
            if opts is not None:
                for url in urls:
                    self.add_url(url, opts)
            return
        preset = {"mode": "audio"} if audio else ({"mode": "video"} if force == "media" else {})
        if len(urls) == 1 and is_playlist_url(urls[0]):
            preset["playlist"] = True
        default_dir = self.default_options()["dir"]
        if force is None and mode == "last":
            media = MediaDownloadDialog.saved_media(self.settings, preset)
            opts = {"dir": self.settings.value("media/dir", "") or default_dir}
            for url in urls:
                self.add_media(url, media, opts)
            self.set_status(t("paste.added_media", n=len(urls), site=site_label(urls[0])))
            return
        dlg = MediaDownloadDialog(self, self.settings, default_dir, urls[0], urls[1:], preset)
        if dlg.exec() == QDialog.Accepted:
            for url in dlg.get_urls():
                self.add_media(url, dlg.get_media(), dlg.get_options())

    def show_empty_menu(self, global_pos):
        """Menú del espacio libre de la lista: pegar enlaces y accesos rápidos."""
        sty = self.style()
        menu = QMenu(self)
        links, files = self.clipboard_links()
        media = [l for l in links if is_media_url(l)]
        has = bool(links or files)

        if media and len(media) == len(links):
            label = t("menu.paste_media", site=site_label(media[0]))
        elif links:
            label = t("menu.paste_n", n=len(links)) if len(links) > 1 else t("menu.paste")
        else:
            label = t("menu.paste")
        a = menu.addAction(sty.standardIcon(QStyle.SP_DialogApplyButton), label)
        a.setShortcut(QKeySequence.Paste)
        a.setEnabled(has)
        a.triggered.connect(lambda: self.paste_link())

        sub = menu.addMenu(sty.standardIcon(QStyle.SP_FileLinkIcon), t("menu.paste_as"))
        sub.setEnabled(bool(links))
        for text, force, std_icon in ((t("paste.as_normal"), "normal", QStyle.SP_FileIcon),
                                  (t("paste.as_media"), "media", QStyle.SP_MediaPlay),
                                  (t("paste.as_audio"), "audio", QStyle.SP_MediaVolume)):
            act = sub.addAction(sty.standardIcon(std_icon), text)
            act.triggered.connect(lambda checked=False, f=force: self.paste_link(f))
        menu.addSeparator()

        for text, name, fn in ((t("push.url"), "url", self.popup_insert_url),
                               (t("push.media"), "media", self.popup_insert_media),
                               (t("push.magnet"), "magnet", self.popup_insert_magnet),
                               (t("push.torrent"), "torrent", self.pick_torrent_file)):
            menu.addAction(icon(name), text).triggered.connect(lambda checked=False, f=fn: f())
        menu.addSeparator()
        self._fill_control_menu(menu.addMenu(sty.standardIcon(QStyle.SP_MediaPause), t("action.control")))
        menu.addAction(sty.standardIcon(QStyle.SP_TrashIcon), t("menu.downloads.clear")).triggered.connect(self.clear_stopped)
        menu.addSeparator()
        menu.addAction(sty.standardIcon(QStyle.SP_FileDialogDetailedView), t("menu.downloads.history")) \
            .triggered.connect(self.show_history)
        menu.exec(global_pos)

    def show_history(self):
        self.views.setCurrentWidget(self.history_panel)

    def _sync_toolbar(self):
        """En Historial, el buscador y el filtro ocupan el sitio del limitador de velocidad."""
        in_history = self.views.currentWidget() is self.history_panel
        self.act_search.setVisible(in_history)
        self._search_action.setVisible(in_history and self.act_search.isChecked())
        self._filter_action.setVisible(in_history)
        self._limit_action.setVisible(not in_history)

    def _toggle_search(self, checked):
        self.settings.setValue("history/search_visible", "true" if checked else "false")
        self._sync_toolbar()
        if checked:
            self.history_panel.search.setFocus()
        else:
            self.history_panel.search.clear()      # sin buscador no debe quedar un filtro oculto

    def _on_view_changed(self, _index):
        self._sync_toolbar()
        if self.views.currentWidget() is self.history_panel:
            self.history_panel.reload()

    def set_status(self, text):
        self.status_label.setText(text)

    def _build_ui(self):
        self.views = QTabWidget(); self.views.setDocumentMode(True)
        self.setCentralWidget(self.views)
        downloads = QWidget()
        root = QVBoxLayout(downloads)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        self.main_splitter = QSplitter(Qt.Horizontal)
        self.main_splitter.setChildrenCollapsible(False)
        root.addWidget(self.main_splitter, 1)

        self.toolbox = QToolBox()
        self.toolbox.setMinimumWidth(260)
        self.toolbox.addItem(build_basic_panel(self), t("panel.basic"))
        self.toolbox.addItem(build_advanced_panel(self), t("panel.advanced"))
        self.main_splitter.addWidget(self.toolbox)

        self.table = DownloadsTable(self.actions)
        self.main_splitter.addWidget(self.table)
        self.main_splitter.setStretchFactor(0, 0)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setSizes([320, 800])

        self.history_panel = HistoryPanel(self.history, self)
        self.views.addTab(downloads, t("view.downloads"))
        self.views.addTab(self.history_panel, t("view.history"))
        self.views.currentChanged.connect(self._on_view_changed)

    def _build_toolbar(self):
        tb = QToolBar(f"{APP_NAME} Toolbar")
        tb.setObjectName("MainToolBar")
        tb.setMovable(False)
        tb.setIconSize(QSize(24, 24))
        tb.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.addToolBar(tb)
        style = self.style()

        btn_push = QToolButton()
        btn_push.setText("PUSH!!!!!")
        btn_push.setIcon(style.standardIcon(QStyle.SP_ArrowUp))
        btn_push.setPopupMode(QToolButton.InstantPopup)
        btn_push.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        btn_push.setStyleSheet(
            "QToolButton {"
            "  background-color: #4a6b2c; color: white; font-weight: bold;"
            "  border: 1px solid #7ea44a; border-radius: 4px; padding: 4px 10px;"
            "}"
            "QToolButton:hover { background-color: #567a34; }"
            "QToolButton:pressed { background-color: #3a5222; }"
        )
        push_menu = LauncherMenu((
            ("url", t("tile.url"), t("push.url"), self.popup_insert_url),
            ("media", t("tile.media"), t("push.media"), self.popup_insert_media),
            ("magnet", t("tile.magnet"), t("push.magnet"), self.popup_insert_magnet),
            ("torrent", t("tile.torrent"), t("push.torrent"), self.pick_torrent_file),
        ), self)
        btn_push.setMenu(push_menu)
        tb.addWidget(btn_push)
        tb.addSeparator()

        btn_control = QToolButton()
        btn_control.setText(t("action.control"))
        btn_control.setToolTip(t("tip.control"))
        btn_control.setIcon(style.standardIcon(QStyle.SP_MediaPause))
        btn_control.setPopupMode(QToolButton.InstantPopup)
        btn_control.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        control_menu = QMenu(btn_control)
        control_menu.aboutToShow.connect(lambda m=control_menu: self._fill_control_menu(m))
        btn_control.setMenu(control_menu)
        tb.addWidget(btn_control)

        act = QAction(style.standardIcon(QStyle.SP_TrashIcon), t("action.clear"), self)
        act.setToolTip(t("tip.clear"))
        act.triggered.connect(self.clear_stopped); tb.addAction(act)
        tb.addSeparator()

        self.act_options = QAction(style.standardIcon(QStyle.SP_FileDialogDetailedView),
                                   t("action.options_panel"), self)
        self.act_options.setToolTip(t("tip.options_panel"))
        self.act_options.setCheckable(True)
        self.act_options.setChecked(True)
        self.act_options.toggled.connect(self.toggle_options_panel)
        tb.addAction(self.act_options)
        tb.addSeparator()

        for theme, fallback, tip, slot in (
                ("edit-paste", QStyle.SP_DialogApplyButton, "menu.paste", lambda: self.paste_link()),
                ("folder-download", QStyle.SP_DirOpenIcon, "tip.open_downloads", self.open_downloads_dir),
                ("document-open-recent", QStyle.SP_FileDialogContentsView, "hist.title", self.show_history),
                ("preferences-system", QStyle.SP_ComputerIcon, "action.preferences", self.show_preferences)):
            act = QAction(QIcon.fromTheme(theme, style.standardIcon(fallback)), t(tip), self)
            act.triggered.connect(lambda _checked=False, f=slot: f())
            tb.addAction(act)

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        history = self.history_panel        # buscador y filtro: solo en la pestaña Historial
        history.search.setFixedWidth(220)
        self.act_search = QAction(icon("search"), t("hist.search_toggle"), self)
        self.act_search.setShortcut(QKeySequence.Find)
        self.act_search.setCheckable(True)
        self.act_search.setChecked(
            str(self.settings.value("history/search_visible", "true")).lower() == "true")
        self.act_search.toggled.connect(self._toggle_search)
        tb.addAction(self.act_search)
        self._search_action = tb.addWidget(history.search)
        self._filter_action = tb.addWidget(history.filter)
        self.limit_combo = QComboBox()
        self.limit_combo.setToolTip(t("tip.speed_limit_bar"))
        for value in SPEED_PRESETS:
            self.limit_combo.addItem(self._limit_label(value), value)
        self.limit_combo.activated.connect(self._pick_limit)
        self._limit_action = tb.addWidget(self.limit_combo)
        self._sync_toolbar()


    def _build_menus(self):
        menubar = self.menuBar()
        style = self.style()

        m_file = menubar.addMenu(t("menu.file"))
        a = QAction(icon("url"), t("menu.file.url"), self)
        a.setShortcut("Ctrl+N"); a.triggered.connect(self.popup_insert_url); m_file.addAction(a)
        a = QAction(style.standardIcon(QStyle.SP_DialogApplyButton), t("menu.paste"), self)
        a.setShortcut(QKeySequence.Paste); a.triggered.connect(lambda: self.paste_link()); m_file.addAction(a)
        a = QAction(icon("media"), t("push.media"), self)
        a.setShortcut("Ctrl+Shift+N"); a.triggered.connect(self.popup_insert_media); m_file.addAction(a)
        a = QAction(icon("magnet"), t("menu.file.magnet"), self)
        a.triggered.connect(self.popup_insert_magnet); m_file.addAction(a)
        a = QAction(icon("torrent"), t("menu.file.torrent"), self)
        a.triggered.connect(self.pick_torrent_file); m_file.addAction(a)
        a = QAction(style.standardIcon(QStyle.SP_FileIcon), t("menu.file.metalink"), self)
        a.triggered.connect(self.pick_metalink_file); m_file.addAction(a)
        a = QAction(style.standardIcon(QStyle.SP_FileDialogListView),
                    t("menu.file.kaon"), self)
        a.triggered.connect(self.pick_kaon_file); m_file.addAction(a)
        m_file.addSeparator()
        a = QAction(style.standardIcon(QStyle.SP_FileDialogContentsView), t("action.preferences"), self)
        a.setShortcut("Ctrl+,"); a.triggered.connect(self.show_preferences); m_file.addAction(a)
        m_file.addSeparator()
        a = QAction(style.standardIcon(QStyle.SP_DialogCloseButton), t("menu.file.quit"), self)
        a.setShortcut("Ctrl+Q"); a.triggered.connect(self.close); m_file.addAction(a)

        m_dl = menubar.addMenu(t("menu.downloads"))
        control = m_dl.addMenu(style.standardIcon(QStyle.SP_MediaPause), t("action.control"))
        control.aboutToShow.connect(lambda m=control: self._fill_control_menu(m))
        m_dl.addSeparator()
        a = QAction(style.standardIcon(QStyle.SP_TrashIcon), t("menu.downloads.clear"), self)
        a.triggered.connect(self.clear_stopped); m_dl.addAction(a)
        a = QAction(style.standardIcon(QStyle.SP_FileDialogDetailedView), t("menu.downloads.history"), self)
        a.setShortcut("Ctrl+H"); a.triggered.connect(self.show_history); m_dl.addAction(a)

        m_view = menubar.addMenu(t("menu.view"))
        a_opts = QAction(style.standardIcon(QStyle.SP_FileDialogDetailedView),
                         t("menu.view.options_panel"), self)
        a_opts.setCheckable(True)
        a_opts.setChecked(self.act_options.isChecked())
        a_opts.triggered.connect(self.act_options.setChecked)
        self.act_options.toggled.connect(a_opts.setChecked)
        m_view.addAction(a_opts)

        layout_menu = m_view.addMenu(t("menu.view.layout"))
        view_group = QActionGroup(self)
        view_group.setExclusive(True)
        self.view_mode_actions = {}
        for mode, label_key in (("compact", "menu.view.compact"),
                                ("medium", "menu.view.medium"),
                                ("large", "menu.view.large")):
            action = QAction(t(label_key), self)
            action.setCheckable(True)
            view_group.addAction(action)
            layout_menu.addAction(action)
            action.triggered.connect(
                lambda checked, selected=mode: checked and self.set_view_mode(selected))
            self.view_mode_actions[mode] = action
        self.view_mode_actions["medium"].setChecked(True)

        m_help = menubar.addMenu(t("menu.help"))
        a = QAction(t("menu.help.about", app=APP_NAME), self)
        a.triggered.connect(self.show_about); m_help.addAction(a)

    def _build_statusbar(self):
        self.setStatusBar(QStatusBar(self))
        self.status_label = QLabel(t("status.ready"))
        self.statusBar().addWidget(self.status_label, 1)
        self.global_label = QLabel(t("status.global_idle"))
        self.statusBar().addPermanentWidget(self.global_label)


    # ------------------------------------------------------------
    # Vistas
    # ------------------------------------------------------------
    def set_view_mode(self, mode):
        if mode not in self.view_mode_actions:
            mode = "medium"
        self.table.set_view_mode(mode)
        self.view_mode_actions[mode].setChecked(True)
        self.settings.setValue("view_mode", mode)

    def open_downloads_dir(self):
        path = self.default_options()["dir"]
        if os.path.isdir(path):
            open_path(path)
        else:
            self.set_status(t("status.no_dir", path=path))

    @staticmethod
    def _limit_label(value):
        return t("bar.no_limit") if value == "0" else f"{value}B/s"

    def _pick_limit(self, index):
        self.speed_global.setText(self.limit_combo.itemData(index))
        self.apply_global_options()

    def _sync_limit(self):
        """Refleja en la barra el límite global escrito en el panel."""
        value = self.speed_global.text().strip().upper() or "0"
        index = self.limit_combo.findData(value)
        if index < 0:
            self.limit_combo.addItem(self._limit_label(value), value)
            index = self.limit_combo.count() - 1
        self.limit_combo.setCurrentIndex(index)

    def toggle_options_panel(self, checked):
        self.toolbox.setVisible(checked)
        self.main_splitter.setSizes([320, 800] if checked else [0, 1100])

    def popup_insert_url(self):
        dlg = InsertUrlDialog(self)
        if dlg.exec() == QDialog.Accepted and dlg.get_url():
            self._handle_links([dlg.get_url()])

    def popup_insert_media(self):
        dlg = MediaDownloadDialog(self, self.settings, self.default_options()["dir"])
        if dlg.exec() == QDialog.Accepted and dlg.get_url():
            self.add_media(dlg.get_url(), dlg.get_media(), dlg.get_options())

    def popup_insert_magnet(self):
        dlg = InsertMagnetDialog(self)
        if dlg.exec() == QDialog.Accepted and dlg.get_magnet():
            self.add_url(dlg.get_magnet())

    @Slot()
    def show_about(self):
        AboutDialog(self).exec()

    # ------------------------------------------------------------
    # Preferencias
    # ------------------------------------------------------------
    def _connection_opts(self):
        n = self.client.parallel
        if n:
            return {"split": str(n), "max-connection-per-server": str(min(n, 16)),
                    "min-split-size": "1M"}
        return {"split": str(self.split_spin.value()),
                "max-connection-per-server": str(self.conn_spin.value())}

    def _sync_parallel_ui(self):
        for spin in (self.split_spin, self.conn_spin):
            spin.setEnabled(not self.client.parallel)

    @Slot()
    def show_preferences(self):
        old_language = self.settings.value("language", i18n.AUTO)
        dlg = PreferencesDialog(self.settings, self)
        if dlg.exec() != QDialog.Accepted:
            return
        self.client.configure(
            self.settings.value("helper", "aria2"),
            int(self.settings.value("parallel", 0) or 0),
            int(self.settings.value("helper_timeout", 30)),
            int(self.settings.value("helper_retries", 3)),
        )
        self._sync_parallel_ui()
        self.apply_global_options()
        if self.settings.value("language", i18n.AUTO) != old_language:
            self._offer_restart()

    def _offer_restart(self):
        r = QMessageBox.question(self, t("prefs.restart_title"),
                                 t("prefs.restart_msg", app=APP_NAME))
        if r == QMessageBox.Yes:
            self.close()
            QProcess.startDetached(sys.executable, sys.argv)

    # ------------------------------------------------------------
    # Persistencia
    # ------------------------------------------------------------
    def _load_settings(self):
        s = self.settings
        self.client.configure(
            s.value("helper", "aria2"),
            int(s.value("parallel", 0) or 0),
            int(s.value("helper_timeout", 30)),
            int(s.value("helper_retries", 3)),
        )
        self._sync_parallel_ui()
        self.dir_edit.setText(s.value("dir", os.path.expanduser("~/Descargas")))
        self.speed_global.setText(s.value("speed", "0"))
        self.speed_up_global.setText(s.value("speed_up", "0"))
        self.concurrent_spin.setValue(int(s.value("concurrent", 5)))
        self.split_spin.setValue(int(s.value("split", 5)))
        self.conn_spin.setValue(int(s.value("conn", 5)))
        self.ua_global.setText(s.value("ua", ""))
        self.ref_global.setText(s.value("ref", ""))
        self.ask_options_cb.setChecked(s.value("ask_options", "false") == "true")

        opts_visible = s.value("options_panel_visible", "false") == "true"
        self.act_options.setChecked(opts_visible)
        self.toggle_options_panel(opts_visible)

        sizes = s.value("main_split", [])
        if sizes and len(sizes) == 2 and opts_visible:
            self.main_splitter.setSizes([int(x) for x in sizes])
        self.toolbox.setCurrentIndex(int(s.value("toolbox_idx", 0)))
        self.table.restore_layout(s.value("table_layout"))
        mode = s.value("view_mode", "medium")
        mode = {"original": "medium", "detailed": "large"}.get(mode, mode)
        if mode not in self.view_mode_actions:
            mode = "medium"
        self.table.set_view_mode(mode)
        self.view_mode_actions[mode].setChecked(True)

    def _save_settings(self):
        s = self.settings
        s.setValue("dir", self.dir_edit.text())
        s.setValue("speed", self.speed_global.text())
        s.setValue("speed_up", self.speed_up_global.text())
        s.setValue("concurrent", self.concurrent_spin.value())
        s.setValue("split", self.split_spin.value())
        s.setValue("conn", self.conn_spin.value())
        s.setValue("ua", self.ua_global.text())
        s.setValue("ref", self.ref_global.text())
        s.setValue("ask_options", "true" if self.ask_options_cb.isChecked() else "false")
        s.setValue("options_panel_visible", "true" if self.act_options.isChecked() else "false")
        if self.act_options.isChecked():
            s.setValue("main_split", self.main_splitter.sizes())
        s.setValue("toolbox_idx", self.toolbox.currentIndex())
        s.setValue("table_layout", self.table.save_layout())
        s.setValue("view_mode", self.table.view_mode)

    # ------------------------------------------------------------
    # aria2c
    # ------------------------------------------------------------
    def ensure_aria2_running(self):
        if self._closing:
            return
        try:
            self.client.aria2.get_global_stat()
        except Exception:
            self._start_aria2()
        else:
            self._aria2_ready("status.aria2_existing")

    def _start_aria2(self):
        aria2 = shutil.which("aria2c")
        if not aria2:
            QMessageBox.critical(
                self, t("err.aria2_missing_title"), t("err.aria2_missing"))
            QApplication.exit(1)
            return
        try:
            self.aria2_process = subprocess.Popen(
                [aria2, "--enable-rpc", f"--rpc-listen-port={RPC_PORT}",
                 "--rpc-listen-all=false", "--continue=true",
                 "--max-concurrent-downloads=5", "--seed-time=0",
                 "--bt-remove-unselected-file=true",
                 f"--stop-with-process={os.getpid()}"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            QMessageBox.critical(self, t("err.title"), t("err.aria2_start", error=e))
            return
        self._wait_aria2(ARIA2_POLL_TRIES)

    def _wait_aria2(self, tries):
        if self._closing:
            return
        try:
            self.client.aria2.get_global_stat()
        except Exception:
            if tries:
                QTimer.singleShot(ARIA2_POLL_MS, lambda: self._wait_aria2(tries - 1))
            else:
                QMessageBox.warning(self, t("warn.title"), t("warn.aria2_timeout"))
        else:
            self._aria2_ready("status.aria2_started")

    def _aria2_ready(self, status_key):
        self.apply_global_options()
        self.set_status(t(status_key))
        self.poller.start()

    def _stop_aria2(self):
        """aria2c atiende las señales en ciclos de ~1 s; la segunda evita que espere a los trackers."""
        proc = self.aria2_process
        if not proc:
            return
        proc.send_signal(signal.SIGINT)
        time.sleep(0.05)
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            proc.kill()

    # ------------------------------------------------------------
    # Opciones
    # ------------------------------------------------------------
    def apply_global_options(self, *_):
        self._sync_limit()
        if self._loading:
            return
        try:
            opts = {
                "dir": self.dir_edit.text().strip() or os.path.expanduser("~"),
                "max-concurrent-downloads": str(self.concurrent_spin.value()),
                "max-tries": str(int(self.settings.value("helper_retries", 3)) + 1),
                **self._connection_opts(),
            }
            for key, w in (("max-overall-download-limit", self.speed_global),
                           ("max-overall-upload-limit", self.speed_up_global),
                           ("user-agent", self.ua_global),
                           ("referer", self.ref_global)):
                if w.text().strip():
                    opts[key] = w.text().strip()
            self.client.change_global_option(opts)
            self.set_status(t("status.opts_applied"))
            self._save_settings()
        except Exception as e:
            self.set_status(t("status.opts_error", error=e))

    def choose_global_dir(self):
        d = QFileDialog.getExistingDirectory(
            self, t("dlg.dest_dir"), self.dir_edit.text() or os.path.expanduser("~"))
        if d:
            self.dir_edit.setText(d)
            self.apply_global_options()

    def default_options(self):
        return {
            "dir": self.dir_edit.text().strip() or os.path.expanduser("~"),
            **self._connection_opts(),
            "continue": "true",
            "user-agent": self.ua_global.text().strip() or "Mozilla/5.0",
            "referer": self.ref_global.text().strip() or "",
            "bt-remove-unselected-file": "true",
        }

    def _maybe_ask_options(self):
        if self.ask_options_cb.isChecked():
            dlg = PerDownloadOptionsDialog(self, defaults=self.default_options())
            if dlg.exec() != QDialog.Accepted:
                return None
            opts = dlg.get_options()
            if self.client.parallel:
                opts["min-split-size"] = "1M"
            return opts
        return self.default_options()

    # ------------------------------------------------------------
    # Drag & drop
    # ------------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasFormat(INTERNAL_MIME):    # arrastre que sale de la propia tabla
            event.ignore()
            return
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):
        md = event.mimeData()
        links, files = [], []
        if md.hasUrls():
            for u in md.urls():
                if u.isLocalFile():
                    files.append(u.toLocalFile())
                elif u.toString() not in links:
                    links.append(u.toString())
        if md.hasText():
            for l in extract_links(md.text()):
                if l not in links:
                    links.append(l)
            if not files and not links:
                files = [l.strip() for l in md.text().splitlines() if os.path.isfile(l.strip())]
        event.acceptProposedAction()
        # los diálogos se abren fuera del evento para no bloquear a la aplicación de origen del arrastre
        QTimer.singleShot(0, lambda: self._process_drop(links, files))

    def _process_drop(self, links, files):
        for f in files:
            self._handle_local_file(f)
        self._handle_links(links)

    def _handle_local_file(self, path):
        ext = os.path.splitext(path)[1].lower()
        if ext == ".torrent":
            self.add_torrent(path)
        elif ext in (".metalink", ".meta4"):
            self.add_metalink(path)
        elif ext in (".kaon", ".txt"):
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    self._handle_text(f.read())
            except Exception as e:
                self.set_status(t("status.read_failed", path=path, error=e))
        else:
            self.set_status(t("status.unsupported", path=path))

    def _handle_text(self, text):
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        self._handle_links([l for l in lines if l.startswith(("magnet:", "http://", "https://", "ftp://", "sftp://"))])
        for line in lines:
            if os.path.isfile(line):
                self._handle_local_file(line)

    # ------------------------------------------------------------
    # Agregar
    # ------------------------------------------------------------
    def add_url(self, url, opts=None):
        if opts is None:
            opts = self._maybe_ask_options()
            if opts is None:
                return
        try:
            self.set_status(t("status.added", gid=self.client.add_uri([url], opts)))
        except Exception as e:
            self.set_status(t("status.add_error", error=e))

    def add_media(self, url, media, opts):
        try:
            self.set_status(t("status.added", gid=self.client.add_media(url, media, opts)))
        except Exception as e:
            self.set_status(t("status.add_error", error=e))

    def add_torrent(self, path, opts=None):
        if opts is None:
            opts = self._maybe_ask_options()
            if opts is None:
                return
        try:
            gid = self.client.add_torrent(path, opts)
            self.set_status(t("status.torrent_added", gid=gid))
            QTimer.singleShot(1000, lambda: self.actions.select_files(gid))
        except Exception as e:
            self.set_status(t("status.torrent_error", error=e))

    def add_metalink(self, path, opts=None):
        if opts is None:
            opts = self._maybe_ask_options()
            if opts is None:
                return
        try:
            self.set_status(t("status.metalink_added", gid=self.client.add_metalink(path, opts)))
        except Exception as e:
            self.set_status(t("status.metalink_error", error=e))

    @Slot()
    def pick_torrent_file(self):
        path, _ = QFileDialog.getOpenFileName(self, t("pick.torrent_title"), "", "Torrent (*.torrent)")
        if path:
            self.add_torrent(path)

    @Slot()
    def pick_metalink_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, t("pick.metalink_title"), "", "Metalink (*.metalink *.meta4 *.xml)")
        if path:
            self.add_metalink(path)

    @Slot()
    def pick_kaon_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, t("pick.kaon_title"), "", t("pick.kaon_filter"))
        if path:
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    self._handle_text(f.read())
                self.set_status(t("status.list_done", path=path))
            except Exception as e:
                self.set_status(t("status.list_error", path=path, error=e))

    # ------------------------------------------------------------
    # Acciones globales
    # ------------------------------------------------------------
    def _fill_control_menu(self, menu):
        """Solo lo que se puede hacer ahora; los grupos aparecen si conviven los dos."""
        menu.clear()
        sty = self.style()
        for action, states, icon_id, fn in (
                ("pause", ("active", "waiting"), QStyle.SP_MediaPause, self.pause_all),
                ("resume", ("paused",), QStyle.SP_MediaPlay, self.unpause_all)):
            try:
                found = self.client.groups_in(states)
            except Exception as e:
                self.set_status(t("status.error", error=e))
                return
            if not found:
                continue
            if not menu.isEmpty():
                menu.addSeparator()
            for group in ("all", "general", "media") if len(found) > 1 else ("all",):
                a = menu.addAction(sty.standardIcon(icon_id), t(f"action.{action}_{group}"))
                a.triggered.connect(lambda _checked=False, f=fn, g=group: f(g))
        if menu.isEmpty():
            menu.addAction(t("action.control_empty")).setEnabled(False)

    def pause_all(self, group="all"):
        try:
            self.client.pause_all(group)
            self.set_status(t(f"status.paused_{group}"))
        except Exception as e:
            self.set_status(t("status.error", error=e))

    def unpause_all(self, group="all"):
        try:
            self.client.unpause_all(group)
            self.set_status(t(f"status.resumed_{group}"))
        except Exception as e:
            self.set_status(t("status.error", error=e))

    @Slot()
    def clear_stopped(self):
        try:
            self.client.purge_download_result()
            self.set_status(t("status.cleared"))
        except Exception as e:
            self.set_status(t("status.clear_error", error=e))

    @Slot(dict)
    def update_global_stat(self, gs):
        self.global_label.setText(fmt_stats(gs))

    # ------------------------------------------------------------
    def closeEvent(self, event):
        if self._closing:
            event.accept(); return
        self._closing = True
        self.hide()
        QApplication.processEvents()
        self._save_settings()
        self.poller.stop()
        try:
            self.client.shutdown()
        except Exception:
            pass
        try:
            self.history.close()
        except Exception:
            pass
        self._stop_aria2()
        self.poller.wait(1200)
        self.settings.sync()
        event.accept()
