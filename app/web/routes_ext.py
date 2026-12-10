"""Registry-driven routes: adding an extension adds no route code.

Commands and settings accept a JSON object or htmx's default form encoding,
so tab templates can post plain `hx-vals` without a JSON extension.
"""

import hashlib
from html import escape
from urllib.parse import quote

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.concurrency import run_in_threadpool

from app.extensions.base import Field, UnknownCommand
from app.core.ui_state import UiState
from app.web.activity import activity_rows
from app.web.auth import reject_cross_site, require_auth
from app.web.labels import duration

_ENABLED = Field("enabled", "bool", "Enabled")


async def read_body(request: Request) -> dict:
    """The request body as a dict, from JSON or form fields."""
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            data = await request.json()
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid JSON") from None
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="expected a JSON object")
        return data
    reject_cross_site(request)
    form = await request.form()
    return {
        key: values[0] if len(values) == 1 else values
        for key in form.keys()
        for values in [form.getlist(key)]
    }


def _inline_error(message: str, status: int) -> HTMLResponse:
    """An opted-in htmx form shows a failure in place: escaped text swapped into
    the form's own target, and X-Cmd-Failed tells the page not to reload."""
    return HTMLResponse(
        escape(message),
        status_code=status,
        headers={"HX-Reswap": "innerHTML", "X-Cmd-Failed": "1"},
    )


def register(app, host, templates) -> None:
    reg = host.registry

    def enabled_ext(ext_id):
        ext = reg.get(ext_id)
        if ext is None or not reg.is_enabled(ext_id):
            raise HTTPException(status_code=404, detail=f"no extension {ext_id!r}")
        return ext

    def pinned_tabs(refs):
        """Tab-bar entries for pins whose extension is on and still has the item.
        Skipped pins stay in state, so they return with their extension."""
        out = []
        for ref in refs:
            ext_id, _, key = ref.partition("/")
            ext = reg.get(ext_id)
            label = ext and reg.is_enabled(ext_id) and ext.pin_label(host, key)
            if label:
                out.append(
                    {
                        "id": "pin-" + hashlib.sha1(ref.encode()).hexdigest()[:10],
                        "label": label,
                        "src": f"/x/{ext_id}/tab?rule={quote(key, safe='')}",
                    }
                )
        return out

    def page(request, name, ctx):
        return templates.TemplateResponse(request, name, {**ctx, "host": host})

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request, _=Depends(require_auth)):
        tabs = [e for e in reg.enabled() if e.tab_template]
        ui = UiState(host.state)
        pins = pinned_tabs(ui.pins())
        ctx = {"tabs": tabs, "pins": pins, "active_tab": ui.active_tab()}
        return page(request, "dashboard.html", ctx)

    @app.get("/x/{ext_id}/tab", response_class=HTMLResponse)
    def ext_tab(ext_id: str, request: Request, _=Depends(require_auth)):
        ext = enabled_ext(ext_id)
        if not ext.tab_template:
            raise HTTPException(status_code=404, detail=f"{ext_id} has no tab")
        ctx = ext.tab_context(host, dict(request.query_params))
        values = {f.key: ext.setting(host.state, f.key) for f in ext.settings}
        return page(request, ext.tab_template, {**ctx, "ext": ext, "values": values})

    @app.post("/x/{ext_id}/cmd/{command}")
    async def ext_cmd(
        ext_id: str, command: str, request: Request, _=Depends(require_auth)
    ):
        ext = enabled_ext(ext_id)
        payload = await read_body(request)
        # Only a form that sets X-Inline-Error has an error slot to swap into;
        # every other control (hx-swap="none", target = itself) gets plain JSON.
        htmx = bool(
            request.headers.get("HX-Request") and request.headers.get("X-Inline-Error")
        )
        try:
            result = await run_in_threadpool(ext.handle, host, command, payload)
        except UnknownCommand as e:
            raise HTTPException(status_code=404, detail=str(e)) from None
        except ValueError as e:
            if htmx:
                # Same in-place error as a failed write; the page's
                # htmx:beforeSwap hook lets this 400 swap in.
                return _inline_error(str(e), 400)
            raise HTTPException(status_code=400, detail=str(e)) from None
        failed = isinstance(result, dict) and result.get("ok") is False
        if failed and result.get("error") and htmx:
            return _inline_error(str(result["error"]), 200)
        return result

    @app.put("/x/{ext_id}/settings")
    async def ext_setting(ext_id: str, request: Request, _=Depends(require_auth)):
        ext = enabled_ext(ext_id)
        body = await read_body(request)
        field = ext.field(str(body.get("key")))
        if field is None:
            raise HTTPException(status_code=404, detail="unknown setting")
        try:
            value = field.coerce(body.get("value"))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
        await run_in_threadpool(
            host.mutate, lambda: host.state.set_ext_setting(ext.id, field.key, value)
        )
        return {"key": field.key, "value": value}

    @app.put("/ext/{ext_id}/enabled")
    async def ext_enabled(ext_id: str, request: Request, _=Depends(require_auth)):
        if reg.get(ext_id) is None:
            raise HTTPException(status_code=404, detail=f"no extension {ext_id!r}")
        body = await read_body(request)
        try:
            on = _ENABLED.coerce(body.get("enabled"))
            await run_in_threadpool(host.mutate, lambda: reg.set_enabled(ext_id, on))
        except ValueError as e:  # includes "core, cannot be turned off"
            raise HTTPException(status_code=400, detail=str(e)) from None
        # The tab bar depends on this switch: have htmx reload the page.
        headers = {"HX-Refresh": "true"} if request.headers.get("HX-Request") else None
        return JSONResponse({"id": ext_id, "enabled": on}, headers=headers)

    # --- global tabs (not extensions) -------------------------------------

    @app.get("/partials/activity", response_class=HTMLResponse)
    def activity(request: Request, _=Depends(require_auth)):
        view = UiState(host.state).view("activity")
        names = lambda i: reg.get(i).name if reg.get(i) else ""
        entries = activity_rows(
            host.state.log, host.snapshot.rows(), host.state.device_names, view, names
        )
        ctx = {"entries": entries, "view": view, "extensions": reg.all()}
        return page(request, "partials/activity.html", ctx)

    @app.get("/partials/settings", response_class=HTMLResponse)
    def settings(request: Request, _=Depends(require_auth)):
        snap = host.snapshot
        return page(
            request,
            "partials/settings.html",
            {
                "status": host.runner.status(),
                "extensions": reg.all(),
                "enabled_ids": {e.id for e in reg.enabled()},
                "ctl": snap.status(),
                "retry_in": duration(snap.next_delay(host.runner.interval)),
            },
        )
