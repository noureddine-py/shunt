# Contributing

## Running the suite

```sh
python -m pytest -q
```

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
  a bug; use `shunt.units.to_decimal` at the boundary.
* Errors carry context: `raise RatingError("...", agreement_id=..., period=...)`.
  The CLI prints that context instead of a traceback.
* New behaviour arrives with tests that would fail without it. Tests are
  named as sentences: `test_a_rebill_at_a_different_tax_rate_produces_an_adjustment`.

## Layering

`core -> model -> series -> derive -> tariff -> ingest -> vee -> billing ->
settlement -> analysis -> report -> cli`.

`tariff` sits above `derive` because the rating engine resolves billing demand
through `derive.demand`, which is where the ratchet lives.

An import that goes the other way is not a style question; it means the code
is in the wrong package. Move it rather than adding a local import to break
the cycle. `tests/test_layering.py` checks every module, function-level
imports included, and fails on an import that goes up the stack; a new package
has to be added to its `LAYERS` (and to the list above) before it can land.

## Changing the sample feed

`examples/sample_utility` is generated. Edit `examples/build_sample_feed.py`
and run `make feed`; do not hand-edit `intervals.csv`. CI regenerates the feed
and fails if the checked-in copy differs.

The end-to-end tests assert exact figures against that feed. If a change moves
them, say in the commit message which number moved and why.
