"""Descargas HTTP/HTTPS/FTP con wget o curl, con la misma interfaz de estado que aria2."""
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from urllib.parse import unquote, urlparse

from resources.i18n import t

EXT_PREFIX = "kaon-"
HELPERS = ("aria2", "wget", "curl")
PARALLEL_CHOICES = (4, 6, 8, 16)
EXTERNAL_SCHEMES = ("http", "https", "ftp")
MIN_SEGMENT = 1024 * 1024
RETRY_OPTIONS = ("dir", "out", "user-agent", "referer", "split", "max-connection-per-server",
                 "max-download-limit")


def is_external_gid(gid):
    return isinstance(gid, str) and gid.startswith(EXT_PREFIX)


def parse_rate(text):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([KkMm]?)", (text or "").strip())
    if not m:
        return 0
    mult = {"": 1, "k": 1024, "m": 1024 ** 2}[m.group(2).lower()]
    return int(float(m.group(1)) * mult)


def _safe_name(name):
    name = os.path.basename(name.replace("\\", "/")).strip()
    return "" if name in ("", ".", "..") else name


def _name_from_url(url):
    return _safe_name(unquote(urlparse(url).path))


def _name_from_disposition(header):
    m = re.search(r"filename\*\s*=\s*[^']*'[^']*'([^;]+)", header, re.I)
    if m:
        return _safe_name(unquote(m.group(1).strip().strip('"')))
    m = re.search(r'filename\s*=\s*"?([^";]+)"?', header, re.I)
    return _safe_name(m.group(1)) if m else ""


def _unique(path):
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 1
    while os.path.exists(f"{stem} ({n}){ext}"):
        n += 1
    return f"{stem} ({n}){ext}"


def _stop(proc):
    try:
        proc.terminate()
    except OSError:
        pass


def _reap(procs, thread, timeout=2.0):
    """Espera a que procesos e hilo terminen, para que no reescriban lo que se va a borrar."""
    for p in procs:
        try:
            p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
    if thread:
        thread.join(timeout)


class Job:
    """Una descarga dividida en `segments` rangos; cada rango va a su propio .part."""

    def __init__(self, url, opts, helper, segments, timeout=30, retries=3):
        self.gid = EXT_PREFIX + uuid.uuid4().hex[:11]
        self.url = url
        self.helper = helper
        self.segments = segments
        self.timeout = timeout
        self.retries = retries
        self.dir = opts.get("dir") or os.path.expanduser("~")
        self.out = _safe_name(opts.get("out", ""))
        self.ua = opts.get("user-agent", "")
        self.referer = opts.get("referer", "")
        self.rate = parse_rate(opts.get("max-download-limit", ""))
        self.name = self.out or _name_from_url(url) or "download"
        self.path = os.path.join(self.dir, self.name)
        self.state = "active"          # active | paused | complete | error | removed
        self.error = ""
        self.total = 0
        self.completed = 0
        self.ranges = []
        self.can_range = False
        self.prepared = False
        self.procs = []
        self.speed = 0
        self.run_id = 0
        self._thread = None
        self._lock = threading.Lock()

    # ---------- ficheros ----------
    def part(self, i):
        return f"{self.path}.{self.gid[len(EXT_PREFIX):]}.part{i}"

    def _parts(self):
        return [self.part(i) for i in range(len(self.ranges) or 1)]

    def _parts_size(self):
        size = 0
        for p in self._parts():
            try:
                size += os.path.getsize(p)
            except OSError:
                pass
        return size

    def _delete_parts(self):
        for p in self._parts():
            try:
                os.remove(p)
            except OSError:
                pass

    # ---------- control ----------
    def start(self):
        with self._lock:
            self.run_id += 1
            run_id = self.run_id
            self.state = "active"
            self.error = ""
        previous = self._thread
        self._thread = threading.Thread(target=self._run, args=(run_id, previous), daemon=True)
        self._thread.start()

    def restart(self):
        self.start()

    def pause(self):
        with self._lock:
            if self.state != "active":
                return
            self.state = "paused"
            procs = list(self.procs)
        for p in procs:
            _stop(p)
        self.speed = 0

    def remove(self):
        with self._lock:
            self.run_id += 1
            if self.state in ("active", "paused"):
                self.state = "removed"
            procs = list(self.procs)
        for p in procs:
            _stop(p)
        _reap(procs, self._thread)
        self.speed = 0
        self._delete_parts()

    def outputs(self):
        """Archivos finales creados por esta descarga (antes de terminar, la ruta aún no es suya)."""
        return [self.path] if self.completed else []

    def _alive(self, run_id):
        return self.state == "active" and run_id == self.run_id

    def _fail(self, message):
        self.state = "error"
        self.error = message[:300]
        self.speed = 0

    # ---------- ejecución ----------
    def _run(self, run_id, previous=None):
        if previous:
            previous.join()
        try:
            if not self.prepared:
                self._prepare()
            if self._alive(run_id):
                self._launch_and_wait(run_id)
        except Exception as e:
            if self._alive(run_id):
                self._fail(str(e))

    def _prepare(self):
        import requests

        headers = {"Range": "bytes=0-0"}
        if self.ua:
            headers["User-Agent"] = self.ua
        if self.referer:
            headers["Referer"] = self.referer
        disposition, url_name = "", ""
        try:
            with requests.get(self.url, headers=headers, stream=True,
                              allow_redirects=True, timeout=self.timeout) as r:
                if r.status_code == 206:
                    m = re.search(r"/(\d+)\s*$", r.headers.get("Content-Range", ""))
                    if m:
                        self.total, self.can_range = int(m.group(1)), True
                elif r.status_code == 200:
                    self.total = int(r.headers.get("Content-Length", 0) or 0)
                disposition = _name_from_disposition(r.headers.get("Content-Disposition", ""))
                url_name = _name_from_url(r.url)
        except (requests.RequestException, ValueError):
            pass

        name = self.out or disposition or url_name or self.name
        self.path = _unique(os.path.join(self.dir, name))
        self.name = os.path.basename(self.path)

        if self.can_range and self.total:
            n = max(1, min(self.segments, self.total // MIN_SEGMENT))
            size = -(-self.total // n)
            self.ranges = [(i * size, min(self.total - 1, (i + 1) * size - 1))
                           for i in range(n) if i * size < self.total]
        else:
            self.ranges = [(0, None)]
        os.makedirs(self.dir, exist_ok=True)
        self.prepared = True

    def _cmd(self, start, end, rate):
        """start: byte inicial (solo con rangos). wget no limita el final: lo corta _pump."""
        ranged = self.can_range
        if self.helper == "curl":
            cmd = ["curl", "-sS", "-L", "--fail",
                   "--connect-timeout", str(self.timeout)]
            if ranged:
                cmd += ["-r", f"{start}-{end}"]
            if self.ua:
                cmd += ["-A", self.ua]
            if self.referer:
                cmd += ["-e", self.referer]
            if rate:
                cmd += ["--limit-rate", str(rate)]
            return cmd + [self.url]
        cmd = ["wget", "-nv", f"--timeout={self.timeout}", "-O", "-"]
        if ranged and start > 0:
            cmd.append(f"--start-pos={start}")
        if self.ua:
            cmd += ["--user-agent", self.ua]
        if self.referer:
            cmd += ["--referer", self.referer]
        if rate:
            cmd += [f"--limit-rate={rate}"]
        return cmd + [self.url]

    @staticmethod
    def _pump(proc, part, append, remaining, result):
        """Copia stdout al .part; si se conoce el tamaño, corta al completar el segmento."""
        received = 0
        with open(part, "ab" if append else "wb", buffering=0) as out:
            while remaining is None or remaining > 0:
                chunk = proc.stdout.read1(65536 if remaining is None else min(65536, remaining))
                if not chunk:
                    break
                out.write(chunk)
                received += len(chunk)
                if remaining is not None:
                    remaining -= len(chunk)
        if remaining == 0:
            _stop(proc)
        proc.wait()
        result["done"] = remaining == 0 or (remaining is None and proc.returncode == 0)
        result["error"] = (proc.returncode, proc.stderr.read().decode(errors="replace").strip())
        result["received"] = received
        proc.stdout.close()
        proc.stderr.close()

    def _download_segment(self, i, start, end, length, have, rate, run_id, results):
        part = self.part(i)
        attempts = 0
        while attempts <= self.retries:
            if not self._alive(run_id):
                return
            offset = start + have if self.can_range else start
            remaining = None if length is None else length - have
            if remaining == 0:
                results.append({"done": True, "error": (0, "")})
                return
            proc = None
            try:
                with self._lock:
                    if not self._alive(run_id):
                        return
                    proc = subprocess.Popen(self._cmd(offset, end, rate),
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                    self.procs.append(proc)
                result = {}
                self._pump(proc, part, self.can_range and have > 0, remaining, result)
            except Exception as e:
                result = {"done": False, "error": (-1, str(e)), "received": 0}
            finally:
                if proc is not None:
                    with self._lock:
                        if proc in self.procs:
                            self.procs.remove(proc)

            if result.get("done"):
                results.append(result)
                return
            if not self._alive(run_id):
                return
            attempts += 1
            if attempts > self.retries:
                results.append(result)
                return
            if self.can_range:
                have += result.get("received", 0)
            else:
                have = 0  # Sin rangos, la siguiente tentativa debe sobrescribir el parcial.
            time.sleep(1)

    def _launch_and_wait(self, run_id):
        per_rate = self.rate // len(self.ranges) if self.rate else 0
        running = []
        results = []
        with self._lock:
            if not self._alive(run_id):
                return
            self.procs = []
            for i, (start, end) in enumerate(self.ranges):
                part = self.part(i)
                have = os.path.getsize(part) if os.path.exists(part) else 0
                length = None if end is None else end - start + 1
                if not self.can_range or (length is not None and have > length):
                    have = 0
                if length is not None and have == length:
                    continue
                th = threading.Thread(
                    target=self._download_segment, daemon=True,
                    args=(i, start, end, length, have, per_rate, run_id, results))
                th.start()
                running.append(th)

        last, last_t = self._parts_size(), time.time()
        while any(th.is_alive() for th in running):
            time.sleep(0.4)
            now = time.time()
            if now - last_t >= 1:
                cur = self._parts_size()
                self.speed = max(0, (cur - last) / (now - last_t))
                last, last_t = cur, now
        self.speed = 0
        if not self._alive(run_id):
            return
        failed = [r["error"] for r in results if not r.get("done")]
        if failed:
            code, detail = failed[0]
            self._fail(t("err.ext_failed", helper=self.helper, code=code, detail=detail))
            return
        self._finish()

    def _finish(self):
        if self.total and self._parts_size() != self.total:
            self._fail(t("err.ext_incomplete"))
            return
        parts = self._parts()
        if len(parts) == 1:
            os.replace(parts[0], self.path)
        else:
            with open(self.path, "wb") as out:
                for p in parts:
                    with open(p, "rb") as src:
                        shutil.copyfileobj(src, out)
            self._delete_parts()
        self.completed = os.path.getsize(self.path)
        self.state = "complete"

    # ---------- estado estilo aria2 ----------
    def status(self):
        done = self.completed if self.state == "complete" else self._parts_size()
        total = self.total or done
        return {
            "gid": self.gid, "status": self.state,
            "totalLength": str(total), "completedLength": str(done),
            "downloadSpeed": str(int(self.speed)), "uploadSpeed": "0", "uploadLength": "0",
            "connections": str(sum(1 for p in self.procs if p.poll() is None)),
            "dir": self.dir,
            "errorCode": "1" if self.state == "error" else "0",
            "errorMessage": self.error,
            "files": [{
                "index": "1", "path": self.path, "length": str(total),
                "completedLength": str(done), "selected": "true",
                "uris": [{"uri": self.url, "status": "used"}],
            }],
        }


class DownloadRouter:
    """Fachada sobre Aria2Client: torrents/magnets/metalinks siempre a aria2;
    HTTP/HTTPS/FTP al helper elegido (aria2, wget o curl)."""

    def __init__(self, aria2):
        self.aria2 = aria2
        self.helper = "aria2"
        self.parallel = 0
        self.timeout = 30
        self.retries = 3
        self.global_limit = ""
        self._jobs = {}

    def __getattr__(self, name):
        return getattr(self.aria2, name)

    def configure(self, helper, parallel, timeout=30, retries=3):
        self.helper = helper if helper in HELPERS else "aria2"
        self.parallel = parallel if parallel in PARALLEL_CHOICES else 0
        self.timeout = max(5, min(int(timeout), 180))
        self.retries = max(0, min(int(retries), 10))

    def _job(self, gid):
        job = self._jobs.get(gid)
        if job is None:
            raise Exception(t("err.unknown_gid", gid=gid))
        return job

    def _jobs_in(self, states):
        return [j.status() for j in list(self._jobs.values()) if j.state in states]

    # ---- agregar ----
    def add_uri(self, urls, options=None):
        url = urls[0] if urls else ""
        if self.helper == "aria2" or urlparse(url).scheme.lower() not in EXTERNAL_SCHEMES:
            return self.aria2.add_uri(urls, options)
        if not shutil.which(self.helper):
            raise Exception(t("err.helper_missing", helper=self.helper))
        opts = dict(options or {})
        opts.setdefault("max-download-limit", self.global_limit)
        job = Job(url, opts, self.helper, self.parallel or 1,
                  self.timeout, self.retries)
        self._jobs[job.gid] = job
        job.start()
        return job.gid

    def add_media(self, url, media, options=None):
        """Descarga de vídeo/audio con yt-dlp + ffmpeg (cualquier sitio que yt-dlp soporte)."""
        from pluto.media import MediaJob, find_ffmpeg, find_ytdlp
        base = find_ytdlp()
        if not base:
            raise Exception(t("err.ytdlp_missing"))
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            raise Exception(t("err.ffmpeg_missing"))
        opts = dict(options or {})
        opts.setdefault("max-download-limit", self.global_limit)
        job = MediaJob(url, media, opts, base, ffmpeg, self.timeout, self.retries)
        self._jobs[job.gid] = job
        job.start()
        return job.gid

    def is_media(self, gid):
        job = self._jobs.get(gid)
        return job is not None and hasattr(job, "media")

    def media_info(self, gid):
        """Opciones de yt-dlp de una descarga de medios (o None si no lo es)."""
        job = self._jobs.get(gid)
        return dict(job.media) if job is not None and hasattr(job, "media") else None

    def is_external(self, gid):
        return is_external_gid(gid)

    def job_outputs(self, gid):
        return list(self._job(gid).outputs())

    def wait_stopped(self, gid, timeout=2.0):
        """aria2 detiene de forma asíncrona: espera a que suelte los archivos."""
        if is_external_gid(gid):
            return
        end = time.time() + timeout
        while time.time() < end:
            try:
                if self.aria2.tell_status(gid).get("status") not in ("active", "waiting", "paused"):
                    return
            except Exception:
                return
            time.sleep(0.05)

    def restart(self, gid):
        """Vuelve a lanzar una descarga fallida y devuelve su gid (aria2 asigna uno nuevo)."""
        if is_external_gid(gid):
            self._job(gid).restart()
            return gid
        files = self.aria2.tell_status(gid).get("files") or [{}]
        uris = list(dict.fromkeys(u["uri"] for u in files[0].get("uris", [])))
        options = self.aria2.get_option(gid) or {}
        new_gid = self.aria2.add_uri(uris, {k: options[k] for k in RETRY_OPTIONS if k in options})
        self.aria2.remove_result(gid)
        return new_gid

    # ---- consultas ----
    def tell_status(self, gid, keys=None):
        if is_external_gid(gid):
            return self._job(gid).status()
        return self.aria2.tell_status(gid, keys)

    def tell_active(self):
        return self.aria2.tell_active() + self._jobs_in(("active",))

    def tell_waiting(self, offset=0, num=50):
        return self.aria2.tell_waiting(offset, num) + self._jobs_in(("paused",))

    def tell_stopped(self, offset=0, num=50):
        return self.aria2.tell_stopped(offset, num) + self._jobs_in(("complete", "error", "removed"))

    def get_files(self, gid):
        if is_external_gid(gid):
            return self._job(gid).status()["files"]
        return self.aria2.get_files(gid)

    def get_option(self, gid):
        if is_external_gid(gid):
            job = self._job(gid)
            return {"max-download-limit": str(job.rate), "max-upload-limit": "0",
                    "split": str(len(job.ranges) or 1), "dir": job.dir}
        return self.aria2.get_option(gid)

    def get_global_stat(self):
        gs = dict(self.aria2.get_global_stat())
        jobs = list(self._jobs.values())
        count = lambda *states: sum(1 for j in jobs if j.state in states)
        gs["downloadSpeed"] = str(int(gs.get("downloadSpeed", 0))
                                  + int(sum(j.speed for j in jobs if j.state == "active")))
        gs["numActive"] = str(int(gs.get("numActive", 0)) + count("active"))
        gs["numWaiting"] = str(int(gs.get("numWaiting", 0)) + count("paused"))
        gs["numStopped"] = str(int(gs.get("numStopped", 0)) + count("complete", "error", "removed"))
        return gs

    # ---- control ----
    def pause(self, gid):
        if is_external_gid(gid):
            return self._job(gid).pause()
        return self.aria2.pause(gid)

    def unpause(self, gid):
        if is_external_gid(gid):
            job = self._job(gid)
            if job.state == "paused":
                job.start()
            return "OK"
        return self.aria2.unpause(gid)

    # group: "all" | "media" (yt-dlp) | "general" (aria2, wget y curl)
    def _jobs_of(self, group):
        return [j for j in list(self._jobs.values())
                if group == "all" or hasattr(j, "media") == (group == "media")]

    def groups_in(self, states):
        """Grupos ("general", "media") que tienen alguna descarga en esos estados."""
        found = {"media" if hasattr(j, "media") else "general"
                 for j in list(self._jobs.values()) if j.state in states}
        if "general" not in found:
            items = self.aria2.tell_active() + self.aria2.tell_waiting(0, 10000)
            if any(d.get("status") in states for d in items):
                found.add("general")
        return found

    def pause_all(self, group="all"):
        for job in self._jobs_of(group):
            job.pause()
        if group != "media":
            return self.aria2.pause_all()

    def unpause_all(self, group="all"):
        for job in self._jobs_of(group):
            if job.state == "paused":
                job.start()
        if group != "media":
            return self.aria2.unpause_all()

    def remove(self, gid):
        if is_external_gid(gid):
            return self._job(gid).remove()
        return self.aria2.remove(gid)

    def remove_result(self, gid):
        if is_external_gid(gid):
            self._jobs.pop(gid, None)
            return "OK"
        return self.aria2.remove_result(gid)

    def change_position(self, gid, pos, how="POS_SET"):
        if is_external_gid(gid):
            return pos
        return self.aria2.change_position(gid, pos, how)

    def change_option(self, gid, options):
        if is_external_gid(gid):
            job = self._job(gid)
            rate = parse_rate(options.get("max-download-limit", ""))
            if "max-download-limit" in options and rate != job.rate:
                job.rate = rate
                if job.state == "active":       # el límite va en la línea de órdenes
                    job.pause()
                    job.start()
            return "OK"
        return self.aria2.change_option(gid, options)

    def change_global_option(self, options):
        self.global_limit = options.get("max-overall-download-limit", "")
        return self.aria2.change_global_option(options)

    def purge_download_result(self):
        for gid, job in list(self._jobs.items()):
            if job.state in ("complete", "error", "removed"):
                self._jobs.pop(gid, None)
        return self.aria2.purge_download_result()

    def shutdown(self):
        for job in list(self._jobs.values()):
            job.remove()
