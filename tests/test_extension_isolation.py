"""Extensions never import each other: shared code lives in app/core."""

import ast
from pathlib import Path

ROOT = Path(__file__).parent.parent / "app" / "extensions"
SHARED = {"base", "registry", "loader"}


def _modules(node):
    if isinstance(node, ast.ImportFrom):
        if node.level:  # relative: `..x` reaches app.extensions.x
            return ["app.extensions." + (node.module or "")] if node.level == 2 else []
        return [node.module or ""]
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    return []


def test_no_cross_extension_imports():
    bad = []
    for path in ROOT.glob("*/**/*.py"):
        own = path.relative_to(ROOT).parts[0]
        for node in ast.walk(ast.parse(path.read_text())):
            for m in _modules(node):
                parts = m.split(".")
                if parts[:2] == ["app", "extensions"] and len(parts) > 2:
                    if parts[2] not in SHARED | {own}:
                        bad.append(f"{path.relative_to(ROOT)} imports {m}")
    assert bad == []
