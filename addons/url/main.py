"""Open a URL in a new tab."""


def icon(action, args, settings):
    return '<span style="font-size:32px">🔗</span>'


def run(action, args, settings):
    if action != "open":
        return {"ok": False, "error": f"unknown action: {action}"}
    url = (args.get("url") or "").strip()
    if not url:
        return {"ok": False, "error": "empty URL"}
    return {"ok": True, "open_url": url}
