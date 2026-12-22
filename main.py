#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys

from PySide6.QtCore import QSettings
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from resources import i18n
from resources.constants import APP_ICON_PATH, APP_NAME


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("Kaon")
    app.setWindowIcon(QIcon(APP_ICON_PATH))

    code = i18n.init(QSettings("Kaon", "DownloadManager").value("language", i18n.AUTO))
    i18n.install_qt_translator(app, code)

    from ui.main_window import DownloadManager
    w = DownloadManager()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
