import json
import os
import re

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator

AUTO = "auto"
BUILTIN_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "translations")
_CODE_RE = re.compile(r"^[A-Za-z]{2,3}([-_][A-Za-z0-9]{2,8})?$")

_strings = {}



def _read(path):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("root is not an object")
    return data



def discover():
    """Devuelve los paquetes JSON instalados manualmente en translations/."""
    found = {}
    for folder in (BUILTIN_DIR,):
        if not os.path.isdir(folder):
            continue
        for fname in sorted(os.listdir(folder)):
            if not fname.endswith(".json"):
                continue
            path = os.path.join(folder, fname)
            try:
                meta = _read(path).get("_meta") or {}
            except (OSError, ValueError):
                continue
            code, name = meta.get("code"), meta.get("name")
            if isinstance(code, str) and isinstance(name, str) and _CODE_RE.match(code):
                found[code] = (name, path)
    return found


def _system_code(found):
    by_norm = {c.lower().replace("_", "-"): c for c in found}
    for tag in QLocale.system().uiLanguages():
        tag = tag.lower().replace("_", "-")
        for cand in (tag, tag.split("-")[0]):
            if cand in by_norm:
                return by_norm[cand]
    return "en"


def init(choice=AUTO):
    """Carga es -> en -> idioma elegido, de modo que las claves ausentes caen al inglés."""
    found = discover()
    code = choice if choice in found else _system_code(found)
    _strings.clear()
    for c in ("es", "en", code):
        if c not in found:
            continue
        try:
            data = _read(found[c][1])
        except (OSError, ValueError):
            continue
        _strings.update({k: v for k, v in data.items() if k != "_meta" and isinstance(v, str)})
    return code


def t(key, **kw):
    text = _strings.get(key, key)
    if not kw:
        return text
    try:
        return text.format(**kw)
    except (KeyError, IndexError, ValueError):
        return text



def install_qt_translator(app, code):
    """Traduce los textos propios de Qt (botones Aceptar/Cancelar, etc.)."""
    base = code.replace("-", "_")
    path = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    for name in dict.fromkeys((base, base.split("_")[0])):
        tr = QTranslator(app)
        if tr.load(f"qtbase_{name}", path):
            app.installTranslator(tr)
            return
