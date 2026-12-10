"""Persist UI view state (sort, grouping, active tab, pins) on the server."""

from fastapi import Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from app.core.ui_state import UiState
from app.web.auth import require_auth
from app.web.routes_ext import read_body


def register(app, host) -> None:
    ui = UiState(host.state, host.lock)  # each change saves under the host lock

    async def call(fn, *args):
        try:
            return await run_in_threadpool(fn, *args)
        except KeyError:
            raise HTTPException(status_code=404, detail="unknown view") from None
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from None

    @app.put("/ui/view/{view}")
    async def put_view(view: str, request: Request, _=Depends(require_auth)):
        return await call(ui.update_view, view, await read_body(request))

    @app.put("/ui/tab")
    async def put_tab(request: Request, _=Depends(require_auth)):
        tab = (await read_body(request)).get("tab")
        await call(ui.set_active_tab, tab)
        return {"tab": tab}

    @app.post("/ui/pins")
    async def post_pin(request: Request, _=Depends(require_auth)):
        ref = (await read_body(request)).get("ref")
        return {"pinned": await call(ui.toggle_pin, ref)}
