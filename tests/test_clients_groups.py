"""Group rules: matching, prefix suggestions, commands and the Groups panel."""

import pytest
from fastapi.testclient import TestClient

from app.core.ui_state import UiState
from app.extensions.clients.groups import match_group, suggest_prefixes
from app.extensions.clients.view import group_rows
from app.state import State
from app.web.app import create_app
from tests.web_host import auth, build_host

LIVE = [
    {"hostname": h}
    for h in [
        "shellyplus1pm-7c87ce000001",
        "shellyplus1pm-b8d61a000002",
        "shelly_rgbw2",
        "shellyswitch25-349454000003",
        "shellyem3-349454000004",
    ]
] + [
    {"name": "Reolink RLC 1 Cam", "hostname": "ReolinkFD1"},
    {"name": "Reolink RLC 2 Cam", "hostname": "ReolinkFD2"},
    {"name": "Video Doorbell PoE", "oui": "Reolink Innovation Limited"},
    {"hostname": "S2PMG3-Kitchen"},
    {"hostname": "S2PMG3-Dining-room"},
    {"name": "Shield TV"},
]
REOLINK = {"name": "Reolink", "prefixes": ["reolink"], "vendors": ["Reolink"]}
SHELLY = {"name": "Shelly", "prefixes": ["shelly"], "vendors": []}


def test_suggests_brand_families_not_models():
    assert suggest_prefixes(LIVE, [])[:3] == [
        ("shelly", 5),
        ("reolink", 2),
        ("s2pmg3", 2),
    ]


def test_vendor_rule_catches_doorbell():
    assert match_group(LIVE[7], [REOLINK]) == "Reolink"


def test_prefix_matches_name_or_hostname_casefolded():
    assert match_group({"hostname": "ReolinkFD1"}, [REOLINK]) == "Reolink"
    assert match_group({"name": "REOLINK x"}, [REOLINK]) == "Reolink"
    assert match_group({"name": "Shield TV"}, [REOLINK]) is None


def test_first_rule_wins():
    both = {"name": "Both", "prefixes": ["shelly"], "vendors": []}
    assert match_group(LIVE[0], [both, SHELLY]) == "Both"
    assert match_group(LIVE[0], [SHELLY, both]) == "Shelly"


def test_grouped_clients_not_suggested_again():
    sug = dict(suggest_prefixes(LIVE, [SHELLY]))
    assert not any(p.startswith("shelly") for p in sug)
    assert sug["reolink"] == 2


def test_group_by_rules_puts_unmatched_in_other_last():
    rules = [REOLINK, SHELLY, {"name": "Empty", "prefixes": ["zzz"], "vendors": []}]
    groups = group_rows(LIVE, "group_rules", rules)
    assert [g.name for g in groups] == ["Reolink", "Shelly", "Other"]  # rule order
    assert [len(g.rows) for g in groups] == [3, 5, 3]


def test_group_rules_mode_without_rules_is_all_other():
    assert [g.name for g in group_rows(LIVE, "group_rules", [])] == ["Other"]


def test_unknown_group_by_rejected_by_ui_state(tmp_path):
    ui = UiState(State(str(tmp_path / "s.json")))
    with pytest.raises(ValueError):
        ui.update_view("clients", {"group_by": "zzz"})
    saved = ui.update_view("clients", {"group_by": "group_rules"})
    assert saved["group_by"] == "group_rules"


ROWS = [
    {"mac": "AA:00:00:00:00:01", "hostname": "shellyplus1pm-1"},
    {"mac": "aa:00:00:00:00:02", "hostname": "shelly_rgbw2"},
    {"mac": "aa:00:00:00:00:03", "name": "Laptop"},
]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    host = build_host(tmp_path, rows=ROWS)
    c = TestClient(create_app(host, autostart=False))
    c.headers.update(auth())
    c.host = host
    return c


def cmd(client, name, body):
    return client.post(f"/x/clients/cmd/{name}", json=body)


def rules(client):
    return UiState(client.host.state).group_rules()


def test_group_add_validates(client):
    assert cmd(client, "group_add", {"name": "", "prefixes": ["a"]}).status_code == 400
    assert cmd(client, "group_add", {"name": "X"}).status_code == 400
    bad = {"name": "X", "prefixes": [" "], "vendors": []}
    assert cmd(client, "group_add", bad).status_code == 400
    assert cmd(client, "group_add", {"name": "X", "prefixes": 5}).status_code == 400
    assert cmd(client, "group_add", {"name": "X", "prefixes": [1]}).status_code == 400
    assert rules(client) == []
    r = cmd(client, "group_add", {"name": "Shelly", "prefixes": ["shelly"]})
    assert r.status_code == 200
    assert rules(client) == [{"name": "Shelly", "prefixes": ["shelly"], "vendors": []}]
    dup = {"name": "shelly", "vendors": ["x"]}
    assert cmd(client, "group_add", dup).status_code == 400


def test_group_add_accepts_form_comma_lists(client):
    r = client.post(
        "/x/clients/cmd/group_add",
        data={"name": "Cams", "prefixes": "cam, reolink", "vendors": ""},
    )
    assert r.status_code == 200
    assert rules(client)[0]["prefixes"] == ["cam", "reolink"]


def test_group_add_requires_auth(client):
    r = client.post(
        "/x/clients/cmd/group_add",
        json={"name": "A", "prefixes": ["a"]},
        headers={"Authorization": ""},
    )
    assert r.status_code == 401 and rules(client) == []


def test_group_delete_and_move(client):
    for n in ("A", "B", "C"):
        cmd(client, "group_add", {"name": n, "prefixes": [n.lower()]})

    def names():
        return [r["name"] for r in rules(client)]

    assert cmd(client, "group_move", {"name": "C", "to": 0}).status_code == 200
    assert names() == ["C", "A", "B"]
    cmd(client, "group_move", {"name": "C", "to": 99})  # clamped
    assert names() == ["A", "B", "C"]
    cmd(client, "group_move", {"name": "C", "to": -5})
    assert names() == ["C", "A", "B"]
    assert cmd(client, "group_move", {"name": "nope", "to": 0}).status_code == 400
    assert cmd(client, "group_move", {"name": "A", "to": "x"}).status_code == 400
    assert cmd(client, "group_delete", {"name": "nope"}).status_code == 400
    assert cmd(client, "group_delete", {"name": "A"}).status_code == 200
    assert names() == ["C", "B"]


def test_tab_unknown_group_by_treated_as_none(client):
    client.host.state.ui = {"views": {"clients": {"group_by": "zzz"}}}
    r = client.get("/x/clients/tab")
    assert r.status_code == 200 and "data-group=" not in r.text


def test_put_unknown_group_by_is_400(client):
    r = client.put("/ui/view/clients", json={"group_by": "zzz"})
    assert r.status_code == 400


def test_group_rules_option_and_grouped_tab(client):
    cmd(client, "group_add", {"name": "Shelly", "prefixes": ["shelly"]})
    client.put("/ui/view/clients", json={"group_by": "group_rules"})
    body = client.get("/x/clients/tab").text
    assert '<option value="group_rules" selected>' in body
    assert body.index('data-group="Shelly"') < body.index('data-group="Other"')


def test_groups_panel_lists_rules_and_suggestions(client):
    body = client.get("/x/clients/tab").text
    assert 'id="clients-groups"' in body
    assert "＋ shelly (2)" in body
    assert 'hx-post="/x/clients/cmd/group_add"' in body
    cmd(client, "group_add", {"name": "Shelly", "prefixes": ["shelly"]})
    body = client.get("/x/clients/tab").text
    assert "＋ shelly" not in body
    assert 'hx-post="/x/clients/cmd/group_delete"' in body
    assert 'hx-post="/x/clients/cmd/group_move"' in body
