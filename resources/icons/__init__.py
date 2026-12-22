import os

from PySide6.QtGui import QIcon

_DIR = os.path.dirname(__file__)


def icon(name):
    return QIcon(os.path.join(_DIR, f"{name}.svg"))
