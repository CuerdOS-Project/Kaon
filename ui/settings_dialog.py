import shutil

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox,
    QLabel, QSpinBox, QTabWidget, QVBoxLayout, QWidget
)

from resources import i18n
from pluto.external import HELPERS, PARALLEL_CHOICES
from pluto.history import default_db_path
from pluto.retry import DEFAULT_TIMES, DEFAULT_WAIT
from resources.i18n import t

SPIN_WIDTH = 170


class _Note(QLabel):
    """Texto de ayuda que reserva el alto necesario para todas sus líneas."""

    def __init__(self, text):
        super().__init__(text)
        self.setWordWrap(True)
        self.setEnabled(False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setMinimumHeight(self.heightForWidth(self.width()))


def _form(widget):
    form = QFormLayout(widget)
    form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
    form.setFieldGrowthPolicy(QFormLayout.FieldsStayAtSizeHint)
    form.setHorizontalSpacing(12)
    form.setVerticalSpacing(8)
    return form


def _group(title):
    box = QGroupBox(title)
    return box, _form(box)


def _spin(low, high, value, suffix="", special=""):
    spin = QSpinBox()
    spin.setRange(low, high)
    spin.setSuffix(suffix)
    spin.setSpecialValueText(special)
    spin.setValue(int(value))
    spin.setMinimumWidth(SPIN_WIDTH)
    return spin


class PreferencesDialog(QDialog):
    """Preferencias en tres pestañas; se guardan al aceptar."""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle(t("prefs.title"))
        self.setMinimumWidth(580)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        tabs = QTabWidget()
        engine, retries, general = QWidget(), QWidget(), QWidget()
        tabs.addTab(engine, t("prefs.tab.engine"))
        tabs.addTab(retries, t("prefs.grp.retry"))
        tabs.addTab(general, t("prefs.tab.general"))
        root.addWidget(tabs)

        f_engine = _form(engine)
        self.helper_combo = QComboBox()
        for h in HELPERS:
            label = t("prefs.helper_aria2") if h == "aria2" else h
            missing = h != "aria2" and not shutil.which(h)
            self.helper_combo.addItem(f"{label} {t('prefs.not_installed')}" if missing else label, h)
            if missing:
                self.helper_combo.model().item(self.helper_combo.count() - 1).setEnabled(False)
        self._select(self.helper_combo, settings.value("helper", "aria2"))
        f_engine.addRow(t("prefs.helper"), self.helper_combo)
        f_engine.addRow(_Note(t("prefs.helper_note")))

        self.parallel_combo = QComboBox()
        self.parallel_combo.addItem(t("prefs.parallel_off"), 0)
        for n in PARALLEL_CHOICES:
            self.parallel_combo.addItem(f"x{n} (MAX)" if n == PARALLEL_CHOICES[-1] else f"x{n}", n)
        self._select(self.parallel_combo, int(settings.value("parallel", 0) or 0))
        f_engine.addRow(t("prefs.parallel"), self.parallel_combo)
        f_engine.addRow(_Note(t("prefs.parallel_note")))

        self.helper_timeout_spin = _spin(5, 180, settings.value("helper_timeout", 30), " s")
        f_engine.addRow(t("prefs.helper_timeout"), self.helper_timeout_spin)

        f_engine.addRow(_Note(t("prefs.helper_options_note")))
        self.helper_combo.currentIndexChanged.connect(self._update_helper_controls)
        self._update_helper_controls()

        f_retry = _form(retries)
        self.retry_times_spin = _spin(0, 20, settings.value("retry/times", DEFAULT_TIMES),
                                      special=t("prefs.retry_never"))
        f_retry.addRow(t("prefs.retry_times"), self.retry_times_spin)
        self.retry_wait_spin = _spin(1, 600, settings.value("retry/wait", DEFAULT_WAIT), " s")
        f_retry.addRow(t("prefs.retry_wait"), self.retry_wait_spin)
        self.helper_retries_spin = _spin(0, 10, settings.value("helper_retries", 3))
        f_retry.addRow(t("prefs.helper_retries"), self.helper_retries_spin)
        f_retry.addRow(_Note(t("prefs.retry_note")))

        pages = QVBoxLayout(general)
        # ---- pegar enlaces ----
        g_paste, f_paste = _group(t("prefs.grp.links"))
        self.paste_combo = QComboBox()
        self.paste_combo.addItem(t("prefs.paste_dialog"), "dialog")
        self.paste_combo.addItem(t("prefs.paste_last"), "last")
        self.paste_combo.addItem(t("prefs.paste_normal"), "normal")
        self._select(self.paste_combo, str(settings.value("paste/media_mode", "dialog")))
        f_paste.addRow(t("prefs.paste_media"), self.paste_combo)
        f_paste.addRow(_Note(t("prefs.paste_note")))
        pages.addWidget(g_paste)

        # ---- historial ----
        g_hist, f_hist = _group(t("prefs.grp.history"))
        self.history_check = QCheckBox(t("prefs.history_enabled"))
        self.history_check.setChecked(
            str(settings.value("history/enabled", True)).lower() not in ("false", "0"))
        f_hist.addRow(self.history_check)
        self.history_max = _spin(0, 1000000, settings.value("history/max", 0) or 0,
                                 special=t("prefs.history_unlimited"))
        self.history_max.setSingleStep(100)
        f_hist.addRow(t("prefs.history_max"), self.history_max)
        f_hist.addRow(_Note(t("prefs.history_note", path=default_db_path())))
        pages.addWidget(g_hist)

        # ---- idioma ----
        g_lang, f_lang = _group(t("prefs.grp.language"))
        self.lang_combo = QComboBox()
        f_lang.addRow(t("prefs.language"), self.lang_combo)

        f_lang.addRow(_Note(t("prefs.lang_note")))
        pages.addWidget(g_lang)
        pages.addStretch()
        self._refresh_languages(settings.value("language", i18n.AUTO))

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    @staticmethod
    def _select(combo, value):
        idx = combo.findData(value)
        combo.setCurrentIndex(max(idx, 0))

    def _update_helper_controls(self, *_):
        enabled = self.helper_combo.currentData() in ("wget", "curl")
        self.helper_timeout_spin.setEnabled(enabled)

    def _refresh_languages(self, select):
        self.lang_combo.clear()
        self.lang_combo.addItem(t("prefs.lang_auto"), i18n.AUTO)
        for code, (name, _path) in sorted(i18n.discover().items(), key=lambda kv: kv[1][0].lower()):
            self.lang_combo.addItem(f"{name} ({code})", code)
        self._select(self.lang_combo, select)

    def accept(self):
        s = self.settings
        s.setValue("helper", self.helper_combo.currentData())
        s.setValue("parallel", self.parallel_combo.currentData())
        s.setValue("helper_timeout", self.helper_timeout_spin.value())
        s.setValue("helper_retries", self.helper_retries_spin.value())
        s.setValue("retry/times", self.retry_times_spin.value())
        s.setValue("retry/wait", self.retry_wait_spin.value())
        s.setValue("language", self.lang_combo.currentData())
        s.setValue("paste/media_mode", self.paste_combo.currentData())
        s.setValue("history/enabled", self.history_check.isChecked())
        s.setValue("history/max", self.history_max.value())
        super().accept()
