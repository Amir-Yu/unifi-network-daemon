"""The frozen /api/* routes from the README, delegating to Host and extensions.

The Dockerfile healthcheck and outside callers use these, so paths and JSON
shapes stay as they were. The old rule name `iphone_guard` is accepted here,
and only here, for the iPhone Guard extension.
"""

from fastapi import Depends, HTTPException

from app.web.auth import reject_cross_site, require_auth

GUARD, BLOCKED, CLIENTS, RULES, WEB = (
    "iphone-guard",
    "blocked",
    "clients",
    "rules",
    "web-ports",
)
NO_CROSS_SITE = [Depends(reject_cross_site)]
LEGACY_NAMES = {"iphone_guard": GUARD}
TTL = "ttl_days"
ALLOWED = "allowed_iphones"
BLOCKED_KEYS = ("mac", "name", "randomized", "since", "expires")
VERB_OWNER = {"block": BLOCKED, "unblock": BLOCKED, "kick": CLIENTS}


def client_rows(host) -> list[dict]:
    """Snapshot rows plus `services` (Web Ports; none while it is off)."""
    reg = host.registry
    web = reg.get(WEB) if reg.is_enabled(WEB) else None
    return [{**r, "services": web.services(r) if web else []} for r in host.clients()]


def _bad(e):
    return HTTPException(status_code=400, detail=str(e))


def register(app, host, interval) -> None:
    reg, state, runner = host.registry, host.state, host.runner

    def guard(name):
        ext = reg.get(GUARD)
        return ext if ext and LEGACY_NAMES.get(name, name) == GUARD else None

    def yaml_rule(name):
        rules = reg.get(RULES)
        return rules.find(name) if rules else None

    def rule_or_404(name):
        if guard(name) is None and yaml_rule(name) is None:
            raise HTTPException(status_code=404, detail="rule not found")

    def set_ext_value(ext, key, value):
        field = ext.field(key)
        if field is None:
            raise ValueError(f"unknown setting {key!r}")
        value = field.coerce(value)
        host.mutate(lambda: state.set_ext_setting(ext.id, key, value))

    @app.get("/api/clients")
    def api_clients():
        return client_rows(host)

    @app.get("/api/rules")
    def api_rules():
        out = []
        if reg.get(GUARD):
            out.append(
                {"name": GUARD, "kind": "code", "enabled": reg.is_enabled(GUARD)}
            )
        rules = reg.get(RULES)
        out += [
            {"name": r.name, "kind": "yaml", "enabled": state.rule_enabled(r.name)}
            for r in (rules.yaml_rules if rules else [])
        ]
        return out

    @app.patch("/api/rules/{name}", dependencies=NO_CROSS_SITE)
    def api_patch_rule(name: str, body: dict, _=Depends(require_auth)):
        rule_or_404(name)
        on = bool(body.get("enabled"))
        if guard(name):
            host.mutate(lambda: reg.set_enabled(GUARD, on))
        else:
            host.mutate(lambda: state.set_rule_enabled(name, on))
        return {"ok": True}

    @app.put("/api/rules/{name}/params", dependencies=NO_CROSS_SITE)
    def api_put_rule_param(name: str, body: dict, _=Depends(require_auth)):
        rule_or_404(name)
        ext = guard(name)
        if ext is None:  # YAML rules declare no params
            raise _bad(f"unknown setting {body.get('key')!r}")
        try:
            set_ext_value(ext, str(body.get("key")), body.get("value"))
        except ValueError as e:
            raise _bad(e) from None
        return {"ok": True}

    @app.get("/api/log")
    def api_log():
        return state.log[-100:]

    @app.post("/api/action", dependencies=NO_CROSS_SITE)
    def api_action(body: dict, _=Depends(require_auth)):
        verb = body.get("verb")
        ext = reg.get(VERB_OWNER.get(verb, "")) if isinstance(verb, str) else None
        if ext is None:
            return {"ok": False}
        try:
            return {"ok": ext.handle(host, verb, {"mac": body.get("mac")})["ok"]}
        except ValueError as e:
            raise _bad(e) from None

    @app.get("/api/engine/status")
    def api_engine_status():
        return runner.status()

    @app.post("/api/engine/start", dependencies=NO_CROSS_SITE)
    def api_engine_start(_=Depends(require_auth)):
        return {"started": runner.resume_rules(interval), **runner.status()}

    @app.post("/api/engine/stop", dependencies=NO_CROSS_SITE)
    def api_engine_stop(_=Depends(require_auth)):
        runner.pause_rules()
        return runner.status()

    @app.post("/api/engine/restart", dependencies=NO_CROSS_SITE)
    def api_engine_restart(_=Depends(require_auth)):
        runner.pause_rules()
        runner.resume_rules(interval)
        return runner.status()

    @app.get("/api/blocked")
    def api_blocked():
        ext = reg.get(BLOCKED)
        # The frozen shape: blocks in force only, without the annotations.
        rows = [
            {k: r[k] for k in BLOCKED_KEYS} for r in ext.rows(host) if not r["released"]
        ]
        return {"block_ttl_days": ext.ttl_days(state), "blocked": rows}

    @app.put("/api/settings/block_ttl", dependencies=NO_CROSS_SITE)
    def api_put_block_ttl(body: dict, _=Depends(require_auth)):
        ext = reg.get(BLOCKED)
        try:
            set_ext_value(ext, TTL, body.get("days"))
        except ValueError as e:
            raise _bad(e) from None
        return {"ok": True, "block_ttl_days": ext.ttl_days(state)}

    @app.get("/api/allowed")
    def api_get_allowed():
        return {"allowed": state.get_allowed()}

    @app.put("/api/allowed", dependencies=NO_CROSS_SITE)
    def api_put_allowed(body: dict, _=Depends(require_auth)):
        try:
            set_ext_value(reg.get(GUARD), ALLOWED, body.get("macs", []))
        except ValueError as e:
            raise _bad(e) from None
        return {"allowed": state.get_allowed()}
