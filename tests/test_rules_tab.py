"""The Rules tab (sortable, prefix-grouped table) and pinnable rules."""

import re

import pytest
from fastapi.testclient import TestClient

from app.web.app import create_app
from tests.web_host import auth, build_host, real_extensions

KIDS_MAC = "aa:bb:cc:dd:ee:01"
SPECS = [
    {
        "name": "kids-weekend",
        "match": {"mac": KIDS_MAC.upper()},
        "do": "block",
        "else": "unblock",
        "when": {"time_between": ["22:00", "07:00"]},
    },
    {"name": "Kids-curfew", "match": {"mac": "zz:unknown"}, "do": "block"},
    {"name": "guest-night", "match": {"network": "Guest"}, "do": "kick"},
]
ROW = {"mac": KIDS_MAC, "hostname": "kid-laptop", "ip": "10.0.0.5"}


def make_client(tmp_path, monkeypatch, specs=SPECS):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    host = build_host(
        tmp_path, rows=[ROW], extensions=real_extensions(yaml_rules=specs)
    )
    c = TestClient(create_app(host, autostart=False))
    c.headers.update(auth())
    c.host = host
    return c


@pytest.fixture
def client(tmp_path, monkeypatch):
    return make_client(tmp_path, monkeypatch)


def tab(c, query=""):
    r = c.get("/x/rules/tab" + query)
    assert r.status_code == 200, r.text
    return r.text


def names_in_order(body):
    return re.findall(r'<tr class="rule-row"[^>]*data-rule="([^"]*)"', body)


def test_rules_table_sorted_and_grouped_by_prefix(client):
    body = tab(client)
    # casefolded prefix groups, display keeps the first rule's casing; Other last
    heads = re.findall(r'class="group-head" data-group="([^"]*)"', body)
    assert heads == ["kids", "Other"]
    assert names_in_order(body) == ["Kids-curfew", "kids-weekend", "guest-night"]
    assert 'class="count">2<' in body


def test_sort_by_action_desc_and_unknown_sort_falls_back(client):
    client.put(
        "/ui/view/rules", json={"group_by": "none", "sort": "action", "dir": "desc"}
    )
    assert names_in_order(tab(client)) == ["guest-night", "kids-weekend", "Kids-curfew"]
    client.put("/ui/view/rules", json={"sort": "bogus", "dir": "asc"})
    assert names_in_order(tab(client)) == ["guest-night", "Kids-curfew", "kids-weekend"]


def test_sort_by_on_and_schedule_and_last_fired(client):
    client.put("/ui/view/rules", json={"group_by": "none"})
    client.host.state.set_rule_enabled("guest-night", False)
    client.put("/ui/view/rules", json={"sort": "on", "dir": "asc"})
    assert names_in_order(tab(client))[0] == "guest-night"
    client.put("/ui/view/rules", json={"sort": "schedule"})
    assert names_in_order(tab(client))[0] == "kids-weekend"  # Always sorts last
    client.host.state.add_log(
        {
            "ext": "rules",
            "rule": "guest-night",
            "ts": "2026-12-09 10:00:00",
            "verb": "kick",
        }
    )
    client.put("/ui/view/rules", json={"sort": "last_fired"})
    assert names_in_order(tab(client))[0] == "guest-night"


def test_group_by_none_and_collapse(client):
    client.put("/ui/view/rules", json={"group_by": "none"})
    assert "group-head" not in tab(client)
    client.put("/ui/view/rules", json={"group_by": "prefix", "collapsed": ["kids"]})
    assert names_in_order(tab(client)) == ["guest-night"]


def test_matches_shows_device_name_for_mac(client):
    body = tab(client)
    assert "kid-laptop" in body  # snapshot name for the (uppercase) MAC
    assert "zz:unknown" in body  # unknown MAC stays as is
    assert "network = Guest" in body
    client.host.state.device_names["zz:unknown"] = "Old TV"
    assert "Old TV" in tab(client)


def test_schedule_and_action_columns(client):
    body = tab(client)
    assert "22:00–07:00" in body and "Always" in body
    assert "block / else unblock" in body


def test_last_fired_ignores_presence_entries(client):
    st = client.host.state
    st.add_log(
        {
            "ext": "rules",
            "rule": "guest-night",
            "ts": "2026-12-09 09:00:00",
            "verb": "kick",
        }
    )
    st.add_log(
        {
            "ext": "rules",
            "rule": "guest-night",
            "ts": "2026-12-09 11:00:00",
            "verb": "connected",
        }
    )
    st.add_log(
        {
            "ext": "rules",
            "rule": "guest-night",
            "ts": "2026-12-09 12:00:00",
            "verb": "disconnected",
        }
    )
    body = tab(client)
    row = re.search(r'data-rule="guest-night".*?</tr>', body, re.S).group(0)
    assert "2026-12-09 09:00:00" in row and "11:00:00" not in row
    assert "Never" in re.search(r'data-rule="kids-weekend".*?</tr>', body, re.S).group(
        0
    )


def test_row_detail_has_spec_and_log(client):
    client.host.state.add_log(
        {
            "ext": "rules",
            "rule": "guest-night",
            "ts": "t1",
            "verb": "kick",
            "message": "did-it",
        }
    )
    body = tab(client)
    assert 'class="rule-detail"' in body and "did-it" in body


def test_awkward_name_is_escaped_in_hx_vals_and_url(tmp_path, monkeypatch):
    name = 'we"ird <b> & name'
    c = make_client(tmp_path, monkeypatch, [{"name": name, "match": {}, "do": "block"}])
    body = tab(c)
    assert "<b>" not in body and 'we"ird' not in body
    assert "\\u003cb\\u003e" in body
    c.post("/ui/pins", json={"ref": f"rules/{name}"})
    page = c.get("/").text
    assert "<b>" not in page
    assert "/x/rules/tab?rule=we%22ird%20%3Cb%3E%20%26%20name" in page
    r = c.get("/x/rules/tab", params={"rule": name})
    assert r.status_code == 200 and "<b>" not in r.text and "\\u003cb\\u003e" in r.text


def test_toggle_vals_are_json(client):
    body = tab(client)
    assert '"enabled": false' in body or '"enabled":false' in body


def test_pin_adds_tab_and_unpin_removes(client):
    assert "★" not in client.get("/").text
    r = client.post("/ui/pins", json={"ref": "rules/guest-night"})
    assert r.json() == {"pinned": True}
    page = client.get("/").text
    assert "guest-night ★" in page
    assert "/x/rules/tab?rule=guest-night" in page
    assert (
        page.index(">Rules<") < page.index("guest-night ★") < page.index(">Activity<")
    )
    assert client.post("/ui/pins", json={"ref": "rules/guest-night"}).json() == {
        "pinned": False
    }
    assert "guest-night ★" not in client.get("/").text


def test_pinned_detail_only_view(client):
    body = tab(client, "?rule=guest-night")
    assert "guest-night" in body and "kids-weekend" not in body
    assert "group-head" not in body and "<thead" not in body


def test_unknown_rule_is_empty_state_not_500(client):
    r = client.get("/x/rules/tab", params={"rule": "ghost"})
    assert r.status_code == 200 and "Rule not found" in r.text


def test_pin_to_deleted_rule_is_skipped(client):
    client.host.state.ui = {"pins": ["rules/ghost"]}
    r = client.get("/")
    assert r.status_code == 200 and "ghost" not in r.text
    assert client.host.state.ui["pins"] == ["rules/ghost"]  # kept in state


def test_pins_hidden_when_rules_extension_disabled(client):
    client.post("/ui/pins", json={"ref": "rules/guest-night"})
    client.put("/ext/rules/enabled", json={"enabled": False})
    assert "guest-night ★" not in client.get("/").text
    client.put("/ext/rules/enabled", json={"enabled": True})
    assert "guest-night ★" in client.get("/").text


def test_last_fired_survives_150_later_presence_entries(client):
    st = client.host.state
    st.add_log({"ext": "rules", "rule": "guest-night", "ts": "2026-12-09 09:00:00", "verb": "kick"})
    for i in range(150):
        st.add_log({"ext": "rules", "rule": "guest-night", "ts": f"2026-12-09 10:{i % 60:02d}:00", "verb": "connected"})
    body = tab(client)
    row = re.search(r"data-rule=\"guest-night\".*?</tr>", body, re.S).group(0)
    assert "2026-12-09 09:00:00" in row and "Never" not in row
    assert "connected" not in re.search(r"id=\"detail-.*?</tr>", body, re.S).group(0)
