import os

from PySide6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox, QStyle, QVBoxLayout

from resources.i18n import t
from ui.dialogs import (
    ActiveDownloadOptionsDialog, DownloadDetailsDialog, TorrentFileSelectorDialog
)
from pluto.poller import parse_download
from resources.fileops import download_paths
from resources.utils import delete_download_files, open_path
from ui.fileshare import add_copy_actions
from ui.widgets import CoverPreview


class DownloadActions:
    """Todas las acciones que se pueden hacer sobre una descarga concreta."""

    def __init__(self, window):
        self.win = window

    @property
    def client(self):
        return self.win.client

    def _say(self, text):
        self.win.set_status(text)

    # ------------------------------------------------------------
    # Menú contextual
    # ------------------------------------------------------------
    def show_menu(self, gid, global_pos):
        try:
            menu = self.build_menu(gid)
        except Exception as e:
            self._say(t("act.menu_error", error=e))
            return
        menu.exec(global_pos)

    def build_menu(self, gid):
        st = self.client.tell_status(gid)
        state = st.get("status", "")
        info = parse_download(st, state)
        sty = self.win.style()
        menu = QMenu(self.win)

        def add(target_menu, text, icon, fn, enabled=True):
            act = target_menu.addAction(sty.standardIcon(icon), text)
            act.setEnabled(enabled)
            act.triggered.connect(lambda checked=False, f=fn: f())
            return act

        target = info["target_path"]
        base_dir = info["dir"]
        target_exists = bool(target) and os.path.exists(target)

        add(menu, t("menu.details"), QStyle.SP_FileDialogInfoView,
            lambda: self.show_details(gid))
        if self.client.is_media(gid) and info["uris"]:
            add(menu, t("menu.cover"), QStyle.SP_FileDialogContentsView,
                lambda: self.show_cover(gid, info["uris"][0]))
        menu.addSeparator()

        # ---- Abrir: distinto para archivo y carpeta ----
        if info["is_folder"]:
            add(menu, t("menu.open_torrent_folder"), QStyle.SP_DirOpenIcon,
                lambda: open_path(target), target_exists)

            sub = menu.addMenu(sty.standardIcon(QStyle.SP_FileIcon),
                               t("menu.open_torrent_file", n=info["file_count"]))
            for p in info["file_paths"][:30]:
                label = os.path.relpath(p, target) if target and p.startswith(target) else os.path.basename(p)
                add(sub, label, QStyle.SP_FileIcon,
                    lambda p=p: open_path(p), os.path.isfile(p))
            if info["file_count"] > 30:
                sub.addAction(t("menu.more_files")).setEnabled(False)
            containing = base_dir
        else:
            add(menu, t("menu.open_file"), QStyle.SP_FileIcon,
                lambda: open_path(target), target_exists and os.path.isfile(target))
            containing = os.path.dirname(target) if target else base_dir

        add(menu, t("menu.open_download_dir"), QStyle.SP_DirLinkIcon,
            lambda: open_path(containing or base_dir),
            os.path.isdir(containing or base_dir))
        menu.addSeparator()

        # ---- Copiar el archivo a cualquier sitio (también se puede arrastrar la fila) ----
        add_copy_actions(menu, download_paths(info), self.win, self._say, self.win.settings,
                         enabled=state == "complete" and info.get("raw_status", "complete") == "complete")
        menu.addSeparator()

        # ---- Control ----
        if state in ("active", "waiting"):
            add(menu, t("menu.pause"), QStyle.SP_MediaPause, lambda: self.pause(gid))
        elif state == "paused":
            add(menu, t("menu.resume"), QStyle.SP_MediaPlay, lambda: self.resume(gid))
        elif state == "error":
            add(menu, t("menu.retry"), QStyle.SP_BrowserReload, lambda: self.retry(gid),
                bool(info["uris"]))

        if state == "waiting":
            add(menu, t("menu.move_top"), QStyle.SP_ArrowUp,
                lambda: self._move(gid, 0, "POS_SET"))
            add(menu, t("menu.move_end"), QStyle.SP_ArrowDown,
                lambda: self._move(gid, 0, "POS_END"))

        if state in ("active", "waiting", "paused"):
            add(menu, t("menu.edit_options"), QStyle.SP_FileDialogDetailedView,
                lambda: self.edit_options(gid))
            if info["is_torrent"] and info["file_count"] > 1:
                add(menu, t("menu.select_files"), QStyle.SP_FileDialogListView,
                    lambda: self.select_files(gid))
        menu.addSeparator()

        # ---- Copiar ----
        copy = menu.addMenu(sty.standardIcon(QStyle.SP_FileDialogContentsView), t("menu.copy"))
        add(copy, t("copy.gid"), QStyle.SP_FileIcon, lambda: self._copy(info["gid"], t("copy.gid")))
        add(copy, t("copy.name"), QStyle.SP_FileIcon, lambda: self._copy(info["name"], t("copy.name")))
        add(copy, t("menu.copy_path"), QStyle.SP_DirIcon,
            lambda: self._copy(target, t("copy.path")), bool(target))
        source = self._source_link(info)
        add(copy, t("menu.copy_link"), QStyle.SP_FileLinkIcon,
            lambda: self._copy(source, t("copy.link")), bool(source))
        menu.addSeparator()

        # ---- Eliminar ----
        add(menu, t("menu.remove"), QStyle.SP_DialogCloseButton,
            lambda: self.remove(gid))
        add(menu, t("menu.remove_files"), QStyle.SP_TrashIcon,
            lambda: self.delete_with_files([gid]))
        return menu

    @staticmethod
    def _source_link(info):
        if info["is_torrent"] and info["info_hash"]:
            return f"magnet:?xt=urn:btih:{info['info_hash']}"
        return info["uris"][0] if info["uris"] else ""

    # ------------------------------------------------------------
    # Acciones
    # ------------------------------------------------------------
    def open_default(self, gid):
        """Doble clic: carpeta si es torrent multiarchivo, archivo si no."""
        try:
            st = self.client.tell_status(gid)
            info = parse_download(st, st.get("status", ""))
            target = info["target_path"]
            if target and os.path.exists(target):
                open_path(target)
                self._say(t("status.opening", name=os.path.basename(target)))
            elif os.path.isdir(info["dir"]):
                open_path(info["dir"])
                self._say(t("status.folder_opened", path=info["dir"]))
        except Exception as e:
            self._say(t("status.open_error", error=e))

    def show_details(self, gid):
        try:
            st = self.client.tell_status(gid)
            info = parse_download(st, st.get("status", ""))
            DownloadDetailsDialog(st, info, self.win).exec()
        except Exception as e:
            self._say(t("status.details_error", error=e))

    def pause(self, gid):
        self._try(lambda: self.client.pause(gid), t("status.paused"))

    def resume(self, gid):
        self._try(lambda: self.client.unpause(gid), t("status.resumed"))

    def toggle(self, gid, state):
        if state == "active" or state == "waiting":
            self.pause(gid)
        else:
            self.resume(gid)

    def _move(self, gid, pos, how):
        self._try(lambda: self.client.change_position(gid, pos, how), t("status.queue_updated"))

    def retry(self, gid):
        try:
            self.win.auto_retry.reset(gid)
            self._say(t("status.retrying", gid=self.client.restart(gid)))
        except Exception as e:
            self._say(t("status.retry_error", error=e))

    def show_cover(self, gid, url):
        dlg = QDialog(self.win)
        dlg.setWindowTitle(t("menu.cover"))
        dlg.setMinimumWidth(480)
        layout = QVBoxLayout(dlg)
        preview = CoverPreview()
        layout.addWidget(preview)
        preview.load(url, self.client.media_info(gid) or {})
        dlg.exec()
        preview.cancel()
        dlg.deleteLater()

    def edit_options(self, gid):
        try:
            st = self.client.tell_status(gid)
            current = dict(self.client.get_option(gid) or {})
            current["dir"] = st.get("dir", current.get("dir", ""))
            dlg = ActiveDownloadOptionsDialog(gid, current, "bittorrent" in st, self.win,
                                              external=self.client.is_external(gid))
            if dlg.exec():
                self.client.change_option(gid, dlg.get_options())
                self._say(t("status.opts_updated", gid=gid[:8]))
        except Exception as e:
            self._say(t("status.opts_change_error", error=e))

    def select_files(self, gid):
        try:
            files = self.client.get_files(gid)
            if not files or len(files) <= 1:
                return
            dlg = TorrentFileSelectorDialog(files, self.win)
            if dlg.exec():
                indices = dlg.get_selected_indices()
                if indices:
                    sel = ",".join(str(i) for i in indices)
                    self.client.change_option(gid, {"select-file": sel})
                    self._say(t("status.files_selected", sel=sel))
                else:
                    self._say(t("status.no_files_selected"))
        except Exception as e:
            self._say(t("status.files_error", error=e))

    def remove(self, gid):
        try:
            self._drop(gid)
            self._say(t("status.removed"))
        except Exception as e:
            self._say(t("status.error", error=e))

    def delete_with_files(self, gids):
        """Quita las descargas de la lista y borra sus archivos del disco, previa confirmación."""
        targets = []
        for gid in gids:
            try:
                st = self.client.tell_status(gid)
            except Exception:
                continue        # ya no existe
            targets.append((gid, parse_download(st, st.get("status", ""))))
        if not targets:
            return
        if not self._confirm_delete([info for _gid, info in targets]):
            return
        leftovers, errors = [], []
        for gid, info in targets:
            try:
                leftovers += self._delete_one(gid, info)
            except Exception as e:
                errors.append(f"{info['name']}: {e}")
        if errors or leftovers:
            self._say(t("status.delete_error", error="; ".join(errors + leftovers)))
        else:
            self._say(t("status.deleted", n=len(targets)))

    def _confirm_delete(self, infos):
        paths = [i["target_path"] or i["name"] for i in infos]
        shown = "\n".join(paths[:8]) + ("\n…" if len(paths) > 8 else "")
        r = QMessageBox.warning(
            self.win, t("dlg.remove_title"),
            t("dlg.delete_msg", n=len(infos), list=shown),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return r == QMessageBox.Yes

    def _delete_one(self, gid, info):
        try:
            self.client.remove(gid)
        except Exception:
            pass  # ya estaba detenida
        self.client.wait_stopped(gid)
        folder = None
        if self.client.is_external(gid):
            paths = self.client.job_outputs(gid)
        elif info["errorCode"] == "13":     # "el archivo ya existe": no es de esta descarga
            paths = []
        else:
            paths = info["file_paths"]
            folder = info["target_path"] if info["is_folder"] else None
        delete_download_files(paths, info["dir"], folder=folder)
        left = [p for p in ([folder] if folder else paths) if os.path.exists(p)]
        self.client.remove_result(gid)
        return left

    # ------------------------------------------------------------
    def _drop(self, gid):
        try:
            self.client.remove(gid)
        except Exception:
            pass  # ya estaba detenida
        self.client.remove_result(gid)

    def _copy(self, text, label):
        QApplication.clipboard().setText(text)
        self._say(t("status.copied", label=label))

    def _try(self, fn, ok_msg):
        try:
            fn()
            self._say(ok_msg)
        except Exception as e:
            self._say(t("status.error", error=e))
