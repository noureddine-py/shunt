# Architecture

`shunt` is a pipeline with a strict layering. Each package below may import
from the ones above it and never the other way round:

```
core        identifiers, diagnostics, registries, delimited text
model       reference data and readings
series      the interval series
derive      determinants from raw readings
tariff      rate structures and the rating engine
ingest      files -> model objects
vee         validate, estimate, edit
billing     periods, charges, taxes, invoices
settlement  profiles, allocation, reconciliation
analysis    shapes, anomalies, benchmarks
report      text rendering
cli         the command line
```

## The two halves

Everything below `derive`/`tariff` is about *measurement*: instants,
kilowatt-hours, quality flags. Everything above is about *money*: rates,
charge lines, invoices. The join is
`shunt.tariff.engine.Determinants` — a small object holding energy by
time-of-use period, demand, reactive energy and a day count.

That boundary is what lets the same rating engine bill an interval-metered
factory and a house read once a month. The two produce determinants
differently; the engine cannot tell them apart, and does not need to.

## The interval series

`shunt.series.frame.IntervalSeries` is the structure everything measured
passes through. Design decisions worth knowing:

* **Dense.** A missing interval is present, with quality `MISSING`. Sparse
  storage would lose the location of holes, which is exactly what validation,
  estimation and billing need.
* **UTC-stamped, locally grouped.** The grid is UTC so two series always align;
  grouping and time-of-use are resolved in local wall time, so a day is 23, 24
  or 25 hours long across a daylight transition.
* **Immutable.** Every derivation returns a new series. The VEE pipeline keeps
  the raw, validated, estimated and final series side by side so an operator
  can see what each stage did.
* **Quality-carrying.** Binary operations take the worse of the two inputs.
  Nothing in the engine promotes an estimate back to a measurement.

## Errors and diagnostics

Two mechanisms, deliberately distinct:

* An **exception** (`shunt.errors.ShuntError` and its subclasses) means the
  caller asked for something impossible: a backwards range, a tariff with no
  version in force. Every one carries context, which the CLI prints instead of
  a traceback.
* A **diagnostic** (`shunt.core.diagnostics.DiagnosticLog`) means the *data* is
  wrong. Ingest and validation collect them, because an operator wants the
  whole list of what is wrong with a file rather than its first line.

## Determinism

Two runs over the same inputs must produce the same invoice, so:

* money and quantities are `Decimal` throughout, never float;
* dictionaries are iterated in insertion order and sorts are total;
* anything that needs a stable identity uses
  `shunt.core.hashing.fingerprint`, not the salted built-in `hash`;
* rounding happens once, where a product becomes a charge line, with
  banker's rounding by default.

## Extension points

* **A new rate component** is a dataclass in `shunt.model.tariff`, a pricing
  function in `shunt.tariff.components`, and a branch in
  `shunt.tariff.engine._price_component`.
* **A new validation rule** subclasses `shunt.vee.rules.ValidationRule` and is
  added to `DEFAULT_RULES` or passed explicitly.
* **A new command** is one entry in `shunt.cli.args.COMMANDS` and a function in
  a `commands_*` module.
* **A new feed file** is one `FileSpec` in `shunt.ingest.spec` and a reader.
