"""Example addon — copy this folder to make your own.

main.py defines two functions, both called with (action, args, settings):
  icon(action, args, settings) -> HTML for the button's icon
  run(action, args, settings)  -> what happens when the button is pressed

`args` is the button's configured arguments (defaults filled in, `json`
args parsed); `settings` is the addon's saved settings. run() returns a
string (shown on the button and in the toast) or a dict:
  {"ok": True, "message": "...", "result": "..."}
  {"ok": False, "error": "..."}
  {"navigate": "left"} / {"open_url": "https://..."}
icon() returns an HTML string, or "" to fall back to the button's emoji.
"""


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def icon(action, args, settings):
    if action == "greet":
        name = (args.get("name") or "world").strip() or "world"
        return ('<div style="font-size:17px;font-weight:800;'
                f'text-align:center;line-height:1.2">Hi,<br>{_esc(name)}!</div>')
    if action == "hello":
        return '<span style="font-size:34px">👋</span>'
    return ""


def run(action, args, settings):
    if action == "hello":
        return "Hello from the example addon!"
    if action == "greet":
        name = (args.get("name") or "world").strip() or "world"
        return f"Hello, {name}!"
    return {"ok": False, "error": f"unknown action: {action}"}
