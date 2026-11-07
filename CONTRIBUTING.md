# Contributing

## Running the suite

```sh
python -m pip install -e ".[dev]"   # once; the package lives under src/
python -m pytest -q
```

The suite runs against the installed package, not the working tree, so a
module missing from the build fails here before it fails for a user.

There are no third-party runtime dependencies and there will not be any.
Development tools are pinned in the `dev` extra: pytest, ruff for linting,
mypy for type checking and coverage. `make lint`, `make typecheck` and
`make coverage` run what CI runs.

## House style

* Every public function and class gets a docstring that says *why*, not what
  the signature already says.
* Ranges are half-open. If you add one that is not, say so in the docstring
  and expect to be asked why.
* Money and quantities are `Decimal`. A float that reaches a stored figure is
  a bug; use `shunt.core.units.to_decimal` at the boundary.
* Errors carry context: `raise RatingError("...", agreement_id=..., period=...)`.
  The CLI prints that context instead of a traceback.
* New behaviour arrives with tests that would fail without it. Tests are
  named as sentences: `test_a_rebill_at_a_different_tax_rate_produces_an_adjustment`.
* A module imports its siblings relatively (`from .frame import ...`) and
  everything else by full path (`from shunt.engine.series.frame import ...`).
  ruff refuses `from ..x import`: the full path says which layer a dependency
  comes from, and does not change meaning when a module moves.

## Where things go

`docs/architecture.md` has the layout and a table of where new code belongs.
In short: calculations go in an `engine` package and do no IO; anything that
runs several of them over a feed in order is a `services` use case; reading
and writing formats are `ingest` and `report`; the CLI parses arguments,
calls a service and prints. If you find yourself writing a loop over sites in
a CLI command, it is a service that has not been written yet.

Tests mirror the source: the tests for `src/shunt/engine/vee` are in
`tests/engine/test_vee.py`, for `src/shunt/services/billing.py` in
`tests/services/test_billing.py`. Builders shared between tests are plain
functions in `tests/builders.py`, imported by name; `tests/conftest.py`
holds only fixtures.

## Layering

The allowed imports are a graph, declared once in `DEPENDS_ON` in
`tests/test_architecture.py` and drawn in `docs/architecture.md`:

* `core` depends on nothing; `domain` on `core`;
* in the engine, `series` on `domain`; `vee`, `derive` and `settlement` on
  `series`; `tariff` on `derive`, because the rating engine resolves billing
  demand through `derive.demand`, where the ratchet lives; `billing` on
  `tariff`; `analysis` on `settlement`, whose load profiles it builds;
* `services` and `report` on `engine.billing`, `engine.vee` and
  `engine.settlement`; `ingest` on `domain`;
* `cli` on `services`, `report`, `ingest` and `engine.analysis`.

A package may import what its edges reach, transitively. The test checks
every module, function-level imports included. It also fails on a cycle, on
any path from the engine to `services` or an adapter, on a declared edge no
import needs, and when the diagram in the architecture document stops
matching the declaration.

An import the graph refuses is not a style question; it means the code is in
the wrong package. Move it rather than adding a local import to break the
cycle. A new package, or a new edge, is a change to `DEPENDS_ON` and to the
diagram, and the pull request should say why the dependency is needed.

## Changing the sample feed

`examples/sample_utility` is generated. Edit `examples/build_sample_feed.py`
and run `make feed`; do not hand-edit `intervals.csv`. CI regenerates the feed
and fails if the checked-in copy differs.

The end-to-end tests assert exact figures against that feed. If a change moves
them, say in the commit message which number moved and why.
