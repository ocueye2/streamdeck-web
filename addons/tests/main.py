"""Run the app's pytest suite as a button action.

The app root is three levels up from this file in a source checkout
(<app>/addons/tests/main.py). In a frozen build the addons live in the
data dir, where tests/ is not bundled — then there is nothing to run.
"""
import os
import subprocess
import sys
from pathlib import Path


def _base():
    return Path(__file__).resolve().parent.parent.parent


def icon(action, args, settings):
    return '<span style="font-size:32px">🧪</span>'


def run(action, args, settings):
    if action != "run":
        return {"ok": False, "error": f"unknown action: {action}"}
    base = _base()
    if not (base / "tests").exists():
        return {"ok": False,
                "error": "tests are not included in this build — run from source"}
    path = (args.get("path") or "tests").strip() or "tests"
    try:
        target = (base / path).resolve()
        base_resolved = base.resolve()
        if base_resolved not in target.parents and target != base_resolved:
            return {"ok": False,
                    "error": f"test path {path!r} is outside the app folder"}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    if not target.exists():
        return {"ok": False, "error": f"test path {path!r} does not exist"}
    env = {k: v for k, v in os.environ.items()
           if k not in ("LD_LIBRARY_PATH", "LD_PRELOAD")}
    try:
        p = subprocess.run([sys.executable, "-m", "pytest", str(target), "-q"],
                           cwd=str(base), capture_output=True, text=True,
                           timeout=120, env=env)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "tests timed out after 120s"}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    out = (p.stdout or "") + (p.stderr or "")
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    summary = lines[-1] if lines else "no test output"
    result = {"ok": p.returncode == 0, "returncode": p.returncode,
              "message": summary, "result": summary,
              "stdout": (p.stdout or "")[-2000:], "stderr": (p.stderr or "")[-2000:]}
    if p.returncode != 0:
        result["error"] = f"tests failed: {summary}"
    return result
