# Architecture

`shunt` is a set of pure computations, a handful of use cases that run them
over a feed, and adapters at the edges. The source is laid out the same way:

```
src/shunt/
  core/        the foundation: errors, quantities, money, time, ids, diagnostics, config
  domain/      the nouns: sites, meters, tariffs, calendars, readings; ReferenceData and Feed
  engine/      the computations, one package each, none of them IO
    series/      the dense interval series
    vee/         validate, estimate, edit
    derive/      consumption from reads, demand and ratchets, netting, losses
    tariff/      rate spans, calendars by period, blocks, proration, the rating engine
    billing/     periods, charge lines, taxes, invoices, rebills
    settlement/  load profiles, reconciliation, allocation, statements
    analysis/    load shapes, anomalies, benchmarks, coincidence
  services/    the use cases: measure, bill, settle
  ingest/      files in: CSV feed -> domain objects
  report/      text out: tables and JSON documents
  cli/         the command line
```

## The dependency graph

Each arrow is an import a package is allowed to make; it may also import
whatever the target may, transitively.

```mermaid
flowchart TD
    cli --> services
    cli --> report
    cli --> ingest
    cli --> analysis[engine.analysis]
    services --> billing[engine.billing]
    services --> vee[engine.vee]
    services --> settlement[engine.settlement]
    report --> billing
    report --> vee
    report --> settlement
    analysis --> settlement
    billing --> tariff[engine.tariff]
    tariff --> derive[engine.derive]
    derive --> series[engine.series]
    vee --> series
    settlement --> series
    series --> domain
    ingest --> domain
    domain --> core
```

The graph is declared in `DEPENDS_ON` in `tests/test_architecture.py` and
checked on every module, function-level imports included. The test also
refuses a cycle, any route from the engine to `services`, `ingest`, `report`
or `cli`, and a declared edge that no import needs, so the declaration stays
the real graph rather than an aspiration.

Three rules fall out of it:

* **The engine does no IO and knows no order of operations.** Every engine
  package takes domain objects and series and returns values. None of them
  reads a feed, prints, or knows that a bill is measured before it is rated.
* **The order of operations is a service.** `services.billing` measures,
  validates, estimates, reduces to determinants, rates, taxes and numbers,
  in that order. `services.settlement` measures every site behind a feeder
  and reconciles. A program calls these; so does the CLI.
* **Adapters translate, and nothing depends on them.** `ingest` builds a
  `Feed` from CSV and depends only on `core` and `domain`, so a feed built
  from a database, or by hand in a test, is just as good to every service.

## The two halves

Inside the engine, everything up to `derive` is about *measurement*:
instants, kilowatt-hours, quality flags. `tariff` and `billing` are about
*money*: rates, charge lines, invoices. The join is
`shunt.engine.tariff.engine.Determinants`, a small object holding energy by
time-of-use period, demand, reactive energy and a day count.

That boundary is what lets the same rating engine bill an interval-metered
factory and a house read once a month. The two produce determinants
differently; the engine cannot tell them apart, and does not need to.

## The feed

`shunt.domain.feed.Feed` is what every use case works from: the
`ReferenceData` (sites, meters, accounts, agreements, the tariff and calendar
libraries, the network, and the cross-file checks between them), the register
reads and interval records, and the diagnostics found while loading. It is a
domain object, not a file format. `shunt.ingest.load_feed` is one way to build
one.

## Measuring a channel

Billing, settlement, the analyses and the `vee` command all need the same
thing for a channel: its records laid on a dense grid over some local days,
then validated, estimated and edited with that channel's settings.
`shunt.services.metering.MeterReader` is the one place that happens. If two
callers did it separately they would drift apart, and an operator would be
shown a VEE result the bill was never computed from.

## The interval series

`shunt.engine.series.frame.IntervalSeries` is the structure everything
measured passes through. Design decisions worth knowing:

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

* An **exception** (`shunt.core.errors.ShuntError` and its subclasses) means
  the caller asked for something impossible: a backwards range, a tariff with
  no version in force. Every one carries context, which the CLI prints instead
  of a traceback.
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

## The public API

The names exported from `shunt` itself (`load_feed`, `run_billing`,
`settle_feeder`, `BillingPeriod`, `MeterReader`, the options, the errors and
the core types) are the supported way in. The packages behind them may be
reorganised; those names will not change without a deprecation.
`tests/test_public_api.py` bills and settles the sample feed through them
alone.

## Where new code goes

| you are adding | it goes in |
|---|---|
| a type every layer needs (a unit, an error) | `core` |
| something a utility *knows* (a new kind of site, a field on an agreement) | `domain` |
| a calculation over domain objects or series | the `engine` package it belongs to |
| a new order of operations over a feed (a new kind of run) | `services` |
| a new input format | `ingest`, or a new adapter package beside it |
| a new output format | `report` |
| a new command | `cli`, calling a service |

If a calculation seems to need a service, a file or the CLI, it is not a
calculation yet: split the part that computes from the part that fetches.

## Extension points

* **A new rate component** is a dataclass in `shunt.domain.tariff`, a pricing
  function in `shunt.engine.tariff.components`, and a branch in
  `shunt.engine.tariff.engine._price_component`.
* **A new validation rule** subclasses `shunt.engine.vee.rules.ValidationRule`
  and is added to `DEFAULT_RULES` or passed explicitly.
* **A new command** is one entry in `shunt.cli.args.COMMANDS` and a function in
  a `commands_*` module. If it does more than print, the work belongs in a
  service.
* **A new feed file** is one `FileSpec` in `shunt.ingest.spec` and a reader.
* **A new package** is one entry in `DEPENDS_ON`, which makes its
  dependencies a decision someone reviews.
