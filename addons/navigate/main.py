"""Go to another menu, in a direction."""


def icon(action, args, settings):
    arrows = {"up": "↑", "down": "↓", "left": "←", "right": "→"}
    arrow = arrows.get((args.get("direction") or "right").strip(), "→")
    return f'<span style="font-size:34px">{arrow}</span>'


def run(action, args, settings):
    if action != "go":
        return {"ok": False, "error": f"unknown action: {action}"}
    direction = (args.get("direction") or "").strip()
    if direction not in ("up", "down", "left", "right"):
        return {"ok": False, "error": f"unknown direction: {direction}"}
    return {"ok": True, "navigate": direction}
