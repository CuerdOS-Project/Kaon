import base64
import http.client
import json
import threading

from resources.constants import RPC_HOST, RPC_PORT


class Aria2Client:
    def __init__(self, host=RPC_HOST, port=RPC_PORT, secret=""):
        self.host = host
        self.port = port
        self.secret = secret
        self._local = threading.local()

    def _call(self, method, params=None):
        if params is None:
            params = []
        if self.secret:
            params = [f"token:{self.secret}"] + params
        payload = {"jsonrpc": "2.0", "id": "kaon", "method": method, "params": params}
        try:
            data = self._post(json.dumps(payload))
        except OSError:
            raise Exception("No se pudo conectar a aria2c (¿demonio activo?)")
        if "error" in data:
            raise Exception(data["error"]["message"])
        return data.get("result")

    def _post(self, body):
        """Reutiliza una conexión por hilo; reintenta una vez si el servidor la había cerrado."""
        conn = getattr(self._local, "conn", None)
        reused = conn is not None
        if conn is None:
            conn = self._local.conn = http.client.HTTPConnection(self.host, self.port, timeout=5)
        try:
            conn.request("POST", "/jsonrpc", body, {"Content-Type": "application/json"})
            return json.loads(conn.getresponse().read())
        except (OSError, http.client.HTTPException, ValueError) as e:
            conn.close()
            self._local.conn = None
            if reused and isinstance(e, ConnectionError):
                return self._post(body)
            raise OSError(e)

    # ---- Agregar ----
    def add_uri(self, urls, options=None):
        return self._call("aria2.addUri", [urls, options or {}])

    def add_torrent(self, torrent_path, options=None):
        with open(torrent_path, "rb") as f:
            data = base64.b64encode(f.read()).decode()
        return self._call("aria2.addTorrent", [data, [], options or {}])

    def add_metalink(self, metalink_path, options=None):
        with open(metalink_path, "rb") as f:
            data = base64.b64encode(f.read()).decode()
        return self._call("aria2.addMetalink", [data, options or {}])

    # ---- Consultas ----
    def tell_status(self, gid, keys=None):
        return self._call("aria2.tellStatus", [gid] + ([keys] if keys else []))

    def tell_active(self):
        return self._call("aria2.tellActive")

    def tell_waiting(self, offset=0, num=50):
        return self._call("aria2.tellWaiting", [offset, num])

    def tell_stopped(self, offset=0, num=50):
        return self._call("aria2.tellStopped", [offset, num])

    def get_files(self, gid):
        return self._call("aria2.getFiles", [gid])

    def get_option(self, gid):
        return self._call("aria2.getOption", [gid])

    def get_global_stat(self):
        return self._call("aria2.getGlobalStat")

    # ---- Control ----
    def pause(self, gid):
        return self._call("aria2.pause", [gid])

    def unpause(self, gid):
        return self._call("aria2.unpause", [gid])

    def pause_all(self):
        return self._call("aria2.pauseAll")

    def unpause_all(self):
        return self._call("aria2.unpauseAll")

    def remove(self, gid):
        return self._call("aria2.forceRemove", [gid])

    def remove_result(self, gid):
        try:
            return self._call("aria2.removeDownloadResult", [gid])
        except Exception:
            return None

    def change_position(self, gid, pos, how="POS_SET"):
        return self._call("aria2.changePosition", [gid, pos, how])

    def change_option(self, gid, options: dict):
        return self._call("aria2.changeOption", [gid, options])

    def change_global_option(self, options: dict):
        return self._call("aria2.changeGlobalOption", [options])

    def purge_download_result(self):
        return self._call("aria2.purgeDownloadResult")
