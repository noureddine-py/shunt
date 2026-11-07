"""The import direction CONTRIBUTING.md promises, checked on every module.

Each package may import the foundation modules (``shunt.errors``,
``shunt.units``, ``shunt.money``, ``shunt.timeutil``, ``shunt.config``) and the
packages before it in ``LAYERS``, never one after it. Function-level imports
count too: a local import is not a way around a cycle.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import shunt

LAYERS = (
    "core",
    "model",
    "series",
    "derive",
    "tariff",
    "ingest",
    "vee",
    "billing",
    "settlement",
    "analysis",
    "report",
    "cli",
)
RANK = {name: index for index, name in enumerate(LAYERS)}
ROOT = Path(shunt.__file__).parent
ENTRY_POINTS = {"__init__.py", "__main__.py"}


def imported_packages(path: Path) -> list[tuple[int, str]]:
    """The top-level shunt packages ``path`` imports, with line numbers."""

    relative = path.relative_to(ROOT).parts
    found: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                names = [node.module or ""]
            else:
                # Resolve "from ..x import y" against this module's package.
                package = list(relative[:-1])
                package = package[: len(package) - (node.level - 1)]
                module = (node.module or "").split(".") if node.module else []
                names = [".".join(["shunt", *package, *module])]
                if not package and not module:
                    names = [f"shunt.{alias.name}" for alias in node.names]
        else:
            continue
        for name in names:
            parts = name.split(".")
            if parts[0] == "shunt" and len(parts) > 1 and parts[1] in RANK:
                found.append((node.lineno, parts[1]))
    return found


MODULES = sorted(ROOT.rglob("*.py"))


@pytest.mark.parametrize("path", MODULES, ids=lambda path: str(path.relative_to(ROOT)))
def test_imports_only_go_down_the_stack(path: Path) -> None:
    relative = path.relative_to(ROOT).parts
    if len(relative) == 1:
        if path.name in ENTRY_POINTS:
            return
        upward = imported_packages(path)
        assert not upward, f"foundation module {path.name} imports packages: {upward}"
        return
    own = relative[0]
    upward = [(line, name) for line, name in imported_packages(path) if RANK[name] > RANK[own]]
    assert not upward, f"{own} must not import later layers: {upward}"


def test_every_package_has_a_place_in_the_stack() -> None:
    packages = {item.name for item in ROOT.iterdir() if (item / "__init__.py").exists()}
    assert packages == set(LAYERS), "add new packages to LAYERS and to CONTRIBUTING.md"


def test_the_checker_catches_an_upward_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "shunt"
    (fake / "core").mkdir(parents=True)
    module = fake / "core" / "bad.py"
    module.write_text("from ..billing.invoice import Invoice\n", encoding="utf-8")
    monkeypatch.setattr(__import__(__name__), "ROOT", fake)
    assert imported_packages(module) == [(1, "billing")]
