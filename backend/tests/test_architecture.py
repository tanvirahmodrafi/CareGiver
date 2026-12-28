"""Enforces the layered architecture: a module may only import from its own layer or the layers it is allowed to use."""
import ast
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "app"
ALLOWED = {
    "core": set(),
    "domain": {"core"},
    "infrastructure": {"core", "domain"},
    "services": {"core", "domain", "infrastructure"},
    "worker": {"core", "domain", "infrastructure", "services"},
    "api": {"core", "domain", "infrastructure", "services", "worker"},
}


def _app_imports(path: Path) -> set[str]:
    """Layers imported by a module, including imports inside functions."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"{path}: use absolute imports"
            names = [f"app.{a.name}" for a in node.names] if node.module == "app" else [node.module or ""]
        elif isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        else:
            continue
        found |= {n.split(".")[1] for n in names if n.startswith("app.")}
    return found


@pytest.mark.parametrize("layer", ALLOWED)
def test_layer_only_imports_allowed_layers(layer):
    files = list((APP / layer).rglob("*.py"))
    assert files, f"layer app/{layer} is missing"
    bad = {str(f.relative_to(APP)): sorted(extra) for f in files if (extra := _app_imports(f) - ALLOWED[layer] - {layer})}
    assert not bad, f"{layer} must not import: {bad}"
