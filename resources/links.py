"""Reconocer enlaces en texto/portapapeles y decidir si hay que bajarlos con yt-dlp
(YouTube, YouTube Music, SoundCloud, Vimeo...) o como archivo normal."""
import re
import threading
from urllib.parse import parse_qs, urlsplit

_LINK_RE = re.compile(r"(?:https?|ftp|sftp)://[^\s<>\"']+|magnet:\?[^\s<>\"']+", re.IGNORECASE)
_TRAIL = ".,;:!?)]}»›”’"

# Sitios de vídeo/audio que yt-dlp soporta: dominio -> prefijos de ruta válidos (None = todo el sitio)
_MEDIA_HOSTS = {
    "youtube.com": None, "youtu.be": None, "youtube-nocookie.com": None,
    "vimeo.com": None, "dailymotion.com": None, "dai.ly": None,
    "twitch.tv": None, "soundcloud.com": None, "bandcamp.com": None, "mixcloud.com": None,
    "tiktok.com": None, "bilibili.com": None, "nicovideo.jp": None, "rumble.com": None,
    "odysee.com": None, "kick.com": None, "streamable.com": None, "ok.ru": None,
    "v.redd.it": None, "fb.watch": None, "vm.tiktok.com": None, "clyp.it": None,
    "twitter.com": ("/status/", "/i/"), "x.com": ("/status/", "/i/"),
    "instagram.com": ("/p/", "/reel", "/tv/", "/stories/"),
    "facebook.com": ("/watch", "/videos/", "/reel", "/share/v/", "/share/r/"),
    "reddit.com": ("/r/",),
}
# Extensiones de archivo directo: nunca se consultan a los extractores de yt-dlp.
_FILE_EXTS = (".zip", ".7z", ".rar", ".tar", ".gz", ".xz", ".bz2", ".zst", ".iso", ".img", ".deb", ".rpm",
              ".xbps", ".appimage", ".exe", ".msi", ".dmg", ".apk", ".pdf", ".torrent", ".metalink", ".meta4")
_MUSIC_HOSTS = ("music.youtube.com", "soundcloud.com", "bandcamp.com", "mixcloud.com", "clyp.it")


def extract_links(text):
    """Enlaces (http/https/ftp/sftp/magnet) de un texto, sin repetir y en orden."""
    out = []
    for m in _LINK_RE.finditer(text or ""):
        link = m.group(0).rstrip(_TRAIL)
        if link and link not in out:
            out.append(link)
    return out


def _host(url):
    return (urlsplit(url).hostname or "").lower()


def _match(host, domain):
    return host == domain or host.endswith("." + domain)


_extractors = None
_extractors_lock = threading.Lock()


def _ytdlp_extractors():
    """Extractores de yt-dlp (sin el genérico), cargados una sola vez. Vacío si el módulo no está."""
    global _extractors
    with _extractors_lock:
        if _extractors is None:
            try:
                from yt_dlp.extractor import gen_extractor_classes
                _extractors = [ie for ie in gen_extractor_classes()
                               if ie.ie_key() != "Generic" and ie.working()]
            except Exception:
                _extractors = []
        return _extractors


def prewarm():
    """Carga los extractores en segundo plano para que la primera detección no bloquee la interfaz."""
    threading.Thread(target=_ytdlp_extractors, daemon=True).start()


def _ytdlp_supports(url):
    return any(ie.suitable(url) for ie in _ytdlp_extractors())


def is_media_url(url):
    """True si el enlace es de una página de vídeo/audio que yt-dlp sabe descargar: primero la lista
    de sitios conocidos y, si no coincide, los extractores de yt-dlp (cualquier otro sitio compatible)."""
    if not url.lower().startswith(("http://", "https://")):
        return False
    parts = urlsplit(url)
    host, path = _host(url), parts.path.lower()
    for domain, prefixes in _MEDIA_HOSTS.items():
        if _match(host, domain):
            if prefixes is None:
                return True
            return any(path.startswith(p) or p in path for p in prefixes)
    if path.endswith(_FILE_EXTS):
        return False
    return _ytdlp_supports(url)


def is_music_url(url):
    """Sitios pensados para música: se prefiere el modo «solo audio»."""
    host = _host(url)
    return any(_match(host, d) for d in _MUSIC_HOSTS)


def is_playlist_url(url):
    """Lista de reproducción sin un vídeo concreto (p. ej. youtube.com/playlist?list=...)."""
    parts = urlsplit(url)
    q = parse_qs(parts.query)
    if _match(_host(url), "youtube.com") and "list" in q and "v" not in q:
        return True
    return "/sets/" in parts.path.lower() or "/album/" in parts.path.lower()


def site_label(url):
    host = _host(url)
    if _match(host, "music.youtube.com"):
        return "YouTube Music"
    for domain, label in (("youtube.com", "YouTube"), ("youtu.be", "YouTube"), ("soundcloud.com", "SoundCloud"),
                          ("vimeo.com", "Vimeo"), ("twitch.tv", "Twitch"), ("tiktok.com", "TikTok"),
                          ("bandcamp.com", "Bandcamp"), ("instagram.com", "Instagram"),
                          ("facebook.com", "Facebook"), ("twitter.com", "X"), ("x.com", "X")):
        if _match(host, domain):
            return label
    return host
