"""Operaciones con archivos sin dependencias de Qt: localizar los archivos de una descarga
y copiarlos a cualquier carpeta con progreso y cancelación."""
import os
import shutil


class CopyCancelled(Exception):
    pass


def is_complete(info):
    """Una descarga está terminada si aria2/el motor externo la marcó como completa."""
    raw = info.get("raw_status") or ""
    if raw:
        return raw == "complete"
    return info.get("status") == "stopped" and info.get("errorCode", "0") == "0"


def download_paths(info):
    """Rutas existentes que forman el resultado de una descarga (archivo(s) o carpeta)."""
    target = info.get("target_path") or ""
    if info.get("is_folder") and os.path.isdir(target):
        return [target]
    paths = [p for p in info.get("file_paths") or [] if os.path.isfile(p)]
    if not paths and os.path.isfile(target):
        paths = [target]
    return paths


def unique_path(dest_dir, name):
    """Ruta libre dentro de dest_dir: 'a.mp4' -> 'a (1).mp4' si ya existe."""
    base, ext = os.path.splitext(name)
    candidate = os.path.join(dest_dir, name)
    n = 1
    while os.path.exists(candidate):
        candidate = os.path.join(dest_dir, f"{base} ({n}){ext}")
        n += 1
    return candidate


def _inside(path, folder):
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return path == folder or path.startswith(folder + os.sep)


def copy_paths(paths, dest_dir, progress=None, cancelled=None, chunk=1 << 20):
    """Copia archivos y carpetas a dest_dir sin pisar nada (renombra si hace falta).

    progress(copiado, total, nombre) se llama tras cada bloque; cancelled() -> bool.
    Si se cancela o falla, se borra lo que esta llamada había creado.
    Devuelve la lista de rutas creadas en el nivel superior."""
    os.makedirs(dest_dir, exist_ok=True)
    jobs, tops = [], []          # jobs: (origen, destino) de archivos; dirs vacíos aparte
    empty_dirs = []
    for src in paths:
        src = os.path.abspath(src)
        if os.path.isdir(src) and _inside(dest_dir, src):
            raise ValueError("copy_into_self")
        top = unique_path(dest_dir, os.path.basename(src.rstrip(os.sep)))
        tops.append(top)
        if os.path.isdir(src):
            empty_dirs.append(top)
            for root, dirs, files in os.walk(src):
                rel = os.path.relpath(root, src)
                out = top if rel == "." else os.path.join(top, rel)
                for d in dirs:
                    empty_dirs.append(os.path.join(out, d))
                for f in files:
                    jobs.append((os.path.join(root, f), os.path.join(out, f)))
        else:
            jobs.append((src, top))

    total = 0
    for s, _d in jobs:
        try:
            total += os.path.getsize(s)
        except OSError:
            pass
    done, created = 0, []
    try:
        for d in empty_dirs:
            os.makedirs(d, exist_ok=True)
            created.append(d)
        for s, d in jobs:
            os.makedirs(os.path.dirname(d), exist_ok=True)
            with open(s, "rb") as fin, open(d, "wb") as fout:
                created.append(d)
                while True:
                    if cancelled and cancelled():
                        raise CopyCancelled()
                    block = fin.read(chunk)
                    if not block:
                        break
                    fout.write(block)
                    done += len(block)
                    if progress:
                        progress(done, total, os.path.basename(s))
            try:
                shutil.copystat(s, d)
            except OSError:
                pass
    except BaseException:
        for p in reversed(created):          # deshacer solo lo creado aquí
            try:
                os.remove(p) if os.path.isfile(p) else os.rmdir(p)
            except OSError:
                pass
        raise
    if progress and total == 0:
        progress(0, 0, "")
    return tops
