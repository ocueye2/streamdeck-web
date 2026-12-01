#!/usr/bin/env python3
"""Desktop manager window for StreamDeck Web.

When the server runs on a real computer (AppImage, or `python3 app.py`
with a display), this opens a small window on that computer to manage it:
see whether the server is running, open the web UI, stop / start /
restart it, and quit. The window is the server's lifetime — closing it
stops the server.

Headless runs (Docker, servers, CI) never touch this: the GUI only starts
when a display is available, or with `--gui`. Use `--no-gui` to force the
plain console server even on a desktop.
"""
import logging
import os
import queue
import socket
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

# ---------------------------------------------------------------------------
# environment helpers (no tkinter needed — unit-testable headlessly)
# ---------------------------------------------------------------------------

def display_available():
    """True when a desktop window can be opened on this machine."""
    if sys.platform in ("win32", "darwin"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


# The frozen AppImage runs with LD_LIBRARY_PATH pointing at the
# PyInstaller temp dir, whose bundled readline 8.1 breaks any /bin/sh
# child (e.g. xdg-open, a shell script) on machines where bash links the
# newer system readline. Drop those vars for spawned programs. (The
# `command` addon does the same for the shells it spawns.)
_CHILD_ENV_DROP = ("LD_LIBRARY_PATH", "LD_PRELOAD")

def _child_env():
    env = dict(os.environ)
    for var in _CHILD_ENV_DROP:
        env.pop(var, None)
    return env


def lan_ip():
    """Best local network address for other devices to reach this computer."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))  # no traffic sent, just picks the route
            return s.getsockname()[0]
        finally:
            s.close()
    except Exception:
        return "127.0.0.1"


def server_urls(host, port):
    """URLs worth showing for a server bound to `host`."""
    if host in ("0.0.0.0", "::"):
        urls = [f"http://127.0.0.1:{port}"]
        lan = lan_ip()
        if lan != "127.0.0.1":
            urls.append(f"http://{lan}:{port}")
        return urls
    return [f"http://{host}:{port}"]


# ---------------------------------------------------------------------------
# server controller — Flask (Werkzeug) in a thread, so it can be stopped
# ---------------------------------------------------------------------------

class ServerController:
    """Owns one Flask server instance. Start/stop/restart from any thread."""

    def __init__(self, flask_app, host, port):
        self.flask_app = flask_app
        self.host = host
        self.port = port
        self._server = None
        self._thread = None
        self._lock = threading.Lock()
        self.last_error = ""

    @property
    def is_running(self):
        return self._server is not None

    @property
    def url(self):
        return server_urls(self.host, self.port)[-1]

    def start(self):
        """Start serving. Returns True, or False with last_error set."""
        with self._lock:
            if self._server is not None:
                return True
            try:
                from werkzeug.serving import make_server
                self._server = make_server(
                    self.host, self.port, self.flask_app, threaded=True)
                self._thread = threading.Thread(
                    target=self._server.serve_forever, daemon=True)
                self._thread.start()
            except BaseException as e:
                # Werkzeug exits (SystemExit) rather than raising when the
                # port is already in use — treat that as a start failure.
                self.last_error = str(e) or "could not start server"
                self._server = None
                self._thread = None
                return False
            self.last_error = ""
            return True

    def stop(self):
        with self._lock:
            if self._server is None:
                return
            server, thread = self._server, self._thread
            self._server = None
            self._thread = None
        try:
            server.shutdown()
        except Exception:
            pass
        if thread is not None:
            thread.join(timeout=5)
        try:
            server.server_close()
        except Exception:
            pass

    def restart(self):
        self.stop()
        return self.start()


# ---------------------------------------------------------------------------
# log capture — server log lines land in a queue the window drains
# ---------------------------------------------------------------------------

class _QueueLogHandler(logging.Handler):
    def __init__(self, q):
        super().__init__()
        self._q = q

    def emit(self, record):
        try:
            self._q.put_nowait(self.format(record))
        except Exception:
            pass


# ---------------------------------------------------------------------------
# the window (tkinter — only imported when a window is actually opened)
# ---------------------------------------------------------------------------

def run_manager(flask_app, host, port, data_dir, info_fn):
    """Open the manager window and run the server under it. Blocks until
    the window is closed (or Quit is pressed), then stops the server."""
    import tkinter as tk
    from tkinter import scrolledtext

    log_q = queue.Queue()
    handler = _QueueLogHandler(log_q)
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
    for name in ("werkzeug", "streamdeck-web"):
        logger = logging.getLogger(name)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    mgr_log = logging.getLogger("streamdeck-web")

    controller = ServerController(flask_app, host, port)

    root = tk.Tk()
    _ver = ""
    try:
        _ver = (info_fn() or {}).get("version", "")
    except Exception:
        pass
    root.title(f"StreamDeck Web v{_ver}" if _ver else "StreamDeck Web")
    root.geometry("520x430")
    root.minsize(460, 380)

    # --- status ------------------------------------------------------------
    status_var = tk.StringVar(value="Starting…")
    url_var = tk.StringVar(value="")
    info_var = tk.StringVar(value="")
    message_var = tk.StringVar(value="")

    top = tk.Frame(root, padx=12, pady=10)
    top.pack(fill="x")
    tk.Label(top, text="StreamDeck Web", font=("TkDefaultFont", 15, "bold")).pack(anchor="w")
    status_label = tk.Label(top, textvariable=status_var, font=("TkDefaultFont", 11))
    status_label.pack(anchor="w", pady=(4, 0))
    tk.Label(top, textvariable=url_var, font=("TkDefaultFont", 10),
             fg="#1a73e8").pack(anchor="w")
    tk.Label(top, textvariable=info_var, font=("TkDefaultFont", 10),
             fg="#555555").pack(anchor="w")

    # --- controls ----------------------------------------------------------
    btns = tk.Frame(root, padx=12)
    btns.pack(fill="x")

    def refresh_status():
        if controller.is_running:
            status_var.set("● Running")
            status_label.config(fg="#188038")
            url_var.set(controller.url + "  — open this from your tablet or phone")
            toggle_btn.config(text="Stop server")
        else:
            status_var.set("● Stopped")
            status_label.config(fg="#c5221f")
            url_var.set(f"http://127.0.0.1:{controller.port}  (not serving)")
            toggle_btn.config(text="Start server")
        try:
            info = info_fn() or {}
            ver = f"v{info['version']} · " if info.get("version") else ""
            info_var.set(f"{ver}{info.get('menus', '?')} menus · "
                         f"{info.get('addons', '?')} addons · "
                         f"data: {data_dir}")
        except Exception:
            info_var.set(f"data: {data_dir}")

    def on_toggle():
        if controller.is_running:
            controller.stop()
            mgr_log.info("Server stopped.")
            message_var.set("Server stopped.")
        else:
            try:
                controller.port = int(port_var.get())
            except ValueError:
                message_var.set("Port must be a number.")
                return
            if controller.start():
                mgr_log.info("Server started on %s.", controller.url)
                message_var.set(f"Server started on {controller.url}")
            else:
                message_var.set(f"Could not start: {controller.last_error}")
        refresh_status()

    def on_restart():
        try:
            controller.port = int(port_var.get())
        except ValueError:
            message_var.set("Port must be a number.")
            return
        if controller.restart():
            mgr_log.info("Server restarted on %s.", controller.url)
            message_var.set(f"Server restarted on {controller.url}")
        else:
            message_var.set(f"Could not restart: {controller.last_error}")
        refresh_status()

    def on_open():
        webbrowser.open(controller.url)

    def on_copy():
        root.clipboard_clear()
        root.clipboard_append(controller.url)
        message_var.set("URL copied to clipboard.")

    def on_data_folder():
        path = str(data_dir)
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", path], env=_child_env())
            elif sys.platform == "win32":
                subprocess.Popen(["explorer", path], env=_child_env())
            else:
                subprocess.Popen(["xdg-open", path], env=_child_env())
        except Exception as e:
            message_var.set(f"Could not open folder: {e}")

    def on_quit():
        controller.stop()
        root.destroy()

    port_frame = tk.Frame(btns)
    port_frame.pack(fill="x", pady=(2, 6))
    tk.Label(port_frame, text="Port:").pack(side="left")
    port_var = tk.StringVar(value=str(port))
    tk.Entry(port_frame, textvariable=port_var, width=8).pack(side="left", padx=(4, 0))
    tk.Label(port_frame, text="(applies on Start / Restart)",
             fg="#555555").pack(side="left", padx=(6, 0))

    row1 = tk.Frame(btns)
    row1.pack(fill="x", pady=2)
    toggle_btn = tk.Button(row1, text="Stop server", width=14, command=on_toggle)
    toggle_btn.pack(side="left", padx=(0, 6))
    tk.Button(row1, text="Restart", width=10, command=on_restart).pack(side="left", padx=6)
    tk.Button(row1, text="Open web UI", width=14, command=on_open).pack(side="left", padx=6)

    row2 = tk.Frame(btns)
    row2.pack(fill="x", pady=2)
    tk.Button(row2, text="Copy URL", width=10, command=on_copy).pack(side="left", padx=(0, 6))
    tk.Button(row2, text="Open data folder", command=on_data_folder).pack(side="left", padx=6)
    tk.Button(row2, text="Quit — stop server and exit", command=on_quit).pack(side="left", padx=6)

    tk.Label(root, textvariable=message_var, fg="#555555").pack(
        anchor="w", padx=12, pady=(6, 0))

    # --- log ---------------------------------------------------------------
    tk.Label(root, text="Server log", anchor="w").pack(
        anchor="w", padx=12, pady=(8, 0))
    log_box = scrolledtext.ScrolledText(root, height=10, state="disabled",
                                        font=("TkFixedFont", 9))
    log_box.pack(fill="both", expand=True, padx=12, pady=(2, 10))

    def drain_log():
        lines = []
        try:
            while True:
                lines.append(log_q.get_nowait())
        except queue.Empty:
            pass
        if lines:
            log_box.config(state="normal")
            log_box.insert("end", "\n".join(lines) + "\n")
            log_box.see("end")
            # keep the widget from growing forever
            n = int(log_box.index("end-1c").split(".")[0])
            if n > 500:
                log_box.delete("1.0", f"{n - 500}.0")
            log_box.config(state="disabled")
        root.after(200, drain_log)

    root.protocol("WM_DELETE_WINDOW", on_quit)

    # --- start -------------------------------------------------------------
    if controller.start():
        mgr_log.info("Server started on %s.", controller.url)
        message_var.set("Server running — close this window to stop it.")
    else:
        message_var.set(f"Could not start: {controller.last_error}")
    refresh_status()
    drain_log()
    root.mainloop()
    controller.stop()
