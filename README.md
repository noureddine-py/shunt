# shunt

A metering, tariff, billing and settlement engine for an electricity
distributor, in pure Python with **no third-party runtime dependencies**.

`shunt` takes what a utility actually has — a pile of interval data from a
head-end system, a few cumulative register reads, a published rate sheet, a
time-of-use calendar and a network model — and produces what it actually
needs: validated series, billing determinants, invoices, and a settlement
statement that reconciles against the supply point.

```
feed (CSV)  ->  ingest  ->  series  ->  VEE  ->  determinants  ->  rating  ->  invoice
                                    \                                    \
                                     ->  analysis                         ->  settlement
```

## Quick start

```sh
python -m pip install -e ".[dev]"     # or: make install
python -m shunt --data examples/sample_utility describe
python -m shunt --data examples/sample_utility bill --from 2026-01-01 --to 2026-01-16
python -m shunt --data examples/sample_utility invoice AG-3001 --month 2026-01
```

As a library:

```python
from datetime import date

from shunt import BillingPeriod, DirectorySource, Quantity, load_feed, run_billing, settle_feeder

feed = load_feed(DirectorySource("examples/sample_utility"))
period = BillingPeriod(date(2026, 1, 1), date(2026, 1, 16))

for invoice in run_billing(feed, period).invoices:
    print(invoice.describe())

statement = settle_feeder(feed, "F-01", period.start_on, period.end_on, Quantity("1600"))
print(statement.describe())
```

The names exported from `shunt` are the supported API; the packages behind
them are free to move.

## What it does

**Ingest.** Thirteen CSV tables, described once in `src/shunt/ingest/spec.py`, read by
a strict RFC 4180 parser that reports the physical line of every problem.
Cross-file checks (a meter whose site does not exist, a tariff version that is
not in force when its agreement starts) are collected as diagnostics rather
than raised one at a time.

**Interval series.** A dense, immutable structure: a gap is an interval marked
missing, not an absent index. Series are stamped in UTC and grouped in local
time, so a day is 23, 24 or 25 hours long and the totals still add up. Quality
travels with the arithmetic — the sum of an actual interval and an estimated
one is estimated.

**VEE.** Validate, estimate, edit, in that order. Six rules — missing data,
negative import, spikes against the local mean, flatlines, long zero runs and
connection capacity — mark intervals suspect without changing them. Estimation
then fills what policy allows (linear, previous day, historic profile) and
never touches a gap longer than its limit. Manual edits run last and are
recorded.

**Tariffs.** Fixed, energy, inclining/declining block, demand with ratchets and
minimums, reactive energy against a power-factor threshold, export credits and
minimum bills — all effective-dated, so a period that straddles a rate change
is split and rated against both versions.

**Billing.** Periods on monthly, quarterly or fixed-day cycles; proration on
three bases; charge lines rounded exactly once; percentage and per-unit taxes,
compound or not; adjustments, rebills and cancel-and-rebill.

**Settlement.** Standard load profiles for sites without interval metering,
loss factors by feeder and voltage, reconciliation of a supply point against
the customers behind it, and residual allocation on three bases.

**Analysis and reports.** Average day shapes, median-absolute-deviation
anomaly detection, benchmarking within a customer class, coincidence and
diversity factors, and plain-text renderings of all of it.

## Layout

```
src/shunt/
  core/       errors, quantities, money, time, identifiers, diagnostics, configuration
  domain/     sites, meters, channels, accounts, agreements, tariffs, calendars, readings,
              and the Feed that holds them
  engine/     the computations; none of them reads a file or prints
    series/     the interval series, its arithmetic, aggregation and gaps
    vee/        validation rules, estimation methods, edits, the pipeline
    derive/     consumption from reads, demand and ratchets, netting, losses
    tariff/     rate spans, calendar periods, blocks, proration, the rating engine
    billing/    periods, charge lines, taxes, invoices, rebills
    settlement/ profiles, allocation, reconciliation, statements
    analysis/   load shapes, anomalies, benchmarks, coincidence
  services/   the use cases over a feed: measure a channel, bill a period, settle a feeder
  ingest/     CSV feed files in
  report/     text and JSON out
  cli/        the `shunt` command line
tests/        the same layout, plus the architecture, public-API and end-to-end checks
```

Each package may import only what [the dependency graph](docs/architecture.md#the-dependency-graph)
allows, and `tests/test_architecture.py` checks every module against it.

## Conventions

* **Half-open ranges** everywhere: `[start, end)`. A billing period's `end_on`
  is the first day of the next period, never the last day of this one.
* **Decimal, never float.** Values enter through `to_decimal`, which converts
  floats via `str` so a rate of `0.1` is `0.1`.
* **Round once**, at the point a product becomes a charge line. Rates carry six
  decimal places; money carries the currency's minor unit.
* **Quality only gets worse.** Nothing promotes an estimate back to a
  measurement.

## Development

```sh
make install       # editable install with the dev tools
make test          # pytest
make lint          # compileall and ruff
make typecheck     # mypy
make coverage      # pytest under coverage, with the floor CI enforces
make bill          # bill the sample feed
make feed          # regenerate examples/sample_utility
```

The sample feed under `examples/sample_utility` is generated by
`examples/build_sample_feed.py` and checked in, so the CLI and the tests work
straight after an install, with no data to fetch. The generator is deterministic; CI regenerates it and
fails if the result differs.

Documentation is in [`docs/`](docs): [architecture](docs/architecture.md),
[the feed format](docs/feed-format.md), [tariffs](docs/tariffs.md),
[VEE](docs/vee.md), [settlement](docs/settlement.md) and
[the command line](docs/cli.md).
