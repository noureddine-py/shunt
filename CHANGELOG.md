# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) loosely; a version is
tagged when a layer of the engine becomes usable on its own.

## Unreleased

### Layout (breaking: module paths change)

The package is reorganised around what each part is for; see
`docs/architecture.md`. Behaviour does not change: every command produces the
same output on the sample feed, and the same tests pass.

* The package lives under `src/`. Install it (`pip install -e ".[dev]"`)
  before running the CLI or the tests from a clone.
* **Top-level API.** `from shunt import load_feed, run_billing, settle_feeder,
  BillingPeriod, BillingOptions, MeterReader, ...` is the supported way in.
  Prefer it to the module paths below, which may move again.
* **Settlement is a library call.** `shunt.settle_feeder` does what the
  `settle` command did, which until now was the only way to run it.
* **One way to measure a channel.** `shunt.services.metering.MeterReader`
  lays a channel's records on the grid and runs VEE with that channel's
  settings. Billing and the CLI each had their own copy; both use it now.
* The import rules are a declared dependency graph in
  `tests/test_architecture.py` rather than a single ordered list, and the
  diagram in the architecture document is checked against it. Imports
  across packages are absolute; ruff refuses `from ..x import`.
* Tests mirror the source layout. Builders shared between tests are in
  `tests/builders.py`, not `conftest.py`.

Where things went:

| was | now |
|---|---|
| `shunt.errors`, `shunt.units`, `shunt.money`, `shunt.timeutil`, `shunt.config` | `shunt.core.errors`, `shunt.core.units`, ... |
| `shunt.core.textio` | `shunt.ingest.textio` |
| `shunt.model.*` | `shunt.domain.*` |
| `shunt.model.calendarspec` | `shunt.domain.calendar` |
| `shunt.ingest.catalog.Feed` | `shunt.domain.feed.Feed` |
| `shunt.ingest.readings.group_reads`, `group_intervals` | `shunt.domain.feed` |
| `shunt.ingest.reference` | `shunt.domain.reference` |
| `shunt.tariff.schedule.TariffLibrary` | `shunt.domain.tariff.TariffLibrary` |
| `shunt.tariff.calendar.CalendarLibrary`, `flat_calendar`, `FLAT_PERIOD` | `shunt.domain.calendar` |
| `shunt.series`, `vee`, `derive`, `tariff`, `billing`, `settlement`, `analysis` | `shunt.engine.series`, `shunt.engine.vee`, ... |
| `shunt.billing.runner` | `shunt.services.billing` |
| `shunt.ingest.readings.series_for_channel` | `shunt.services.metering.series_for_channel` |

### Fixes

* Cross-file checks run by `load_feed` now reach `Feed.diagnostics`; an empty
  log passed to `ReferenceData.validate` was being swapped for a new one, so
  `validate` reported a clean feed whatever the reference data said. The
  sample feed's tariffs now start before the agreements that use them.
* Errors raised while loading a feed name the file, and errors raised by the
  model while building a record name its line. Duplicate accounts, cycles and
  agreements are refused by the reader, and every duplicate error lists the
  lines the repeated identifier appears on.
* Feed files are decoded strictly: a UTF-8 byte-order mark is dropped (it broke
  a quoted first header), undecodable bytes are an `IngestError` naming the
  file and line instead of a `UnicodeDecodeError` traceback, and the command
  line takes `--encoding` for feeds that are not UTF-8.
* `NaN` and `Infinity` are refused in every numeric column. They parsed as
  `Decimal` and reached billing, where the first comparison raised
  `InvalidOperation` with no hint of the line.
* Tariff rates and minimum-bill amounts are read as numbers by the ingest
  layer, so a bad one is an `IngestError` naming its column and line; a bad
  number inside a `blocks` entry was a bare `decimal.InvalidOperation`.
* An explicit zero is no longer read as a missing value: a channel
  `multiplier` of `0` was silently billed as `1`, and a
  `power_factor_threshold` of `0` became `0.95`. Both are now refused by the
  model, with the line.
* Identifiers are normalised the same way by the readers and the model.
  Readers grouped and looked up codes with `strip().upper()` while the model
  collapses inner whitespace to `_`, so holidays filed under `TOU RES` never
  reached calendar `TOU_RES`, and a cycle or substation code with a space
  could not be found at all.
* `parse_intervals` refuses two rows for one channel and start, a row whose
  length is not the channel's resolution and a row that starts between
  interval boundaries, naming the lines. Duplicates were only caught later,
  when a series was built, with no line, and an off-grid row was silently
  moved into the interval that contained it.
* `vee.zero_run` reports a run of zeroes wherever it starts. It only compared
  each interval with zero, not the one before it, so a run that followed a
  non-zero reading was never reported; only a run at the very start of a
  series was.
* `vee.capacity` turns energy into power using the series' own resolution
  (it assumed 30 minutes when no channel was given, flagging an hourly series
  at half the connection's rating), compares demand readings in kW directly
  instead of dividing the limit by four on a 15-minute demand channel, scales
  Wh and MWh channels, and leaves reactive channels alone.
* `vee.negative` no longer flags net channels, whose readings are negative
  whenever the site exports.
* The `vee` command runs the pipeline with the channel's settings, as billing
  does. It used the defaults, so on an export channel it reported every
  sunny afternoon as a spike and showed the estimates that would replace it.
* `previous_day` and `profile` estimation work in local time, given
  `EstimationPolicy.zone`: the same time yesterday is 23 or 25 hours back
  across a daylight transition, and profile slots are local times of day.
  Both shifted by an hour after a transition before. The command line passes
  `--zone`.
* An `Edit` can no longer be marked `ACTUAL`, and `apply_edits` rejects an
  edit stamped between two interval boundaries instead of applying it to the
  interval that contains the instant.
* Edits leave an audit trail: `EditResult.changes` records what each applied
  edit replaced, the `vee.edit_applied` diagnostic carries the author, reason
  and before and after values, diagnostics follow the order the edits were
  given rather than listing every applied edit before every rejected one, and
  the VEE report has an edits section.
* Residual allocation gives the rounding difference to the last site that
  carries a weight, not the last site: on the profiled-only basis a metered
  site that came last was handed a share. A net-exporting site weighs zero on
  the consumption basis instead of a negative amount, and a site listed twice
  is refused.
* A reconciliation in which nothing was delivered but customers were metered
  is out of tolerance, with an undefined residual share. The share used to be
  reported as 0%, so such a statement was publishable. A negative delivered
  figure is refused.
* Profiled series follow the local clock across daylight transitions. They
  laid a fixed 24 hours of slots per day end to end, so after a transition
  every interval was an hour off and a month's series ran an hour past (or
  short of) the month. Rounding is absorbed by the last interval the shape
  weights, and a shaped series must start at a local midnight.
* Settlement statements record data gaps (sites whose energy is not fully
  known) and are not publishable while they have any. `settle` treated
  missing intervals as zero consumption and skipped sites with no interval
  data without a word, so a month with half its data missing could reconcile
  inside tolerance and be published. It now takes each site over the days it
  was connected and lists every gap.
* Anomaly detection compares whole local days only, per 24 hours. Days only
  partly inside the series were scored on their partial totals, and the 23-
  and 25-hour days on theirs, so a flat load flagged the first day of any
  series not aligned to local midnight, and both transition days, every year.
* When the median absolute deviation is zero, anomaly scores fall back to the
  mean absolute deviation and the threshold still applies. Every day off the
  median used to be flagged with a fixed score of 999, whatever the threshold.
* Benchmarks rank ties together and give a site alone in its group no
  percentile (it was reported at the 100th, so in its class's top decile).
  The `benchmark` command leaves out sites with no usable data in the period,
  which used to be ranked on their zeros, and exits 1 when none have any.
* The command line writes errors to standard error rather than standard
  output, and a `--month` outside the calendar (`0000-01`, `9999-12`) is a
  one-line error instead of a `ValueError` traceback. `run` takes an
  `errors` stream.
* `anomalies` over a period with fewer than seven whole days of complete data
  says that it could not judge them and exits 1. It reported "0 days, nothing
  above 3.5 deviations" and exited 0, which reads as a clean result.
* `--format json` for `describe`, `validate`, `bill`, `invoice` and `settle`:
  one document on standard output with sorted keys and every figure as a
  plain-notation string, built by `shunt.report.jsondoc`.
* `losses.csv` supplies loss percentages by service voltage, which a feed had
  no way to give, and a feeder with a blank `loss_percent` now defers to it
  instead of settling at zero losses (`Feeder.loss_percent` is `None` until
  measured).
* The billing run listing has a `data` column naming the worst quality behind
  each invoice that was not billed on measured data, and its footer counts
  them. A month billed entirely on missing data listed like any other.
* Each percentage tax is charged on the lines it applies to. A table with VAT
  on everything and a levy on energy only charged the levy on the fixed
  charge too (a 5% levy on 100 fixed + 200 energy came to 15.00, not 10.00).
* When a tariff version changes inside a billing period, the demand charge and
  the thresholds of a period-basis block are shared between the spans by days.
  Each span used to be charged the full demand (billed twice) and granted the
  full first block.
* A fixed charge stated per billing period is billed once for a period the
  agreement covers in full, whatever the month's length: 30.00 a month was
  31.00 in January and 28.00 in February. Partly covered periods are prorated
  by `BillingOptions.proration_basis`: `none`, `nominal_days` (default),
  `calendar_days` or the new `billing_period`.
* The energy between two register reads taken on the same day is billed on
  that day. It fell into no period at all.
* A register drop that would need more than half the dial to unwind as a
  rollover (9990 -> 9980, a misread) is flagged `rollover_doubtful` and its
  span is `suspect`, so the invoice is reviewed instead of billing about
  99,990 kWh as measured.
* `Adjustment.taxable` is honoured: adjustments default to untaxed and were
  taxed anyway, so a rebill difference, which already includes tax, was taxed
  a second time. `ChargeLine` gains `tax_exempt`.
* `allocate` splits a negative amount as the mirror image of the positive one
  (-1.00 over 1:2 was [-0.34, -0.66]; it is now [-0.33, -0.67]).
* Money rounds and prints to ISO 4217 minor units: three places for KWD, BHD,
  OMR, JOD, IQD, LYD and TND, none for KRW, CLP, ISK and the other zero-decimal
  currencies. Everything not listed used to get two.
* `TimeZoneSpec.day_start` handles zones that spring forward at midnight: the
  day begins at the jump instead of raising "wall time does not exist".
* `to_decimal` refuses NaN and infinity, so a non-finite number is rejected
  wherever it enters, not only in feed columns.
* Development: ruff and mypy run in CI and are pinned in the `dev` extra,
  branch coverage is measured with a 90% floor, CI actions are pinned to
  commit SHAs with a read-only token, and `tests/test_layering.py` enforces
  the import direction in CONTRIBUTING.md. Two tests that expected any
  `Exception` now expect the domain error.

## 0.6.0

* Plain-text reports for invoices, data quality and settlement statements.
* Command line: `describe`, `validate`, `channels`, `vee`, `bill`, `invoice`,
  `determinants`, `settle`, `shape`, `anomalies`, `benchmark`.
* `python -m shunt` entry point, and documentation under `docs/`.

## 0.5.0

* Settlement: standard load profiles, residual allocation on three bases,
  reconciliation against a supply point, versioned statements.
* Analysis: load shapes, median-absolute-deviation anomaly detection,
  benchmarking within a customer class, coincidence and diversity factors.

## 0.4.0

* Billing: periods for monthly, quarterly and fixed-day cycles; charge lines;
  percentage, per-unit and compound taxes; adjustments; invoices; rebills.
* The billing runner, which takes a feed and a period and produces invoices.

## 0.3.0

* Ingest for the twelve-table CSV feed, and the sample utility it ships with.
* VEE: six validation rules, four estimation methods, manual edits.

## 0.2.0

* Derivation: consumption from register reads including rollover, demand with
  ratchets, import/export netting, distribution losses.
* Tariffs: effective-dated versions, time-of-use calendars, block structures,
  demand ratchets, reactive charges, export credits, minimum bills.
* The rating engine, and the determinants it is priced against.

## 0.1.0

* Core: identifiers, diagnostics, registries, RFC 4180 delimited text.
* Model: sites, meters, channels, accounts, agreements, readings, quality.
* The interval series and its arithmetic, aggregation and gap analysis.
