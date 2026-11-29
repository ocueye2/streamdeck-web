# Addons

Drop a folder here: `addons/<my_addon>/addon.json` + `main.py`.

`addon.json`:
```json
{"id": "my_addon", "name": "My Addon", "version": "0.1.0",
 "actions": [{"id": "do_thing", "label": "Do thing", "params": {}}]}
```

`main.py` must define:
```python
def handle(action, params, ctx):
    # ctx has ha_url, ha_token, base (server folder)
    return {"ok": True, "message": "..."}
```

Buttons use it as: `{"type": "addon", "addon": "my_addon", "action": "do_thing", "params": {...}}`
Restart the server (or just press — addons are loaded per-press) to pick up new addons.
