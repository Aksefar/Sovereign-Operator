from .registry import add, sync, toggle


def change(db, cfg, path, fields):
    sync(db, cfg)
    data = {name: values[0] for name, values in fields.items() if name != "token"}
    if path == "/models/toggle":
        if data.get("enabled") not in ("yes", "no"):
            raise ValueError("Invalid toggle")
        toggle(db, data["id"], data["enabled"] == "yes")
        return
    for name in ("priority", "rpm_limit", "daily_token_limit"):
        data[name] = int(data[name])
    data["strengths"] = [
        s.strip() for s in data.get("strengths", "").split(",") if s.strip()
    ]
    data["enabled"] = data.get("enabled") == "yes"
    add(db, data, web=True)
