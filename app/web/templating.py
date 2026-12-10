"""Jinja setup: app templates plus each extension's, as "<ext-id>/<file>"."""

from pathlib import Path

from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import ChoiceLoader, Environment, FileSystemLoader, PrefixLoader

from app.web.labels import duration, verb_label

TEMPLATES = Path(__file__).parent / "templates"


def make_templates(registry) -> Jinja2Templates:
    prefixed = {
        ext.id: FileSystemLoader(str(ext.template_dir))
        for ext in registry.all()
        if ext.template_dir is not None
    }
    loader = ChoiceLoader([FileSystemLoader(str(TEMPLATES)), PrefixLoader(prefixed)])
    templates = Jinja2Templates(env=Environment(loader=loader, autoescape=True))
    templates.env.globals["ext_css"] = lambda: css_links(registry)
    templates.env.globals["asset_v"] = _asset_version(registry)
    templates.env.globals["verb_label"] = verb_label
    templates.env.globals["duration"] = duration
    templates.env.globals["ext_name"] = lambda ext_id: (
        registry.get(ext_id).name if registry.get(ext_id) else ""
    )
    return templates


def _css(ext) -> Path | None:
    if ext.template_dir is None:
        return None
    path = Path(ext.template_dir).parent / "static" / "ext.css"
    return path if path.is_file() else None


def mount_extension_css(app, registry) -> None:
    """Serve <pkg>/static/ext.css at /static/x/{ext}/ext.css.

    Mount before the app's own /static, which would otherwise match first.
    """
    for ext in registry.all():
        if _css(ext) is not None:
            app.mount(
                f"/static/x/{ext.id}",
                StaticFiles(directory=str(_css(ext).parent)),
                name=f"static-{ext.id}",
            )


def css_links(registry) -> list[str]:
    """Stylesheets of the extensions that are on now."""
    return [f"/static/x/{e.id}/ext.css" for e in registry.enabled() if _css(e)]


def _asset_version(registry) -> str:
    """Short hash of every served stylesheet and script, so a browser never
    keeps a stale copy after a deploy (the URLs carry ?v=<hash>)."""
    import hashlib

    files = sorted((Path(__file__).parent / "static").rglob("*.*"))
    files += [p for p in (_css(e) for e in registry.all()) if p is not None]
    digest = hashlib.sha1()
    for f in files:
        if f.suffix in (".css", ".js"):
            digest.update(f.read_bytes())
    return digest.hexdigest()[:10]
