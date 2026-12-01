#!/bin/sh
# Home Assistant addon (shell script, around curl).
#   $1 = action: service | scene | script | state | test
#   Arguments arrive as $2, $3… in addon.json order AND as $ARG_<NAME>:
#     service: $ARG_DOMAIN $ARG_SERVICE $ARG_ENTITY_ID $ARG_DATA
#     scene/script/state: $ARG_ENTITY_ID
#   Settings arrive as $HA_URL / $HA_TOKEN (from the add-on's settings,
#   or from the server's environment when a setting is empty).
# Prints the result — it shows on the button. Exits non-zero, with the
# reason on stderr, when the call fails.
#
# The `state` action prints just the entity's state value (e.g. "on",
# "21.5"), so a button can show live state at a glance.

command -v curl >/dev/null 2>&1 || {
  echo "curl is not installed on the server device" >&2
  exit 1
}

url="${HA_URL%/}"
token="$HA_TOKEN"
if [ -z "$url" ] || [ -z "$token" ]; then
  echo "Home Assistant not configured — open the Add-ons menu, Home Assistant settings, and add the server URL and a long-lived token (or set HA_URL / HA_TOKEN on the server)" >&2
  exit 1
fi

# _call <METHOD> <PATH> [BODY] — prints the response body on success,
# fails (curl -f) with the HTTP status on stderr otherwise.
tmp="$(mktemp)" || exit 1
trap 'rm -f "$tmp"' EXIT
_call() {
  method="$1"; path="$2"; body="$3"
  if [ -n "$body" ]; then
    curl -sS -f -X "$method" "$url$path" \
      -H "Authorization: Bearer $token" -H "Content-Type: application/json" \
      --data "$body" -o "$tmp" || return $?
  else
    curl -sS -f -X "$method" "$url$path" \
      -H "Authorization: Bearer $token" \
      -o "$tmp" || return $?
  fi
  cat "$tmp"
}

# Reject characters that would break out of the JSON strings we build.
_bad() {
  case "$1" in
    *\"*|*\\*) return 0 ;;
    *) return 1 ;;
  esac
}

action="$1"
domain="${ARG_DOMAIN:-$2}"
service="${ARG_SERVICE:-$3}"
entity_id="${ARG_ENTITY_ID:-$4}"
data="${ARG_DATA}"

# $2… positions depend on the action, so prefer the named $ARG_* values
# above; for scene/script/state the entity id is the first argument.
case "$action" in
  scene|script|state) entity_id="${ARG_ENTITY_ID:-$2}" ;;
esac

case "$action" in
  service)
    [ -n "$domain" ] || domain="light"
    [ -n "$service" ] || service="toggle"
    _bad "$domain" || _bad "$service" || _bad "$entity_id" && {
      echo "domain, service and entity_id must be plain identifiers" >&2
      exit 1
    }
    if [ -n "$data" ]; then
      # $data must be a JSON object; splice in entity_id if given.
      trimmed="$(printf '%s' "$data" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
      case "$trimmed" in
        '{'*) ;;
        *) echo "service data must be a JSON object" >&2; exit 1 ;;
      esac
      inner="${trimmed#\{}"; inner="${inner%\}}"
      inner="$(printf '%s' "$inner" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
      if [ -n "$entity_id" ]; then
        [ -n "$inner" ] && body="{\"entity_id\": \"$entity_id\", $inner}" \
                       || body="{\"entity_id\": \"$entity_id\"}"
      else
        body="{$inner}"
      fi
    else
      [ -n "$entity_id" ] && body="{\"entity_id\": \"$entity_id\"}" || body="{}"
    fi
    _call POST "/api/services/$domain/$service" "$body" >/dev/null || exit $?
    if [ -n "$entity_id" ]; then echo "$domain/$service $entity_id";
    else echo "$domain/$service"; fi
    ;;
  scene)
    _bad "$entity_id" && { echo "entity_id must be a plain identifier" >&2; exit 1; }
    _call POST "/api/services/scene/turn_on" "{\"entity_id\": \"$entity_id\"}" >/dev/null || exit $?
    echo "scene $entity_id"
    ;;
  script)
    _bad "$entity_id" && { echo "entity_id must be a plain identifier" >&2; exit 1; }
    _call POST "/api/services/script/turn_on" "{\"entity_id\": \"$entity_id\"}" >/dev/null || exit $?
    echo "script $entity_id"
    ;;
  state)
    if [ -n "$entity_id" ]; then
      _bad "$entity_id" && { echo "entity_id must be a plain identifier" >&2; exit 1; }
      resp="$(_call GET "/api/states/$entity_id")" || exit $?
    else
      resp="$(_call GET "/api/states")" || exit $?
    fi
    # Print just the state value when the response has one, so the
    # button shows e.g. "on" instead of a wall of JSON.
    state="$(printf '%s' "$resp" | grep -o '"state": *"[^"]*"' | head -n 1 | sed -e 's/^"state": *"//' -e 's/"$//')"
    if [ -n "$state" ]; then echo "$state"; else printf '%s\n' "$resp"; fi
    ;;
  test)
    _call GET "/api/" >/dev/null || exit $?
    echo "Connected to Home Assistant"
    ;;
  *)
    echo "unknown action: $action" >&2
    exit 1
    ;;
esac
