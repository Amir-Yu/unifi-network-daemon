"""Builds a real Host for web tests: MagicMock controller, pre-filled snapshot."""

import base64
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.core.host import Host
from app.core.runner import Runner
from app.core.snapshot import ClientSnapshot
from app.extensions.blocked import BlockedExtension
from app.extensions.clients import ClientsExtension
from app.extensions.iphone_guard import IphoneGuardExtension
from app.extensions.registry import Registry
from app.extensions.rules import RulesExtension
from app.extensions.web_ports import WebPortsExtension
from app.rules.yaml_rule import YamlRule
from app.state import State

CURFEW = {"name": "example-kids-curfew", "match": {"mac": "zz"}, "do": "block"}


def real_extensions(prober=None, yaml_rules=(CURFEW,)):
    """The built-in extensions, with template_dir set as discovery would."""
    import app.extensions as pkg
    from pathlib import Path

    exts = [
        ClientsExtension(),
        BlockedExtension(7),
        RulesExtension([YamlRule(s) for s in yaml_rules]),
        IphoneGuardExtension(),
        WebPortsExtension(prober),
    ]
    root = Path(pkg.__file__).parent
    for e in exts:
        e.template_dir = root / e.id.replace("-", "_") / "templates"
    return exts


def build_host(tmp_path, rows=(), extensions=None):
    client = MagicMock()
    client.block.return_value = True
    client.unblock.return_value = True
    client.kick.return_value = True
    state = State(str(tmp_path / "s.json"))
    snapshot = ClientSnapshot(lambda: ([dict(r) for r in rows], True))
    snapshot.refresh()
    lock = threading.Lock()
    registry = Registry(real_extensions() if extensions is None else extensions, state)
    runner = Runner(snapshot, MagicMock(), lock, 60)
    engine = SimpleNamespace(dry_run=True)
    return Host(client, state, snapshot, lock, registry, runner, engine)


def auth(pw="secret"):
    token = base64.b64encode(f"admin:{pw}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def render_tab(ext, host, args=None):
    """An extension's tab rendered the way the route does, minus the HTTP layer."""
    from pathlib import Path

    from jinja2 import ChoiceLoader, Environment, FileSystemLoader, PrefixLoader

    from app.web.labels import verb_label
    from app.web.templating import TEMPLATES

    own = FileSystemLoader(str(ext.template_dir))
    env = Environment(
        loader=ChoiceLoader(
            [own, FileSystemLoader(str(TEMPLATES)), PrefixLoader({ext.id: own})]
        ),
        autoescape=True,
    )
    env.globals["verb_label"] = verb_label
    env.globals["ext_name"] = lambda ext_id: ext_id
    values = {f.key: ext.setting(host.state, f.key) for f in ext.settings}
    ctx = ext.tab_context(host, args or {})
    return env.get_template(ext.tab_template.split("/", 1)[1]).render(
        **ctx, ext=ext, values=values
    )
