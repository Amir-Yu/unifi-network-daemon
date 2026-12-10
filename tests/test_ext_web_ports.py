from pathlib import Path
from unittest.mock import MagicMock

from app.extensions.base import Column
from app.extensions.web_ports import WebPortsExtension, make

SVC = [
    {"port": 80, "scheme": "http", "url": "http://10.0.0.5"},
    {"port": 8123, "scheme": "http", "url": "http://10.0.0.5:8123"},
]


def test_identity():
    ext = make({"prober": None})
    assert (ext.id, ext.name, ext.order) == ("web-ports", "Web Ports", 50)
    assert ext.description == "Finds web UIs on devices"
    assert not ext.core


def test_column_declared():
    cols = make({"prober": None}).client_columns(host=None)
    assert cols == [Column("web", "Web", "web-ports/col_web.html")]


def test_services_uses_prober_lookup():
    prober = MagicMock()
    prober.lookup.return_value = SVC
    ext = make({"prober": prober})
    assert ext.services({"ip": "10.0.0.5"}) == SVC
    prober.lookup.assert_called_once_with("10.0.0.5", False)


def test_services_without_prober_is_empty():
    assert make({"prober": None}).services({"ip": "10.0.0.5"}) == []


def test_disabled_extension_never_probes(tmp_path):
    from app.web.api_compat import client_rows
    from tests.web_host import build_host

    prober = MagicMock()
    prober.lookup.return_value = SVC
    host = build_host(
        tmp_path,
        rows=[{"mac": "aa:bb", "ip": "10.0.0.5"}],
        extensions=[WebPortsExtension(prober)],
    )
    host.state.set_ext_enabled("web-ports", False)
    assert client_rows(host)[0]["services"] == []
    prober.lookup.assert_not_called()
    host.state.set_ext_enabled("web-ports", True)
    assert client_rows(host)[0]["services"] == SVC
    prober.lookup.assert_called_once_with("10.0.0.5", False)


def _render(name, **ctx):
    from jinja2 import Environment, FileSystemLoader
    import app.extensions.web_ports as pkg

    env = Environment(
        loader=FileSystemLoader(str(Path(pkg.__file__).parent / "templates"))
    )
    return env.get_template(name).render(**ctx)


def test_col_web_renders_chips():
    html = _render("col_web.html", c={"ip": "10.0.0.5", "services": SVC}, host=None)
    assert 'class="svc svc-http"' in html
    assert 'href="http://10.0.0.5:8123"' in html and ">http:8123<" in html
    assert ">http<" in html


def test_annotate_gives_rows_their_services():
    prober = MagicMock()
    prober.lookup.return_value = SVC
    ext = make({"prober": prober})
    host = MagicMock()
    host.state.ext_setting.return_value = False
    assert ext.annotate(host, {"ip": "10.0.0.5"}) == {"services": SVC}
    no_prober = make({"prober": None})
    assert no_prober.annotate(host, {"ip": "10.0.0.5"}) == {"services": []}


def test_extended_setting_widens_the_scan():
    prober = MagicMock()
    prober.lookup.return_value = SVC
    host = MagicMock()
    host.state.ext_setting.return_value = True
    make({"prober": prober}).annotate(host, {"ip": "10.0.0.5"})
    prober.lookup.assert_called_once_with("10.0.0.5", True)


def test_ip_cell_is_owned_by_clients():
    import app.extensions.web_ports as pkg

    assert not (Path(pkg.__file__).parent / "templates" / "col_ip.html").exists()


def test_disabled_web_ports_never_probes_from_the_clients_tab(tmp_path):
    from app.extensions.clients import ClientsExtension
    from tests.web_host import build_host

    prober = MagicMock()
    prober.lookup.return_value = SVC
    exts = [ClientsExtension(), WebPortsExtension(prober)]
    rows = [{"mac": "aa:bb", "ip": "10.0.0.5"}]
    host = build_host(tmp_path, rows=rows, extensions=exts)
    host.state.set_ext_enabled("web-ports", False)
    row = ClientsExtension().tab_context(host, {})["groups"][0]["rows"][0]
    assert "services" not in row["c"]
    prober.lookup.assert_not_called()
    host.state.set_ext_enabled("web-ports", True)
    row = ClientsExtension().tab_context(host, {})["groups"][0]["rows"][0]
    assert row["c"]["services"] == SVC
