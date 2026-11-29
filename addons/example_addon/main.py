"""Example addon. Every addon needs handle(action, params, ctx) -> dict."""
def handle(action, params, ctx):
    if action == "hello":
        return {"ok": True, "message": "Hello from the example addon!"}
    return {"ok": False, "error": f"unknown action: {action}"}
