"""Final-review polish: migration case, lock-guarded reads of state.blocked,
released-table headers, and the rename length cap."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.state_migrate import migrate
from app.web.app import create_app
from tests.web_host import auth, build_host

X = "aa:bb:cc:00:00:01"
Y = "aa:bb:cc:00:00:02"


# --- M1: migrated allowed_iphones are lowercase --------------------------------


def test_migrated_rule_params_allowed_iphones_are_lowercased():
    out = migrate(
        {"rule_params": {"iphone_guard": {"allowed_iphones": ["AA:BB", "cc:DD"]}}}
    )
    settings = out["extensions"]["iphone-guard"]["settings"]
    assert settings["allowed_iphones"] == ["aa:bb", "cc:dd"]


# --- M2: web reads copy state.blocked under host.lock -------------------------


class LockedOnly(dict):
    """A dict that fails any iteration made without the host lock held."""

    def __init__(self, lock, data):
        super().__init__(data)
        self.lock = lock

    def _check(self):
        assert self.lock.locked(), "state.blocked iterated without host.lock"

    def items(self):
        self._check()
        return super().items()

    def __iter__(self):
        self._check()
        return super().__iter__()

    def keys(self):
        self._check()
        return super().keys()

    def values(self):
        self._check()
        return super().values()


@pytest.fixture
def host(tmp_path):
    h = build_host(tmp_path)
    h.state.mark_blocked(X, "iphone-guard")
    h.state.mark_blocked(Y, "manual")
    h.state.mark_released(Y)
    h.state.blocked = LockedOnly(h.lock, h.state.blocked)
    return h


def test_blocked_status_line_reads_under_the_lock(host):
    ext = host.registry.get("blocked")
    assert ext.status_line(host) == "1 blocked"
    assert not host.lock.locked()


def test_blocked_tab_context_reads_under_the_lock(host):
    ext = host.registry.get("blocked")
    ctx = ext.tab_context(host, {})
    assert [r["mac"] for r in ctx["blocked"]] == [X]
    assert [r["mac"] for r in ctx["released"]] == [Y]
    assert not host.lock.locked()


def test_blocked_rows_read_under_the_lock(host):
    rows = host.registry.get("blocked").rows(host)
    assert sorted(r["mac"] for r in rows) == [X, Y]


# --- M8: Title Case headers ----------------------------------------------------


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    h = build_host(tmp_path)
    h.state.mark_blocked(Y, "manual")
    h.state.mark_released(Y)
    c = TestClient(create_app(h, autostart=False))
    c.headers.update(auth())
    c.host = h
    return c


def test_blocked_headers_are_title_case(client):
    body = client.get("/x/blocked/tab").text
    heads = "<th>Device</th><th>MAC</th><th>Blocked By</th><th>Since</th>"
    assert heads in body
    from app.extensions.blocked.listing import COLUMNS

    assert [c.label for c in COLUMNS if c.key == "by"] == ["Blocked By"]


# --- T13: rename length cap ----------------------------------------------------


def test_rename_longer_than_64_is_400(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    h = build_host(tmp_path, rows=[{"mac": X, "_id": "u1", "hostname": "h"}])
    h.client.rename.return_value = True
    c = TestClient(create_app(h, autostart=False))
    c.headers.update(auth())
    r = c.post("/x/clients/cmd/rename", json={"mac": X, "name": "n" * 65})
    assert r.status_code == 400 and "64" in r.json()["detail"]
    h.client.rename.assert_not_called()
    r = c.post("/x/clients/cmd/rename", json={"mac": X, "name": "n" * 64})
    assert r.status_code == 200
    h.client.rename.assert_called_once_with("u1", "n" * 64)


# --- M5/M6: dashboard.js (no JS runtime in tests: checked as text) ------------

JS = Path(__file__).parent.parent / "app" / "web" / "static" / "dashboard.js"


def _is_editing_body() -> str:
    js = JS.read_text()
    start = js.index("window.isEditing")
    return js[start : js.index("};", start)]


def test_is_editing_counts_only_text_like_fields():
    body = _is_editing_body()
    assert ".rename-form:not([hidden])" in body  # the open-form check stays
    assert '"TEXTAREA"' in body and "SELECT" not in body
    assert 'getAttribute("type") || "text"' in body  # no type = text
    types = JS.read_text().split("var TEXT_TYPES = ")[1].split(";")[0]
    for t in ("text", "search", "number", "email", "url", "password"):
        assert f'"{t}"' in types
    assert "checkbox" not in types


def test_focus_restore_is_kept_per_swap_target():
    js = JS.read_text()
    assert "new WeakMap()" in js
    assert "keptBy.set(target" in js and "keptBy.get(e.detail.target)" in js
    assert "var kept = null" not in js
