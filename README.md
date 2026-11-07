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
python -m shunt --data examples/sample_utility describe
python -m shunt --data examples/sample_utility bill --from 2026-01-01 --to 2026-01-16
python -m shunt --data examples/sample_utility invoice AG-3001 --month 2026-01
```

As a library:

```python
from datetime import date

from shunt.billing import BillingOptions, BillingPeriod, run_billing
from shunt.ingest import DirectorySource, load_feed

feed = load_feed(DirectorySource("examples/sample_utility"))
run = run_billing(feed, BillingPeriod(date(2026, 1, 1), date(2026, 1, 16)), BillingOptions())
for invoice in run.invoices:
    print(invoice.describe())
```

## What it does

**Ingest.** Thirteen CSV tables, described once in `shunt/ingest/spec.py`, read by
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

| package | what lives there |
|---|---|
| `shunt/core` | identifiers, diagnostics, registries, delimited-text IO |
| `shunt/model` | sites, meters, channels, accounts, agreements, tariffs, calendars, readings |
| `shunt/series` | the interval series, its arithmetic, aggregation and gaps |
| `shunt/derive` | consumption from reads, demand, netting, losses |
| `shunt/tariff` | calendars, rate spans, blocks, proration, the rating engine |
| `shunt/ingest` | file specs, coercion, readers, the feed catalogue |
| `shunt/vee` | validation rules, estimation methods, edits, the pipeline |
| `shunt/billing` | periods, charge lines, taxes, invoices, rebills, the runner |
| `shunt/settlement` | profiles, allocation, reconciliation, statements |
| `shunt/analysis` | load shapes, anomalies, benchmarks, coincidence |
| `shunt/report` | tables and the documents built from them |
| `shunt/cli` | the `shunt` command line |

Each layer depends only on the ones above it in that table.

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
make test          # pytest
make lint          # compileall
make bill          # bill the sample feed
make feed          # regenerate examples/sample_utility
```

The sample feed under `examples/sample_utility` is generated by
`examples/build_sample_feed.py` and checked in, so the CLI and the tests work
straight from a clone. The generator is deterministic; CI regenerates it and
fails if the result differs.

Documentation is in [`docs/`](docs): [architecture](docs/architecture.md),
[the feed format](docs/feed-format.md), [tariffs](docs/tariffs.md),
[VEE](docs/vee.md), [settlement](docs/settlement.md) and
[the command line](docs/cli.md).
