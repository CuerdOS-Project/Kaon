import time

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (
    QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QStyle, QVBoxLayout
)

from resources.constants import (
    APP_AUTHOR, APP_COPYRIGHT_HOLDER, APP_GLOBE_PATH, APP_ICON_PATH, APP_LICENSE, APP_NAME,
    APP_URL, APP_VERSION
)
from resources.i18n import t

STYLE = """
QDialog { background-color: #1d1e1d; }
QLabel { color: #d8dbc6; background: transparent; }
QLabel#title { font-size: 22px; font-weight: bold; color: #e6e8d6; }
QLabel#copyright { color: #b9bca8; font-size: 12px; }
QLabel#rowkey { font-weight: bold; color: #c9ccb8; }
QLabel#rowval { color: #d8dbc6; }
QLabel#desc { font-style: italic; color: #c3c6b2; }
QFrame#sep { background-color: #4a4b48; max-height: 1px; min-height: 1px; border: none; }
QPushButton {
    background-color: #3f6b2f; color: #e6e8d6; border: 1px solid #5c8a44;
    border-radius: 4px; padding: 7px 16px; font-size: 13px;
}
QPushButton:hover { background-color: #4a7a38; }
QPushButton:pressed { background-color: #34591f; }
"""


def _sep():
    f = QFrame()
    f.setObjectName("sep")
    f.setFrameShape(QFrame.HLine)
    return f


class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("about.title"))
        self.setWindowIcon(QIcon(APP_ICON_PATH))
        self.setStyleSheet(STYLE)
        self.setFixedWidth(480)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(0)

        # --- Logo ---
        logo = QSvgWidget(APP_ICON_PATH)
        logo.setFixedSize(96, 96)
        root.addWidget(logo, 0, Qt.AlignHCenter)
        root.addSpacing(14)

        # --- Nombre y copyright ---
        title = QLabel(APP_NAME)
        title.setObjectName("title")
        title.setAlignment(Qt.AlignCenter)
        root.addWidget(title)

        copyright_lbl = QLabel(f"© {time.strftime('%Y')} {APP_COPYRIGHT_HOLDER}")
        copyright_lbl.setObjectName("copyright")
        copyright_lbl.setAlignment(Qt.AlignCenter)
        root.addWidget(copyright_lbl)
        root.addSpacing(14)

        root.addWidget(_sep())
        root.addSpacing(16)

        # --- Datos ---
        grid = QGridLayout()
        grid.setHorizontalSpacing(40)
        grid.setVerticalSpacing(12)
        grid.setContentsMargins(28, 0, 0, 0)
        for i, (k, v) in enumerate((
            (t("about.version"), APP_VERSION),
            (t("about.license"), APP_LICENSE),
            (t("about.authors"), APP_AUTHOR),
        )):
            lk = QLabel(k); lk.setObjectName("rowkey")
            lv = QLabel(v); lv.setObjectName("rowval")
            grid.addWidget(lk, i, 0)
            grid.addWidget(lv, i, 1)
        grid.setColumnStretch(1, 1)
        root.addLayout(grid)
        root.addSpacing(16)

        desc = QLabel(t("about.description"))
        desc.setObjectName("desc")
        desc.setAlignment(Qt.AlignCenter)
        desc.setWordWrap(True)
        root.addWidget(desc)

        root.addSpacing(16)
        root.addWidget(_sep())
        root.addSpacing(14)

        # --- Botones ---
        btns = QHBoxLayout()
        btns.setSpacing(10)
        btns.addStretch(1)
        btn_web = QPushButton(t("about.website"))
        btn_web.setIcon(QIcon(APP_GLOBE_PATH))
        btn_web.setCursor(Qt.PointingHandCursor)
        btn_web.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(APP_URL)))
        btns.addWidget(btn_web)

        btn_close = QPushButton(t("btn.close"))
        btn_close.setIcon(self.style().standardIcon(QStyle.SP_DialogCloseButton))
        btn_close.setDefault(True)
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_close)
        root.addLayout(btns)

        # Alto ajustado al contenido (sin espacio sobrante)
        root.activate()
        self.setFixedHeight(root.heightForWidth(480) if root.hasHeightForWidth() else self.sizeHint().height())
