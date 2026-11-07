"""The dependency graph CONTRIBUTING.md describes, checked on every module.

A *unit* is a top-level package of :mod:`shunt`, or one package of the
engine.  ``DEPENDS_ON`` declares the units each may import directly; it may
also import whatever those may, transitively.  Anything else is refused,
function-level imports included: a local import is not a way around a cycle.

The graph is declared rather than inferred so that a new dependency is a
decision someone makes in review, not something that happens.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

import pytest

import shunt

DEPENDS_ON: dict[str, frozenset[str]] = {
    # the foundation and the nouns
    "core": frozenset(),
    "domain": frozenset({"core"}),
    # the engine: pure computation over domain objects and series
    "engine": frozenset(),
    "engine.series": frozenset({"domain"}),
    "engine.vee": frozenset({"engine.series"}),
    "engine.derive": frozenset({"engine.series"}),
    "engine.tariff": frozenset({"engine.derive"}),
    "engine.billing": frozenset({"engine.tariff"}),
    "engine.settlement": frozenset({"engine.series"}),
    "engine.analysis": frozenset({"engine.settlement"}),
    # use cases: the engine run over a feed
    "services": frozenset({"engine.billing", "engine.vee", "engine.settlement"}),
    # adapters: files in, text out, the command line on top
    "ingest": frozenset({"domain"}),
    "report": frozenset({"engine.billing", "engine.vee", "engine.settlement"}),
    "cli": frozenset({"services", "ingest", "report", "engine.analysis"}),
}

#: What the engine must never reach, however the graph is edited.
OUTSIDE_THE_ENGINE = frozenset({"services", "ingest", "report", "cli"})

ROOT = Path(shunt.__file__).parent
ENTRY_POINTS = {"__init__.py", "__main__.py"}
NESTED = {"engine"}


def reachable(unit: str) -> frozenset[str]:
    """Every unit ``unit`` may import: its declared edges, followed through."""

    seen: set[str] = set()
    pending = list(DEPENDS_ON[unit])
    while pending:
        current = pending.pop()
        if current not in seen:
            seen.add(current)
            pending.extend(DEPENDS_ON[current])
    return frozenset(seen)


def unit_of(dotted: str) -> str | None:
    """The unit a ``shunt.x.y`` module name belongs to; ``None`` for the root."""

    parts = dotted.split(".")
    if parts[0] != "shunt" or len(parts) < 2 or parts[1] in ("__init__", "__main__"):
        return None
    if parts[1] in NESTED and len(parts) > 2:
        return f"{parts[1]}.{parts[2]}"
    return parts[1]


def module_name(path: Path) -> tuple[str, bool]:
    relative = path.relative_to(ROOT).with_suffix("").parts
    is_package = relative[-1] == "__init__"
    parts = relative[:-1] if is_package else relative
    return ".".join(("shunt", *parts)), is_package


def imported_modules(path: Path) -> list[tuple[int, str]]:
    """The shunt modules ``path`` imports, with line numbers."""

    own, is_package = module_name(path)
    package = own.split(".") if is_package else own.split(".")[:-1]
    found: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                found.append((node.lineno, node.module or ""))
                continue
            base = package[: len(package) - (node.level - 1)]
            if node.module:
                found.append((node.lineno, ".".join([*base, node.module])))
            else:
                found.extend((node.lineno, ".".join([*base, alias.name])) for alias in node.names)
    return [(line, name) for line, name in found if name == "shunt" or name.startswith("shunt.")]


def forbidden_imports(path: Path) -> list[tuple[int, str]]:
    own = unit_of(module_name(path)[0])
    if own is None:
        return []
    allowed = reachable(own) | {own}
    return [(line, name) for line, name in imported_modules(path) if unit_of(name) not in allowed]


MODULES = sorted(ROOT.rglob("*.py"))


@pytest.mark.parametrize("path", MODULES, ids=lambda path: str(path.relative_to(ROOT)))
def test_imports_follow_the_declared_graph(path: Path) -> None:
    if path.parent == ROOT:
        assert path.name in ENTRY_POINTS, f"{path.name} belongs in a package, not at the top of shunt"
        return
    bad = forbidden_imports(path)
    own = unit_of(module_name(path)[0])
    assert not bad, f"{own} may not import {bad}; it may import {sorted(reachable(own or ''))}"


def test_every_package_has_a_place_in_the_graph() -> None:
    found = set()
    for init in ROOT.rglob("__init__.py"):
        unit = unit_of(module_name(init)[0])
        if unit is not None:
            found.add(unit)
    assert found == set(DEPENDS_ON), "add new packages to DEPENDS_ON and to CONTRIBUTING.md"


def test_the_graph_has_no_cycles() -> None:
    cyclic = [unit for unit in DEPENDS_ON if unit in reachable(unit)]
    assert not cyclic


def test_the_engine_never_reaches_a_use_case_or_an_adapter() -> None:
    for unit in DEPENDS_ON:
        if unit.startswith("engine"):
            assert not reachable(unit) & OUTSIDE_THE_ENGINE, unit


def test_every_declared_dependency_is_needed() -> None:
    # A declared edge no import needs is a door left open: take it out until
    # a change needs it, and let that change say so.  An edge is needed when
    # some import of the unit can only be reached through it.
    used: dict[str, set[str]] = {unit: set() for unit in DEPENDS_ON}
    for path in MODULES:
        own = unit_of(module_name(path)[0])
        if own is None:
            continue
        for _, name in imported_modules(path):
            target = unit_of(name)
            if target is not None and target != own:
                used[own].add(target)
    unneeded = {}
    for unit, edges in DEPENDS_ON.items():
        for edge in edges:
            others = set().union(*({other} | reachable(other) for other in edges - {edge}))
            if not (used[unit] & ({edge} | reachable(edge))) - others:
                unneeded.setdefault(unit, []).append(edge)
    assert not unneeded


def test_the_architecture_document_draws_the_declared_graph() -> None:
    doc = Path(__file__).resolve().parent.parent / "docs" / "architecture.md"
    block = doc.read_text(encoding="utf-8").split("```mermaid", 1)[1].split("```", 1)[0]
    labels: dict[str, str] = {}

    def node(token: str) -> str:
        labelled = re.fullmatch(r"(\w+)\[([\w.]+)\]", token)
        if labelled:
            labels[labelled.group(1)] = labelled.group(2)
            return labelled.group(2)
        return labels.get(token, token)

    drawn = {(node(a), node(b)) for a, b in re.findall(r"^\s*(\S+)\s*-->\s*(\S+)\s*$", block, re.M)}
    declared = {(unit, edge) for unit, edges in DEPENDS_ON.items() for edge in edges}
    assert drawn == declared, f"missing from the doc: {declared - drawn}; not declared: {drawn - declared}"


def test_the_checker_catches_an_import_the_graph_does_not_allow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = tmp_path / "shunt"
    (fake / "engine" / "series").mkdir(parents=True)
    module = fake / "engine" / "series" / "bad.py"
    module.write_text(
        "from shunt.services.billing import run_billing\nfrom .frame import IntervalSeries\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(sys.modules[__name__], "ROOT", fake)
    assert forbidden_imports(module) == [(1, "shunt.services.billing")]
