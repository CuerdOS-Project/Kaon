import os

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QScrollArea,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QTabWidget,
    QVBoxLayout, QWidget
)
from PySide6.QtCore import QTimer, Qt

from pluto.media import (
    AUDIO_FORMATS, AUDIO_QUALITIES, BUILTIN_BROWSERS, CUSTOM_BROWSERS, DEFAULT_MEDIA,
    DERIVED_BROWSERS, LOSSY_AUDIO, NO_THUMBNAIL, VIDEO_CONTAINERS, VIDEO_HEIGHTS, find_ffmpeg,
    find_ytdlp, normalize_media
)
from resources.i18n import t
from ui.widgets import CollapsibleSection, CoverPreview

MODES = ("video", "audio")
DIALOG_WIDTH = 540
LIVE_DELAY_MS = 700


def _bool(v):
    return v is True or str(v).lower() == "true"


class MediaDownloadDialog(QDialog):
    """Diálogo compacto para descargar vídeo/audio con yt-dlp + ffmpeg."""

    @staticmethod
    def saved_media(settings, preset=None):
        saved = {k: settings.value(f"media/{k}", v) for k, v in DEFAULT_MEDIA.items()}
        for k in ("subs", "thumbnail", "thumb_square", "metadata", "playlist"):
            saved[k] = _bool(saved[k])
        saved.update(preset or {})
        mode = "audio" if saved["mode"] == "audio" else "video"
        for k in ("thumbnail", "metadata"):
            saved[k] = _bool(settings.value(f"media/{mode}_{k}", saved[k]))
        return normalize_media(saved)

    def __init__(self, parent, settings, default_dir, url="", extra=(), preset=None):
        super().__init__(parent)
        self.settings = settings
        self.extra_urls = list(extra)
        self.setWindowTitle(t("dlg.media.title"))
        self.setFixedWidth(DIALOG_WIDTH)
        self._mode_index = 0
        self._thumbs_before_crop = None
        saved = self.saved_media(settings, preset)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        self.content = QWidget()
        root = QVBoxLayout(self.content)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.content)
        outer.addWidget(self.scroll, 1)

        source = QGroupBox(t("media.section.source"))
        sf = QFormLayout(source)
        sf.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        sf.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        sf.setHorizontalSpacing(12)
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText(t("dlg.media.ph"))
        self.url_input.textChanged.connect(self._validate)
        paste = QPushButton(t("media.paste"))
        paste.setFixedWidth(74)
        paste.clicked.connect(self._paste)
        url_row = QHBoxLayout(); url_row.setSpacing(6); url_row.addWidget(self.url_input, 1); url_row.addWidget(paste)
        sf.addRow(t("media.url"), url_row)
        self.list_cb = QCheckBox(t("media.playlist")); self.list_cb.setChecked(saved["playlist"])
        sf.addRow("", self.list_cb)
        root.addWidget(source)
        if self.extra_urls:
            note = QLabel(t("media.extra_links", n=len(self.extra_urls)))
            note.setWordWrap(True); note.setToolTip("\n".join(self.extra_urls)); root.addWidget(note)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._video_tab(saved), t("media.tab.video"))
        self.tabs.addTab(self._audio_tab(saved), t("media.tab.audio"))
        self.tabs.addTab(self._live_tab(), t("media.tab.live"))
        self._mode_index = MODES.index(saved["mode"])
        self.tabs.setCurrentIndex(self._mode_index)
        self.tabs.currentChanged.connect(self._on_tab)
        root.addWidget(self.tabs)

        auth_section = CollapsibleSection(t("media.section.auth"), settings, "auth",
                                          bool(saved["cookies_browser"] or saved["cookies_file"]))
        auth = auth_section.body; af = QFormLayout(auth); af.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter); af.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow); af.setHorizontalSpacing(12); af.setVerticalSpacing(7)
        self.cookie_combo = QComboBox(); self.cookie_combo.addItem(t("media.cookies.none"), "")
        for b in BUILTIN_BROWSERS: self.cookie_combo.addItem(b.capitalize(), b)
        for b, (_engine, label, _c) in DERIVED_BROWSERS.items(): self.cookie_combo.addItem(label, b)
        self.cookie_combo.addItem(t("media.cookies.custom_chromium"), "custom-chromium"); self.cookie_combo.addItem(t("media.cookies.custom_firefox"), "custom-firefox"); self._set(self.cookie_combo, saved["cookies_browser"]); self.cookie_combo.setToolTip(t("media.cookies.note")); af.addRow(t("media.cookies"), self.cookie_combo)
        self.cprof_lbl = QLabel(t("media.cookies_profile")); self.cprof_edit = QLineEdit(saved["cookies_profile"]); self.cprof_edit.setPlaceholderText(t("media.cookies_profile.ph")); bp = QPushButton("…"); bp.setFixedWidth(34); bp.clicked.connect(self._choose_profile); ph = QHBoxLayout(); ph.addWidget(self.cprof_edit, 1); ph.addWidget(bp); af.addRow(self.cprof_lbl, ph)
        self.cfile_edit = QLineEdit(saved["cookies_file"]); self.cfile_edit.setPlaceholderText(t("media.cookies_file.ph")); bc = QPushButton("…"); bc.setFixedWidth(34); bc.clicked.connect(self._choose_cookies); ch = QHBoxLayout(); ch.addWidget(self.cfile_edit, 1); ch.addWidget(bc); af.addRow(t("media.cookies_file"), ch)
        self._cprof_widgets = (self.cprof_lbl, self.cprof_edit, bp); root.addWidget(auth_section)

        dest = QGroupBox(t("media.section.destination")); df = QFormLayout(dest); df.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter); df.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow); df.setHorizontalSpacing(12); df.setVerticalSpacing(7)
        self.dir_edit = QLineEdit(settings.value("media/dir", "") or default_dir); self.dir_edit.setPlaceholderText(t("media.destination.ph")); bd = QPushButton("…"); bd.setFixedWidth(34); bd.clicked.connect(self._choose_dir); dh = QHBoxLayout(); dh.addWidget(self.dir_edit, 1); dh.addWidget(bd); df.addRow(t("lbl.dest_dir"), dh)
        self.out_edit = QLineEdit(); self.out_edit.setPlaceholderText(t("ph.rename")); df.addRow(t("lbl.filename"), self.out_edit); root.addWidget(dest)

        advanced = CollapsibleSection(t("media.section.advanced"), settings, "advanced")
        adv = QFormLayout(advanced.body)
        self.rate_edit = QLineEdit()
        self.rate_edit.setPlaceholderText(t("ph.speed_limit_short"))
        adv.addRow(t("lbl.limit_down"), self.rate_edit)
        self.retry_spin = QSpinBox()
        self.retry_spin.setRange(-1, 20)
        self.retry_spin.setSpecialValueText(t("media.retry_default"))
        self.retry_spin.setValue(saved["auto_retry"])
        adv.addRow(t("prefs.retry_times"), self.retry_spin)
        root.addWidget(advanced)

        self.status_lbl = QLabel(); self.status_lbl.setWordWrap(True); self.status_lbl.setObjectName("mediaStatus"); outer.addWidget(self.status_lbl)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel); self.buttons.accepted.connect(self._accept); self.buttons.rejected.connect(self.reject); self.buttons.button(QDialogButtonBox.Ok).setToolTip(t("media.ok_tip")); outer.addWidget(self.buttons)

        for signal in (self.afmt_combo.currentIndexChanged, self.container_combo.currentIndexChanged,
                       self.subs_cb.toggled, self.audio_thumb_cb.toggled,
                       self.cookie_combo.currentIndexChanged):
            signal.connect(self._refresh)
        self.cprof_edit.textChanged.connect(self._validate)
        self.cfile_edit.textChanged.connect(self._validate)
        self.cookie_combo.currentIndexChanged.connect(self._validate)
        self._live_timer = QTimer(self)
        self._live_timer.setSingleShot(True)
        self._live_timer.timeout.connect(self._load_live)
        self.url_input.textChanged.connect(self._on_url)
        self.url_input.setText(url)
        self._on_tab(self._mode_index)
        self._refresh()
        self._validate()
        self.url_input.setFocus()

    def _tab(self):
        page = QWidget()
        form = QFormLayout(page)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(7)
        return page, form

    def adjustSize(self):
        """Ajusta el alto cuando Qt haya recalculado los layouts."""
        QTimer.singleShot(0, self, self._fit)

    def _fit(self):
        page = self.tabs.currentWidget()       # QTabWidget reserva el de la página más alta
        page.layout().activate()
        self.tabs.setFixedHeight(page.sizeHint().height() + self.tabs.tabBar().sizeHint().height() + 4)
        self.content.layout().activate()
        margins = self.layout().contentsMargins()
        footer = (self.status_lbl.sizeHint().height() + self.buttons.sizeHint().height()
                  + margins.top() + margins.bottom() + 2 * self.layout().spacing())
        limit = int(self.screen().availableGeometry().height() * 0.9)
        self.setFixedHeight(min(self.content.sizeHint().height() + footer, limit))

    def _extras(self, form, mode):
        section = CollapsibleSection(t("media.section.extras"), self.settings, f"extras_{mode}", True)
        form.addRow(section)
        extras = QFormLayout(section.body)
        extras.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        return extras

    def _live_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.cover = CoverPreview()
        self.cover.cropped.connect(self._on_crop)
        self.crop_note = QLabel()
        self.crop_note.setWordWrap(True)
        layout.addWidget(self.cover)
        layout.addWidget(self.crop_note)
        return page

    def _on_tab(self, index):
        if index < len(MODES):
            self._mode_index = index
        self._update_crop_note()
        self._load_live()
        self.adjustSize()

    def _on_url(self):
        self.cover.clear()
        self._live_timer.start(LIVE_DELAY_MS)

    def _load_live(self):
        url = self.get_url()
        if (self.tabs.currentIndex() == len(MODES) and url != self.cover.url
                and url.startswith(("http://", "https://"))):
            self.cover.load(url, self.get_media())

    def _on_crop(self):
        """Con recorte se incrusta la carátula; al quitarlo vuelven las casillas anteriores."""
        boxes = (self.video_thumb_cb, self.audio_thumb_cb)
        if self.cover.crop():
            if self._thumbs_before_crop is None:
                self._thumbs_before_crop = [b.isChecked() for b in boxes]
            for box in boxes:
                box.setChecked(True)
        elif self._thumbs_before_crop is not None:
            for box, checked in zip(boxes, self._thumbs_before_crop):
                box.setChecked(checked)
            self._thumbs_before_crop = None
        self._refresh()

    def _update_crop_note(self):
        audio = self._mode() == "audio"
        target = (self.afmt_combo if audio else self.container_combo).currentData()
        if not self.cover.crop():
            text = ""
        elif target in NO_THUMBNAIL:
            text = t("cover.unsupported", fmt=target.upper())
        else:
            text = t("cover.applies", mode=t("media.tab.audio" if audio else "media.tab.video"))
        self.crop_note.setText(text)
        self.crop_note.setVisible(bool(text))

    def done(self, result):
        self.cover.cancel()
        super().done(result)

    def _combo(self, items, value):
        combo = QComboBox()
        for data, label in items:
            combo.addItem(label, data)
        self._set(combo, value)
        return combo

    def _check(self, key, value):
        box = QCheckBox(t(key))
        box.setChecked(value)
        return box

    def _video_tab(self, saved):
        page, form = self._tab()
        video = saved if saved["mode"] == "video" else self.saved_media(self.settings, {"mode": "video"})
        self.height_combo = self._combo(
            [(h, t("media.quality.best") if h == 0 else label) for h, label in VIDEO_HEIGHTS], video["height"])
        form.addRow(t("media.quality"), self.height_combo)
        self.container_combo = self._combo([(c, c.upper()) for c in VIDEO_CONTAINERS], video["container"])
        self.container_combo.setToolTip(t("media.container.note"))
        form.addRow(t("media.container"), self.container_combo)
        form = self._extras(form, "video")
        self.subs_cb = self._check("media.subs", video["subs"])
        form.addRow("", self.subs_cb)
        self.langs_lbl = QLabel(t("media.sub_langs"))
        self.langs_edit = QLineEdit(video["sub_langs"])
        form.addRow(self.langs_lbl, self.langs_edit)
        self.video_thumb_cb = self._check("media.thumbnail", video["thumbnail"])
        form.addRow("", self.video_thumb_cb)
        self.video_meta_cb = self._check("media.metadata", video["metadata"])
        form.addRow("", self.video_meta_cb)
        return page

    def _audio_tab(self, saved):
        page, form = self._tab()
        audio = saved if saved["mode"] == "audio" else self.saved_media(self.settings, {"mode": "audio"})
        self.afmt_combo = self._combo(
            [(f, t("media.audio_format.best") if f == "best" else f.upper()) for f in AUDIO_FORMATS],
            audio["audio_format"])
        form.addRow(t("media.audio_format"), self.afmt_combo)
        self.aq_combo = self._combo(
            [(q, t("media.audio_quality.best") if q == "0" else f"{q} kbps") for q in AUDIO_QUALITIES],
            audio["audio_quality"])
        form.addRow(t("media.audio_quality"), self.aq_combo)
        form = self._extras(form, "audio")
        self.audio_thumb_cb = self._check("media.cover", audio["thumbnail"])
        form.addRow("", self.audio_thumb_cb)
        self.square_cb = self._check("media.thumb_square", audio["thumb_square"])
        self.square_cb.setToolTip(t("media.thumb_square.tip"))
        form.addRow("", self.square_cb)
        self.audio_meta_cb = self._check("media.audio_metadata", audio["metadata"])
        form.addRow("", self.audio_meta_cb)
        return page

    def _mode(self):
        return MODES[self._mode_index]

    def _paste(self):
        text = self.parent().clipboard_links()[0][0] if self.parent() and hasattr(self.parent(), "clipboard_links") and self.parent().clipboard_links()[0] else ""
        if text: self.url_input.setText(text)

    @staticmethod
    def _set(combo, value): combo.setCurrentIndex(max(combo.findData(value), 0))
    def _choose_dir(self):
        d = QFileDialog.getExistingDirectory(self, t("dlg.dest_dir"), self.dir_edit.text() or os.path.expanduser("~")); self.dir_edit.setText(d) if d else None
    def _choose_profile(self):
        d = QFileDialog.getExistingDirectory(self, t("media.cookies_profile"), self.cprof_edit.text() or os.path.expanduser("~")); self.cprof_edit.setText(d) if d else None
    def _choose_cookies(self):
        f, _ = QFileDialog.getOpenFileName(self, t("media.cookies_file"), self.cfile_edit.text() or os.path.expanduser("~"), "cookies.txt (*.txt);;*"); self.cfile_edit.setText(f) if f else None

    def _refresh(self, *_):
        for w in self._cprof_widgets:
            w.setVisible(bool(self.cookie_combo.currentData()))
        self.aq_combo.setEnabled(self.afmt_combo.currentData() in LOSSY_AUDIO)
        self.video_thumb_cb.setEnabled(self.container_combo.currentData() not in NO_THUMBNAIL)
        cover = self.afmt_combo.currentData() not in NO_THUMBNAIL
        self.audio_thumb_cb.setEnabled(cover)
        self.square_cb.setEnabled(cover and self.audio_thumb_cb.isChecked() and not self.cover.crop())
        self._update_crop_note()
        self.langs_edit.setVisible(self.subs_cb.isChecked())
        self.langs_lbl.setVisible(self.subs_cb.isChecked())
        self.adjustSize()
    def _validate(self, *_):
        missing = []
        if not find_ytdlp(): missing.append(t("media.missing_ytdlp"))
        if not find_ffmpeg(): missing.append(t("media.missing_ffmpeg"))
        if self.cookie_combo.currentData() in CUSTOM_BROWSERS and not self.cprof_edit.text().strip() and not self.cfile_edit.text().strip(): missing.append(t("media.cookies_profile_required"))
        self.status_lbl.setText("\n".join(missing) or t("media.ready")); self.status_lbl.setEnabled(not missing); self.buttons.button(QDialogButtonBox.Ok).setEnabled(not missing and bool(self.get_url()))
    def _accept(self):
        for k, v in self.get_media().items():
            if k == "crop":     # el recorte solo vale para este enlace
                continue
            self.settings.setValue(f"media/{k}", v)
        for mode, thumb, meta in (("video", self.video_thumb_cb, self.video_meta_cb),
                                  ("audio", self.audio_thumb_cb, self.audio_meta_cb)):
            checked = thumb.isChecked()
            if self._thumbs_before_crop is not None:
                checked = self._thumbs_before_crop[MODES.index(mode)]
            self.settings.setValue(f"media/{mode}_thumbnail", checked)
            self.settings.setValue(f"media/{mode}_metadata", meta.isChecked())
        self.settings.setValue("media/dir", self.dir_edit.text().strip())
        self.accept()

    def get_url(self): return self.url_input.text().strip()
    def get_urls(self): return ([self.get_url()] if self.get_url() else []) + self.extra_urls
    def get_media(self):
        audio = self._mode() == "audio"
        thumb = self.audio_thumb_cb if audio else self.video_thumb_cb
        meta = self.audio_meta_cb if audio else self.video_meta_cb
        return normalize_media({
            "mode": self._mode(),
            "height": self.height_combo.currentData(),
            "container": self.container_combo.currentData(),
            "audio_format": self.afmt_combo.currentData(),
            "audio_quality": self.aq_combo.currentData(),
            "subs": self.subs_cb.isChecked(),
            "sub_langs": self.langs_edit.text(),
            "thumbnail": thumb.isChecked(),
            "thumb_square": self.square_cb.isChecked(),
            "metadata": meta.isChecked(),
            "playlist": self.list_cb.isChecked(),
            "auto_retry": self.retry_spin.value(),
            "crop": self.cover.crop(),
            "cookies_browser": self.cookie_combo.currentData(),
            "cookies_profile": self.cprof_edit.text(),
            "cookies_file": self.cfile_edit.text(),
        })

    def get_options(self):
        opts = {}; directory = self.dir_edit.text().strip()
        if directory: opts["dir"] = directory
        if self.out_edit.text().strip() and not self.extra_urls: opts["out"] = self.out_edit.text().strip()
        if self.rate_edit.text().strip():
            opts["max-download-limit"] = self.rate_edit.text().strip()
        return opts
