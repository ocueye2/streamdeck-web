# Addons

Every command is an addon, and addons are **Python**. Drop a folder here:
`addons/<my_addon>/addon.json` + `main.py`.

## `addon.json`

```json
{"id": "my_addon", "name": "My Addon", "version": "0.1.0",
 "description": "What it does.",
 "actions": [
   {"id": "greet", "label": "Greet someone",
    "args": [{"name": "name", "label": "Name", "type": "text",
              "default": "world", "placeholder": "world"}]},
   {"id": "status", "label": "Show status", "args": []}
 ],
 "settings": [
   {"name": "api_key", "label": "API key", "type": "password",
    "help": "Create one at example.com/settings."}
 ]}
```

- `actions[].args` are the arguments a button configures for that action
  — the editor shows one field per arg, with its label, placeholder,
  default and help text. `type` is `text`, `select` (with `options`),
  `menu` (a picker of the deck's menus), or `json` (a text field holding
  JSON, parsed before `run()` sees it).
- `settings` are configured once per addon (Add-ons menu → Settings),
  not per button. Passwords are never echoed back to the browser.

## `main.py`

```python
def icon(action, args, settings):
    # HTML for the button's icon. Return "" to fall back to the
    # button's emoji icon. Called when a menu renders and after a
    # press, so it can show live state — a temperature, a light's
    # on/off — as the icon itself.
    if action == "greet":
        return f'<div style="font-size:17px;font-weight:800">Hi, {args["name"]}!</div>'
    return '<span style="font-size:32px">👋</span>'

def run(action, args, settings):
    # What happens when the button is pressed. `args` is the button's
    # configured arguments (defaults filled in); `settings` is the
    # addon's saved settings. Return a string, or a dict:
    #   {"ok": True, "message": "...", "result": "..."}
    #   {"ok": False, "error": "..."}
    #   {"navigate": "left"} / {"open_url": "https://..."}
    if action == "greet":
        return f"Hello, {args.get('name', 'world')}!"
    return {"ok": False, "error": f"unknown action: {action}"}
```

`main.py` is re-imported fresh on every press and every icon render, so
editing an addon takes effect without restarting the server. A function
that raises is a failed press (or a missing icon), never a server error.

## What run() returns goes on the button

The return value is the button's **result**: it shows under the
button's label (and in the toast) and is saved with the config, so it
stays there until the button is pressed again. An addon that returns a
temperature, a song title, or a test summary turns its button into a
little live display.

- Return a plain string for the simple case — it is the message and
  the result.
- Or return a dict for control: `{"ok": true, "message": "…",
  "result": "…"}` — `message` is the toast, `result` is what goes on
  the button (if `result` is missing, `message` is used).
  `{"ok": false, "error": "…"}` reports a failure.
  `{"navigate": "left"}` moves to another menu;
  `{"open_url": "https://…"}` opens a URL in a new tab.

Buttons call it as:
`{"type": "addon", "addon": "my_addon", "action": "greet",
  "params": {"name": "Carson"}}`

## Built-in addons

These ship with the app, and they are addons like any other — the core
has no special cases for them:

| addon | what it does |
| --- | --- |
| `command` | runs a shell command on the server device (30s timeout, AppImage library vars stripped) |
| `navigate` | moves to another menu, in a direction |
| `url` | opens a URL in a new tab |
| `tests` | runs the app's pytest suite; the summary goes on the button |
| `homeassistant` | Home Assistant services, scenes, scripts, state; the state icon shows the live value |
| `example_addon` | the template above — copy it to make your own |

## Installing from GitHub

Add-ons menu → paste a repo URL (`https://github.com/owner/repo`,
`owner/repo`, or `.../tree/<branch>/<folder>` for an addon in a
subfolder). The repo (or folder) must contain `addon.json` + `main.py`.
Only install addons from repos you trust — addon code runs on this
server, as the user the server runs as.
