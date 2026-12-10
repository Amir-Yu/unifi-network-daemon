from unittest.mock import MagicMock, patch
from app.unifi_client import UnifiClient


def make_client():
    return UnifiClient("https://192.168.1.1:443/", "TOKEN", "default")


def test_base_url_trailing_slash_stripped():
    c = make_client()
    assert c.base_url == "https://192.168.1.1:443"


@patch("app.unifi_client.requests.get")
def test_get_clients_returns_data_list(mock_get):
    mock_get.return_value = MagicMock(
        status_code=200,
        json=lambda: {"data": [{"mac": "aa:bb"}]},
    )
    mock_get.return_value.raise_for_status = lambda: None
    c = make_client()
    assert c.get_clients() == [{"mac": "aa:bb"}]
    url = mock_get.call_args.args[0]
    assert url == "https://192.168.1.1:443/proxy/network/api/s/default/stat/sta"
    assert mock_get.call_args.kwargs["headers"]["X-API-KEY"] == "TOKEN"
    assert mock_get.call_args.kwargs["verify"] is False


@patch("app.unifi_client.requests.post")
def test_block_posts_block_sta_cmd(mock_post):
    mock_post.return_value = MagicMock(status_code=200)
    c = make_client()
    assert c.block("AA:BB:CC") is True
    url = mock_post.call_args.args[0]
    assert url == "https://192.168.1.1:443/proxy/network/api/s/default/cmd/stamgr"
    assert mock_post.call_args.kwargs["json"] == {"cmd": "block-sta", "mac": "aa:bb:cc"}


@patch("app.unifi_client.requests.post")
def test_unblock_and_kick_use_correct_cmds(mock_post):
    mock_post.return_value = MagicMock(status_code=200)
    c = make_client()
    c.unblock("aa")
    assert mock_post.call_args.kwargs["json"]["cmd"] == "unblock-sta"
    c.kick("aa")
    assert mock_post.call_args.kwargs["json"]["cmd"] == "kick-sta"


@patch("app.unifi_client.requests.get", side_effect=Exception("boom"))
def test_get_clients_returns_empty_on_error(mock_get):
    c = make_client()
    assert c.get_clients() == []


@patch("app.unifi_client.requests.post")
def test_forget_posts_forget_sta_with_macs_list(mock_post):
    mock_post.return_value = MagicMock(status_code=200)
    assert make_client().forget("AA:BB") is True
    assert mock_post.call_args.kwargs["json"] == {
        "cmd": "forget-sta",
        "macs": ["aa:bb"],
    }


@patch("app.unifi_client.requests.put")
def test_rename_puts_name_to_rest_user(mock_put):
    mock_put.return_value = MagicMock(status_code=200)
    assert make_client().rename("u1", "Kitchen") is True
    url = mock_put.call_args.args[0]
    assert url == "https://192.168.1.1:443/proxy/network/api/s/default/rest/user/u1"
    kw = mock_put.call_args.kwargs
    assert kw["json"] == {"name": "Kitchen"} and kw["timeout"] == 30
    assert kw["headers"]["X-API-KEY"] == "TOKEN" and kw["verify"] is False


@patch("app.unifi_client.requests.put")
def test_rename_non_200_is_false(mock_put):
    mock_put.return_value = MagicMock(status_code=500)
    assert make_client().rename("u1", "x") is False


@patch("app.unifi_client.requests.put", side_effect=Exception("boom"))
def test_rename_exception_is_false(mock_put, capsys):
    assert make_client().rename("u1", "x") is False
    assert "boom" in capsys.readouterr().out


def _ok(body):
    resp = MagicMock(status_code=200, json=lambda: body)
    resp.raise_for_status = lambda: None
    return resp


@patch("app.unifi_client.requests.get")
def test_get_devices_checked_reads_stat_device(mock_get):
    mock_get.return_value = _ok({"meta": {"rc": "ok"}, "data": [{"type": "udm"}]})
    assert make_client().get_devices_checked() == ([{"type": "udm"}], True)
    url = mock_get.call_args.args[0]
    assert url == "https://192.168.1.1:443/proxy/network/api/s/default/stat/device"
    assert mock_get.call_args.kwargs["timeout"] == 45


@patch("app.unifi_client.requests.get")
def test_get_health_checked_reads_stat_health(mock_get):
    mock_get.return_value = _ok({"data": [{"subsystem": "wan", "status": "ok"}]})
    assert make_client().get_health_checked() == (
        [{"subsystem": "wan", "status": "ok"}],
        True,
    )
    url = mock_get.call_args.args[0]
    assert url == "https://192.168.1.1:443/proxy/network/api/s/default/stat/health"
    assert mock_get.call_args.kwargs["timeout"] == 45


@patch("app.unifi_client.requests.get", side_effect=Exception("boom"))
def test_health_reads_fail_soft(mock_get, capsys):
    assert make_client().get_devices_checked() == ([], False)
    assert make_client().get_health_checked() == ([], False)
    assert "boom" in capsys.readouterr().out


@patch("app.unifi_client.requests.get")
def test_health_reads_reject_error_bodies(mock_get, capsys):
    mock_get.return_value = _ok({"meta": {"rc": "error"}, "data": []})
    assert make_client().get_devices_checked() == ([], False)
    mock_get.return_value = _ok({"data": None})
    assert make_client().get_health_checked() == ([], False)
    assert "unexpected response" in capsys.readouterr().out
