"""Descargas de vídeo/audio con yt-dlp + ffmpeg, con la misma interfaz de estado que aria2."""
import glob
import importlib.util
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid

from pluto.external import EXT_PREFIX, parse_rate, _reap, _safe_name, _stop
from resources.i18n import t

# ---------------------------------------------------------------------------
# Catálogo de formatos y calidades (valor interno, etiqueta visible)
# ---------------------------------------------------------------------------
VIDEO_HEIGHTS = (
    (0, "Best"), (2160, "2160p (4K)"), (1440, "1440p (2K)"), (1080, "1080p (Full HD)"),
    (720, "720p (HD)"), (480, "480p"), (360, "360p"), (240, "240p"), (144, "144p"),
)
VIDEO_CONTAINERS = ("mp4", "mkv", "webm")
AUDIO_FORMATS = ("mp3", "m4a", "opus", "ogg", "flac", "wav", "best")
LOSSY_AUDIO = ("mp3", "m4a", "opus", "ogg")
AUDIO_QUALITIES = ("0", "320", "256", "192", "128", "96")   # "0" = la mejor (VBR)
NO_THUMBNAIL = ("webm", "wav")   # formatos que no admiten carátula incrustada

# Navegadores que yt-dlp conoce de fábrica: clave -> carpetas por defecto de su perfil.
_FP = "~/.var/app/"      # Flatpak
BUILTIN_BROWSERS = {
    "firefox": ["~/.mozilla/firefox"],
    "chromium": ["~/.config/chromium"],
    "chrome": ["~/.config/google-chrome"],
    "brave": ["~/.config/BraveSoftware/Brave-Browser"],
    "edge": ["~/.config/microsoft-edge"],
    "opera": ["~/.config/opera"],
    "vivaldi": ["~/.config/vivaldi"],
}
# Si la carpeta por defecto no existe se prueban estas (Flatpak / Snap).
BUILTIN_FALLBACKS = {
    "firefox": [_FP + "org.mozilla.firefox/.mozilla/firefox", "~/snap/firefox/common/.mozilla/firefox"],
    "chromium": [_FP + "org.chromium.Chromium/config/chromium", "~/snap/chromium/common/chromium"],
    "chrome": [_FP + "com.google.Chrome/config/google-chrome"],
    "brave": [_FP + "com.brave.Browser/config/BraveSoftware/Brave-Browser"],
    "edge": [_FP + "com.microsoft.Edge/config/microsoft-edge"],
    "opera": [_FP + "com.opera.Opera/config/opera"],
    "vivaldi": [_FP + "com.vivaldi.Vivaldi/config/vivaldi"],
}
# Navegadores derivados: clave -> (motor, etiqueta, carpetas donde suele estar el perfil).
# yt-dlp los lee como "motor:ruta"; busca recursivamente el archivo de cookies dentro de la ruta.
DERIVED_BROWSERS = {
    "helium": ("chromium", "Helium", [
        "~/.config/net.imput.helium", "~/.config/helium", "~/.config/Helium",
        _FP + "net.imput.helium/config/net.imput.helium", _FP + "net.imput.helium/config/helium"]),
    "mullvad": ("firefox", "Mullvad Browser", [
        "~/.mullvad", "~/.mullvad-browser", "~/.local/share/mullvad-browser",
        _FP + "net.mullvad.MullvadBrowser/.mullvad", _FP + "net.mullvad.MullvadBrowser"]),
    "librewolf": ("firefox", "LibreWolf", [
        "~/.librewolf", _FP + "io.gitlab.librewolf-community/.librewolf"]),
    "zen": ("firefox", "Zen", ["~/.zen", _FP + "app.zen_browser.zen/.zen"]),
    "floorp": ("firefox", "Floorp", ["~/.floorp", _FP + "one.ablaze.floorp/.floorp"]),
    "waterfox": ("firefox", "Waterfox", ["~/.waterfox", _FP + "net.waterfox.waterfox/.waterfox"]),
}
CUSTOM_BROWSERS = {"custom-chromium": "chromium", "custom-firefox": "firefox"}
COOKIE_BROWSERS = ("",) + tuple(BUILTIN_BROWSERS) + tuple(DERIVED_BROWSERS) + tuple(CUSTOM_BROWSERS)


def _first_existing(paths):
    for p in paths:
        p = os.path.expanduser(p)
        if os.path.isdir(p):
            return p
    return ""


def cookies_arg(browser, profile=""):
    """Valor de --cookies-from-browser (motor[:ruta]) o None si no se usan cookies."""
    profile = os.path.expanduser((profile or "").strip())
    if browser in DERIVED_BROWSERS:
        engine, _label, candidates = DERIVED_BROWSERS[browser]
    elif browser in CUSTOM_BROWSERS:
        engine, candidates = CUSTOM_BROWSERS[browser], []
    elif browser in BUILTIN_BROWSERS:
        engine = browser
        candidates = []
        if not profile and not _first_existing(BUILTIN_BROWSERS[browser]):
            candidates = BUILTIN_FALLBACKS.get(browser, [])
    else:
        return None
    path = profile or _first_existing(candidates)
    return f"{engine}:{path}" if path else engine

SQUARE_THUMB_PPA = "ThumbnailsConvertor+FFmpeg_o:-q:v 1 -vf \"crop='min(iw,ih)':'min(iw,ih)'\""

DEFAULT_MEDIA = {
    "cookies_browser": "", "cookies_profile": "", "cookies_file": "",
    "mode": "video", "height": 0, "container": "mp4",
    "audio_format": "mp3", "audio_quality": "0",
    "subs": False, "sub_langs": "es,en", "thumbnail": False, "thumb_square": True, "metadata": True,
    "playlist": False, "auto_retry": -1, "crop": "",
}

_STREAM_SUFFIX = re.compile(r"\.f[\w-]+(?=\.\w+$)")
_SUB_LANGS = re.compile(r"^[\w.*,\-]+$")
_NUM_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
_SIDECARS = (".webp", ".jpg", ".png", ".vtt", ".srt")   # carátulas y subtítulos temporales


def find_ytdlp():
    """Devuelve el comando base de yt-dlp como lista, o None si no está."""
    exe = shutil.which("yt-dlp")
    if exe:
        return [exe]
    if importlib.util.find_spec("yt_dlp"):
        return [sys.executable, "-m", "yt_dlp"]
    return None


_JS_CACHE = {}


def js_runtime_args(base):
    """YouTube necesita un runtime JS (deno, node o bun). yt-dlp solo activa deno por defecto,
    así que si hay node/bun y esta versión de yt-dlp lo admite, se le indica cuál usar."""
    key = tuple(base)
    if key in _JS_CACHE:
        return _JS_CACHE[key]
    args = []
    if not shutil.which("deno"):
        for rt in ("node", "bun"):
            path = shutil.which(rt)
            if path:
                try:
                    out = subprocess.run(list(base) + ["--help"], capture_output=True, text=True,
                                         timeout=30).stdout
                except (OSError, subprocess.SubprocessError):
                    out = ""
                if "--js-runtimes" in out:
                    args = ["--js-runtimes", f"{rt}:{path}"]
                break
    _JS_CACHE[key] = args
    return args


def find_ffmpeg():
    return shutil.which("ffmpeg")


def normalize_media(media):
    """Completa y valida el diccionario de opciones con valores seguros."""
    m = dict(DEFAULT_MEDIA)
    m.update(media or {})
    m["mode"] = "audio" if m["mode"] == "audio" else "video"
    try:
        m["height"] = int(m["height"])
    except (TypeError, ValueError):
        m["height"] = 0
    if m["height"] not in dict(VIDEO_HEIGHTS):
        m["height"] = 0
    if m["container"] not in VIDEO_CONTAINERS:
        m["container"] = "mp4"
    if m["audio_format"] not in AUDIO_FORMATS:
        m["audio_format"] = "mp3"
    if str(m["audio_quality"]) not in AUDIO_QUALITIES:
        m["audio_quality"] = "0"
    m["audio_quality"] = str(m["audio_quality"])
    langs = str(m["sub_langs"]).replace(" ", "")
    m["sub_langs"] = langs if langs and _SUB_LANGS.match(langs) else "es,en"
    for k in ("subs", "thumbnail", "thumb_square", "metadata", "playlist"):
        m[k] = bool(m[k])
    if m["cookies_browser"] not in COOKIE_BROWSERS:
        m["cookies_browser"] = ""
    try:
        m["auto_retry"] = max(-1, min(int(m["auto_retry"]), 20))
    except (TypeError, ValueError):
        m["auto_retry"] = -1
    m["crop"] = m["crop"] if parse_crop(m["crop"]) else ""
    m["cookies_file"] = str(m["cookies_file"] or "").strip()
    m["cookies_profile"] = str(m["cookies_profile"] or "").strip()
    return m


def parse_crop(text):
    """(x, y, ancho, alto) en fracciones de la imagen, o None si no es un recorte válido."""
    try:
        x, y, w, h = (float(v) for v in str(text).split(","))
    except ValueError:
        return None
    valid = 0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 - x + 0.001 and 0 < h <= 1 - y + 0.001
    return (x, y, w, h) if valid else None


def crop_ppa(part):
    x, y, w, h = part
    return (f"ThumbnailsConvertor+ffmpeg_o:-vf crop=trunc(iw*{w:.4f}):trunc(ih*{h:.4f})"
            f":trunc(iw*{x:.4f}):trunc(ih*{y:.4f})")


def cookie_args(media):
    path = media.get("cookies_file")
    if path and os.path.isfile(path):
        return ["--cookies", path]
    if media.get("cookies_browser"):
        return ["--cookies-from-browser",
                cookies_arg(media["cookies_browser"], media.get("cookies_profile", ""))]
    return []


def video_format(height, container):
    """Selector -f: prefiere flujos nativos del contenedor y recurre a cualquiera."""
    h = f"[height<={height}]" if height else ""
    native = {"mp4": ("[ext=mp4]", "[ext=m4a]"), "webm": ("[ext=webm]", "[ext=webm]")}.get(container)
    parts = []
    if native:
        parts.append(f"bv*{h}{native[0]}+ba{native[1]}")
    if container != "webm":     # a webm solo se puede unir con flujos webm
        parts.append(f"bv*{h}+ba")
        parts.append(f"b{h}")
        if h:
            parts.append("b")
    else:
        parts.append(f"b{h}[ext=webm]")
    return "/".join(parts)


def build_command(base, url, media, dest_dir, out="", rate=0, retries=3, timeout=30,
                  ffmpeg=None, extra=()):
    """Construye la línea de comandos de yt-dlp (función pura, fácil de probar)."""
    m = normalize_media(media)
    cmd = list(base) + [
        "--newline", "--progress", "--no-colors", "--no-warnings", "--no-simulate",
        "--retries", str(retries), "--fragment-retries", str(retries),
        "--socket-timeout", str(timeout),
        "--progress-template",
        "download:KAON|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|"
        "%(progress.total_bytes_estimate)s|%(progress.speed)s|%(info.playlist_index)s|"
        "%(info.n_entries)s|%(progress.filename)s",
        "--progress-template", "postprocess:KAONPP|%(progress.postprocessor)s|%(progress.status)s",
        "--print", "before_dl:KAONTITLE|%(title)s",
        "--print", "after_move:KAONFILE|%(filepath)s",
        "-P", dest_dir,
    ]
    if ffmpeg:
        cmd += ["--ffmpeg-location", ffmpeg]
    if rate:
        cmd += ["--limit-rate", str(rate)]
    cmd += cookie_args(m)

    # plantilla de salida
    out = _safe_name(out or "")
    if out:
        stem, ext = os.path.splitext(out)
        if ext.lower().lstrip(".") in VIDEO_CONTAINERS + AUDIO_FORMATS + ("m4a", "aac", "mov"):
            out = stem
        template = out + ".%(ext)s"
    elif m["playlist"]:
        template = "%(playlist_title|Playlist)s/%(playlist_index&{} - |)s%(title).150B.%(ext)s"
    else:
        template = "%(title).180B.%(ext)s"
    cmd += ["-o", template, "--yes-playlist" if m["playlist"] else "--no-playlist"]
    if m["playlist"]:
        cmd += ["--ignore-errors"]

    if m["mode"] == "audio":
        cmd += ["-f", "ba/b", "-x", "--audio-format", m["audio_format"]]
        if m["audio_format"] in LOSSY_AUDIO:
            q = m["audio_quality"]
            cmd += ["--audio-quality", "0" if q == "0" else f"{q}K"]
    else:
        cmd += ["-f", video_format(m["height"], m["container"]),
                "--merge-output-format", m["container"]]
        if m["container"] != "webm":     # fuentes de un solo archivo: respeta el contenedor pedido
            cmd += ["--remux-video", m["container"]]
        if m["subs"]:
            cmd += ["--write-subs", "--write-auto-subs", "--sub-langs", m["sub_langs"],
                    "--embed-subs"]
        if m["metadata"]:
            cmd += ["--embed-chapters"]
    if m["metadata"]:
        cmd += ["--embed-metadata"]
    target = m["audio_format"] if m["mode"] == "audio" else m["container"]
    if m["thumbnail"] and target not in NO_THUMBNAIL:
        cmd += ["--embed-thumbnail"]
        crop = parse_crop(m["crop"])
        ppa = crop_ppa(crop) if crop else None
        if not ppa and m["mode"] == "audio" and m["thumb_square"]:  # 16:9 -> cuadrado centrado
            ppa = SQUARE_THUMB_PPA
        if ppa:     # yt-dlp omite la conversión si el formato no cambia, y con ella el recorte
            cmd += ["--convert-thumbnails", "png>jpg/png", "--ppa", ppa]
    return cmd + list(extra) + ["--", url]


def _flat(text):
    """Nombre de una sola pieza (sin separadores de ruta) para mostrar mientras se descarga."""
    return (text or "").replace("/", "_").replace("\\", "_").strip() or "download"


def _num(text):
    text = (text or "").strip()
    return float(text) if _NUM_RE.match(text) else None


def parse_progress_line(line):
    """Interpreta una línea de salida; devuelve (tipo, datos) o None."""
    line = line.rstrip("\r\n")
    if line.startswith("KAON|"):
        p = line.split("|", 7)
        if len(p) < 8:
            return None
        return "progress", {
            "downloaded": _num(p[1]) or 0, "total": _num(p[2]), "estimate": _num(p[3]),
            "speed": _num(p[4]) or 0,
            "index": int(_num(p[5]) or 0), "count": int(_num(p[6]) or 0), "filename": p[7],
        }
    if line.startswith("KAONPP|"):
        p = line.split("|", 2)
        return ("postprocess", {"name": p[1], "status": p[2] if len(p) > 2 else ""})
    if line.startswith("KAONTITLE|"):
        return "title", line.split("|", 1)[1]
    if line.startswith("KAONFILE|"):
        return "file", line.split("|", 1)[1]
    return None


def _stop_group(proc):
    """Detiene yt-dlp junto con sus hijos (ffmpeg), que si no seguirían escribiendo."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (AttributeError, OSError):
        _stop(proc)


class MediaJob:
    """Una descarga de vídeo/audio gestionada por yt-dlp (ffmpeg une/convierte)."""

    def __init__(self, url, media, opts, base, ffmpeg, timeout=30, retries=3):
        self.gid = EXT_PREFIX + "m" + uuid.uuid4().hex[:10]
        self.url = url
        self.media = normalize_media(media)
        self.base = base
        self.ffmpeg = ffmpeg
        self.timeout = timeout
        self.retries = retries
        self.dir = opts.get("dir") or os.path.expanduser("~")
        self.out = _safe_name(opts.get("out", ""))
        self.rate = parse_rate(opts.get("max-download-limit", ""))
        self.name = self.out or _flat(url)
        self.path = os.path.join(self.dir, self.name)
        self.state = "active"          # active | paused | complete | error | removed
        self.error = ""
        self.phase = "download"        # download | processing
        self.ranges = []
        self.procs = []
        self.speed = 0
        self.run_id = 0
        self.files = []                # archivos finales ya terminados
        self.partials = set()          # flujos intermedios para limpiar
        self.items_bytes = 0           # bytes de elementos de lista ya acabados
        self.stream_done = 0           # bytes de flujos ya acabados del elemento actual
        self.cur = {"downloaded": 0, "total": 0, "filename": ""}
        self.index = self.count = 0
        self.created = time.time()
        self._thread = None
        self._lock = threading.Lock()

    # ---------- control ----------
    def start(self):
        with self._lock:
            self.run_id += 1
            run_id = self.run_id
            self.state = "active"
            self.error = ""
            self.phase = "download"
        previous = self._thread
        self._thread = threading.Thread(target=self._run, args=(run_id, previous), daemon=True)
        self._thread.start()

    def restart(self):
        if self.state == "error":
            self.files, self.items_bytes, self.stream_done = [], 0, 0
            self.cur = {"downloaded": 0, "total": 0, "filename": ""}
        self.start()

    def pause(self):
        with self._lock:
            if self.state != "active":
                return
            self.state = "paused"
            procs = list(self.procs)
        for p in procs:
            _stop_group(p)
        self.speed = 0

    def remove(self):
        with self._lock:
            self.run_id += 1
            if self.state in ("active", "paused"):
                self.state = "removed"
            procs = list(self.procs)
        for p in procs:
            _stop_group(p)
        _reap(procs, self._thread)
        self.speed = 0
        self._delete_partials()

    def _delete_partials(self):
        base = os.path.abspath(self.dir)
        for f in list(self.partials):
            stem, ext = os.path.splitext(_STREAM_SUFFIX.sub("", f))
            cands = [f, f + ".part", f + ".ytdl", f"{stem}.temp{ext}"]
            cands += glob.glob(glob.escape(f) + ".part-Frag*")
            # solo los acompañantes escritos durante esta descarga
            for extra in glob.glob(glob.escape(stem) + ".*"):
                try:
                    if extra.endswith(_SIDECARS) and os.path.getmtime(extra) >= self.created - 1:
                        cands.append(extra)
                except OSError:
                    pass
            for cand in cands:
                ap = os.path.abspath(cand)
                if ap.startswith(base + os.sep) and os.path.isfile(ap):
                    try:
                        os.remove(ap)
                    except OSError:
                        pass

    def outputs(self):
        return list(self.files)

    def _alive(self, run_id):
        return self.state == "active" and run_id == self.run_id

    def _fail(self, message, limit=300):
        self.state = "error"
        self.error = (message or "")[:limit]
        self.speed = 0

    # ---------- ejecución ----------
    def _run(self, run_id, previous=None):
        if previous:
            previous.join()
        try:
            os.makedirs(self.dir, exist_ok=True)
            cmd = build_command(self.base, self.url, self.media, self.dir, self.out,
                                self.rate, self.retries, self.timeout, self.ffmpeg,
                                js_runtime_args(self.base))
            other = []      # líneas que no son de progreso (errores de yt-dlp)
            with self._lock:
                if not self._alive(run_id):
                    return
                # yt-dlp manda el progreso a stderr cuando usa --print: se unifican ambos flujos.
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        text=True, encoding="utf-8", errors="replace",
                                        start_new_session=True)
                self.procs = [proc]
            for line in proc.stdout:
                if self.run_id != run_id:
                    break
                if not self._handle(line):
                    other.append(line)
            proc.wait()
            self.speed = 0
            if not self._alive(run_id):
                return
            self._finish(proc.returncode, other)
        except Exception as e:
            if self._alive(run_id):
                self._fail(str(e))

    def _handle(self, line):
        parsed = parse_progress_line(line)
        if not parsed:
            return False
        kind, data = parsed
        if kind == "title":
            if not self.out and data:
                self.name = _flat(data)
                self.path = os.path.join(self.dir, self.name)
        elif kind == "progress":
            fn = data["filename"]
            if fn and fn != self.cur["filename"]:
                if self.cur["filename"]:            # arranca otro flujo (audio tras vídeo)
                    self.stream_done += self.cur["total"] or self.cur["downloaded"]
                self.cur["filename"] = fn
                self.partials.add(fn)
            self.cur["downloaded"] = data["downloaded"]
            self.cur["total"] = data["total"] or data["estimate"] or data["downloaded"]
            self.index, self.count = data["index"], data["count"]
            self.phase = "download"
            self.speed = data["speed"]
        elif kind == "postprocess":
            self.phase = "processing"
            self.speed = 0
        elif kind == "file":
            path = data.strip()
            if path:
                self.files.append(path)
                self.path = path
                if not self.out or self.count > 1:
                    self.name = os.path.basename(path)
                try:
                    self.items_bytes += os.path.getsize(path)
                except OSError:
                    pass
            self.stream_done = 0
            self.cur = {"downloaded": 0, "total": 0, "filename": ""}
        return True

    def _finish(self, code, other):
        if code != 0 and not self.files:
            errs = [l.strip() for l in other if l.strip()]
            detail = next((l for l in reversed(errs) if l.startswith("ERROR")), errs[-1] if errs else "")
            msg = t("err.media_failed", code=code, detail=detail)
            low = detail.lower()
            if "cookies database" in low or "cookie database" in low:
                msg = t("err.media_cookies_db") + " " + msg
            elif "sign in" in low or "cookies" in low:
                m = self.media
                if m["cookies_file"] or m["cookies_browser"]:
                    src = m["cookies_file"] if m["cookies_file"] and os.path.isfile(m["cookies_file"]) \
                        else cookies_arg(m["cookies_browser"], m["cookies_profile"])
                    msg = t("err.media_cookies_used", src=src) + " " + msg
                else:
                    msg = t("err.media_cookies") + " " + msg
            self._fail(msg, 600)
            return
        if not self.files:
            self._fail(t("err.media_nofile"))
            return
        if code != 0:   # lista con elementos fallidos: se conserva lo descargado
            self.error = t("err.media_partial")
        self.partials.clear()
        self.state = "complete"

    # ---------- progreso ----------
    def _sizes(self):
        """(completado, total) en bytes; en listas, el total se extrapola."""
        done_item = self.stream_done + self.cur["downloaded"]
        total_item = self.stream_done + max(self.cur["total"], self.cur["downloaded"])
        if self.state == "complete":
            return self.items_bytes, self.items_bytes
        done = self.items_bytes + done_item
        total = self.items_bytes + total_item
        if self.count > 1 and self.index > 0:
            total = int(total / self.index * self.count)
        return min(int(done), int(max(total, done))), int(max(total, done))

    # ---------- estado estilo aria2 ----------
    def status(self):
        done, total = self._sizes()
        paths = self.files or [self.path]
        return {
            "gid": self.gid, "status": self.state,
            "totalLength": str(total), "completedLength": str(done),
            "downloadSpeed": str(int(self.speed)), "uploadSpeed": "0", "uploadLength": "0",
            "connections": "1" if self.state == "active" else "0",
            "dir": self.dir,
            "errorCode": "1" if self.state == "error" else "0",
            "errorMessage": self.error,
            "files": [{
                "index": str(i + 1), "path": p, "length": str(total if len(paths) == 1 else 0),
                "completedLength": str(done if len(paths) == 1 else 0), "selected": "true",
                "uris": [{"uri": self.url, "status": "used"}],
            } for i, p in enumerate(paths)],
        }
