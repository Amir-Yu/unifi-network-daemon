"""Wiring only: routes live in routes_ext (generic) and api_compat (/api/*)."""

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles

from app.web import api_compat, routes_ext, routes_ui, security
from app.web.auth import announce_login, password_problem, require_auth
from app.web.templating import make_templates, mount_extension_css


def create_app(host, autostart=True, interval=60):
    @asynccontextmanager
    async def lifespan(app):
        # The fetch loop always runs; rules resume only when autostart.
        host.runner.start_loop()
        if autostart:
            host.runner.resume_rules(interval)
        yield
        host.runner.shutdown()

    # Deny by default: every route needs auth unless auth.PUBLIC_PATHS lists it.
    app = FastAPI(
        title="UniFi Rule Engine",
        lifespan=lifespan,
        dependencies=[Depends(require_auth)],
    )
    security.register(app)

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    app.state.host = host

    mount_extension_css(app, host.registry)  # before /static, which would shadow it
    app.mount(
        "/static",
        StaticFiles(directory=str(Path(__file__).parent / "static")),
        name="static",
    )
    routes_ext.register(app, host, make_templates(host.registry))
    routes_ui.register(app, host)
    api_compat.register(app, host, interval)
    return app


def _build_module_app():
    from app.main import build_host

    problem = password_problem(os.getenv("UI_PASSWORD"))
    if problem:
        raise SystemExit(f"[CRITICAL] {problem}. Refusing to start.")
    announce_login()
    interval = int(os.getenv("CHECK_INTERVAL", "60"))
    return create_app(build_host(os.environ), autostart=True, interval=interval)


# Module-level ASGI app for `uvicorn app.web.app:app`. Built lazily on import;
# requires UNIFI_TOKEN in the environment (build_host exits otherwise).
# Tests import create_app directly and never trigger this.
if os.getenv("UNIFI_TOKEN"):
    app = _build_module_app()
