"""Run a shell command on the server device.

The command runs with the AppImage's bundled libraries stripped from
its environment (so /bin/sh on the host works normally) and a 30-second
timeout. Its first line of output goes on the button.
"""
import os
import subprocess


def icon(action, args, settings):
    return ('<span style="font-family:ui-monospace,Menlo,monospace;'
            'font-size:30px;font-weight:800">&gt;_</span>')


def run(action, args, settings):
    if action != "run":
        return {"ok": False, "error": f"unknown action: {action}"}
    cmd = (args.get("command") or "").strip()
    if not cmd:
        return {"ok": False, "error": "empty command"}
    # Strip the AppImage/PyInstaller library vars, as the server does for
    # its own children — a bundled libreadline would break /bin/sh.
    env = {k: v for k, v in os.environ.items()
           if k not in ("LD_LIBRARY_PATH", "LD_PRELOAD")}
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                           timeout=30, env=env)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "command timed out after 30s"}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    result = {"ok": p.returncode == 0, "returncode": p.returncode,
              "stdout": (p.stdout or "")[-2000:], "stderr": (p.stderr or "")[-2000:]}
    if p.returncode != 0:
        detail = ((p.stderr or "").strip().splitlines() or [""])[-1]
        result["error"] = (f"command exited with code {p.returncode}" +
                           (f": {detail}" if detail else ""))
    return result
