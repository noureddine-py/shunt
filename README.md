# shunt

A metering, tariff, billing and settlement engine for an electricity
distributor, in pure Python with **no third-party runtime dependencies**.

```
feed (CSV)  ->  ingest  ->  series  ->  VEE  ->  determinants  ->  rating
```

## What it does today

**Interval series.** A dense, immutable structure: a gap is an interval marked
missing, not an absent index. Series are stamped in UTC and grouped in local
time, so a day is 23, 24 or 25 hours long and the totals still add up.

**Tariffs.** Fixed, energy, block, demand with ratchets and minimums, reactive
energy, export credits and minimum bills — all effective-dated, so a period
that straddles a rate change is split and rated against both versions.

**Ingest.** Twelve CSV tables, described once in `shunt/ingest/spec.py`, read
by a strict RFC 4180 parser that reports the physical line of every problem.

**VEE.** Validate, estimate, edit, in that order, with quality flags that only
ever get worse.

## Layout

| package | what lives there |
|---|---|
| `shunt/core` | identifiers, diagnostics, registries, delimited-text IO |
| `shunt/model` | sites, meters, channels, accounts, agreements, tariffs, calendars |
| `shunt/series` | the interval series, its arithmetic, aggregation and gaps |
| `shunt/tariff` | calendars, rate spans, blocks, proration, the rating engine |
| `shunt/derive` | consumption from reads, demand, netting, losses |
| `shunt/ingest` | file specs, coercion, readers, the feed catalogue |
| `shunt/vee` | validation rules, estimation methods, edits, the pipeline |

## Conventions

* **Half-open ranges** everywhere: `[start, end)`.
* **Decimal, never float.**
* **Round once**, at the point a product becomes a charge line.
* **Quality only gets worse.** Nothing promotes an estimate back to a
  measurement.

## Development

```sh
make test
make lint
```
