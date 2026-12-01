#!/bin/sh
# Example shell addon.
#   $1       = action name (e.g. "hello", "greet")
#   $2, $3…  = the button's configured arguments, in the order addon.json
#              lists them under `args`
#   $ARG_<NAME> = the same arguments by name (e.g. $ARG_NAME)
#   $ADDON_ID, $ADDON_ACTION, $ADDON_DIR = where/who this is
# Print the result — it shows on the button (and in the toast).
# Exit non-zero, with the reason on stderr, to report a failure.
# Or print a JSON object: {"ok": true, "message": "…", "result": "…"}.
case "$1" in
  hello)
    echo "Hello from the example addon!"
    ;;
  greet)
    name="${ARG_NAME:-$2}"
    [ -n "$name" ] || name="world"
    echo "Hello, $name!"
    ;;
  *)
    echo "unknown action: $1" >&2
    exit 1
    ;;
esac
