# Addons

Addons are **shell scripts**. Drop a folder here:
`addons/<my_addon>/addon.json` + `run.sh` (make it executable).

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
  default and help text. `type` is `text` (or `password` for settings
  only); a `json` type is just a text field holding JSON.
- `settings` are configured once per addon (Add-ons menu → Settings),
  not per button. Passwords are never echoed back to the browser.

## `run.sh`

```sh
#!/bin/sh
# $1           = action name, e.g. "greet"
# $2, $3, …    = the button's configured arguments, in the order
#                addon.json lists them under `args`
# $ARG_<NAME>  = the same arguments by name, e.g. $ARG_NAME
# $ADDON_ID, $ADDON_ACTION, $ADDON_DIR = identity and folder
# Settings arrive as environment variables, upper-cased by name:
#   $API_KEY for the `api_key` setting above (a setting left empty
#   falls back to the server's own environment variable of that name).
case "$1" in
  greet) echo "Hello, ${ARG_NAME:-$2}!" ;;
  status) uptime ;;
  *) echo "unknown action: $1" >&2; exit 1 ;;
esac
```

## What the script prints goes on the button

Whatever `run.sh` prints on stdout is the button's **result**: it shows
under the button's label (and in the toast) and is saved with the
config, so it stays there until the button is pressed again. A script
that prints a temperature, a song title, or a test summary turns its
button into a little live display.

- Print plain text for the simple case — the first line is the result.
- Or print a JSON object for control:
  `{"ok": true, "message": "…", "result": "…"}` — `message` is the
  toast, `result` is what goes on the button (if `result` is missing,
  `message` is used). `{"ok": false, "error": "…"}` reports a failure.
- Exit non-zero to fail: the last line of stderr is the error shown.
  A crashing script never takes the press down with a server error.

Arguments are passed as separate argv entries, never interpolated into
a shell string, and the script runs with the AppImage's bundled
libraries stripped from its environment (so `/bin/sh` on the host
works normally). It has a 30-second timeout.

Buttons call it as:
`{"type": "addon", "addon": "my_addon", "action": "greet",
  "params": {"name": "Carson"}}`

## Installing from GitHub

Add-ons menu → paste a repo URL (`https://github.com/owner/repo`,
`owner/repo`, or `.../tree/<branch>/<folder>` for an addon in a
subfolder). The repo (or folder) must contain `addon.json` + `run.sh`.
Only install addons from repos you trust — addon code runs on this
server, as the user the server runs as.

## Legacy Python addons

Addons written before the shell switch used `main.py` with
`handle(action, params, ctx)` instead of `run.sh`. They still run if no
`run.sh` is present, but new addons should be shell scripts.
