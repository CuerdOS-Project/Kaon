import os

from PySide6.QtCore import QTimer

from resources.i18n import t
from resources.utils import fmt_speed, fmt_stats


class CommandProcessor:
    def __init__(self, window):
        self.win = window

    def out(self, text):
        self.win.append_cmd_output(text)

    @property
    def client(self):
        return self.win.client

    def run(self, cmd_line):
        cmd_line = cmd_line.strip()
        if not cmd_line:
            return
        self.out(f"kaon> {cmd_line}")
        parts = cmd_line.split()
        cmd, args = parts[0].lower(), parts[1:]
        handler = getattr(self, f"cmd_{cmd}", None)
        if handler is None:
            self.out(t("console.unknown", cmd=cmd))
            return
        try:
            handler(args)
        except Exception as e:
            self.out(f"ERROR: {e}")

    # ---------- comandos ----------
    def cmd_help(self, args):
        self.out(t("console.help"))

    def cmd_add(self, args):
        if not args:
            self.out(t("usage.add"))
            return
        opts = self.win.default_options()
        url, i = None, 0
        while i < len(args):
            if args[i] == "--dir" and i + 1 < len(args):
                opts["dir"] = args[i + 1]
                i += 2
            else:
                url = args[i] if url is None else url
                i += 1
        if not url:
            self.out(t("console.missing_url"))
            return
        self.out(t("console.ok_gid", gid=self.client.add_uri([url], opts)))

    def cmd_torrent(self, args):
        if not args:
            self.out(t("usage.torrent"))
            return
        path = " ".join(args)
        if not os.path.isfile(path):
            self.out(t("console.no_exist", path=path))
            return
        gid = self.client.add_torrent(path, self.win.default_options())
        self.out(t("console.ok_gid", gid=gid))
        QTimer.singleShot(1500, lambda: self.win.actions.select_files(gid))

    def cmd_files(self, args):
        if not args:
            self.out(t("usage.files"))
            return
        self.win.actions.select_files(args[0])

    def cmd_details(self, args):
        if not args:
            self.out(t("usage.details"))
            return
        self.win.actions.show_details(args[0])

    def cmd_open(self, args):
        if not args:
            self.out(t("usage.open"))
            return
        self.win.actions.open_default(args[0])

    def cmd_pause(self, args):
        if not args:
            self.out(t("usage.pause"))
            return
        if args[0] == "all":
            self.client.pause_all()
            self.out(t("console.all_paused"))
        else:
            self.client.pause(args[0])
            self.out(t("console.paused", gid=args[0]))

    def cmd_resume(self, args):
        if not args:
            self.out(t("usage.resume"))
            return
        if args[0] == "all":
            self.client.unpause_all()
            self.out(t("console.all_resumed"))
        else:
            self.client.unpause(args[0])
            self.out(t("console.resumed", gid=args[0]))

    def cmd_remove(self, args):
        if not args:
            self.out(t("usage.remove"))
            return
        self.win.actions.remove(args[0])
        self.out(t("console.removed", gid=args[0]))

    def cmd_options(self, args):
        if not args:
            self.out(t("usage.options"))
            return
        self.win.actions.edit_options(args[0])

    def cmd_list(self, args):
        active = self.client.tell_active()
        waiting = self.client.tell_waiting(0, 50)
        stopped = self.client.tell_stopped(0, 20)
        self.out(t("console.list_header", a=len(active), w=len(waiting), s=len(stopped)))
        for d in active:
            total = int(d.get("totalLength", 0))
            comp = int(d.get("completedLength", 0))
            pct = (comp / total * 100) if total else 0
            self.out(f"  [active] {d.get('gid','')}  {pct:5.1f}%  "
                     f"{fmt_speed(int(d.get('downloadSpeed', 0)))}")
        for d in waiting:
            self.out(f"  [wait]   {d.get('gid','')}")
        for d in stopped[:10]:
            self.out(f"  [stop]   {d.get('gid','')}  err={d.get('errorCode','0')}")

    def cmd_stats(self, args):
        gs = self.client.get_global_stat()
        self.out(fmt_stats(gs))

    def cmd_limit(self, args):
        if not args:
            self.out(t("usage.limit"))
            return
        self.win.speed_global.setText(args[0])
        self.win.apply_global_options()
        self.out(t("console.limit_set", v=args[0]))

    def cmd_uplimit(self, args):
        if not args:
            self.out(t("usage.uplimit"))
            return
        self.win.speed_up_global.setText(args[0])
        self.win.apply_global_options()
        self.out(t("console.uplimit_set", v=args[0]))

    def cmd_dir(self, args):
        if not args:
            self.out(t("usage.dir"))
            return
        path = " ".join(args)
        self.win.dir_edit.setText(path)
        self.win.apply_global_options()
        self.out(t("console.dir_set", path=path))

    def cmd_clear(self, args):
        self.win.clear_stopped()
        self.out(t("console.cleared"))

    def cmd_clearout(self, args):
        self.win.cmd_output.clear()

    def cmd_quit(self, args):
        self.win.close()

    cmd_exit = cmd_quit
