# The feed format

A feed is a directory of CSV files, one per table. Six are mandatory:
`sites.csv`, `meters.csv`, `channels.csv`, `accounts.csv`, `agreements.csv`
and `tariffs.csv`; the rest are optional and default to empty.

Files are UTF-8 unless the loader is told otherwise (`DirectorySource(root,
encoding=...)`, or `--encoding` on the command line), and a leading byte-order
mark is ignored. Bytes that are not valid in the encoding are an error naming
the file and line. Files are RFC 4180: fields may be quoted, a doubled quote inside a quoted
field is a literal quote, and a newline inside quotes is data. Column names
are lower-cased on read; unknown columns are ignored; a missing required
column is reported before any row is parsed.

A file that cannot be loaded is reported with its name and the physical line
of the record at fault (`file=meters.csv, line=7`), including records whose
fields parse but which the model refuses, such as a meter removed before it was
installed. An identifier that appears on more than one row of `sites.csv`,
`meters.csv`, `channels.csv`, `accounts.csv`, `cycles.csv` or `agreements.csv`
is refused, and the error lists every line it was found on.

Identifiers are normalised on the way in: upper-cased, trimmed, internal
whitespace collapsed to `_`. `s-1`, `S-1` and ` s 1 ` are the same site.

## sites.csv

| column | required | notes |
|---|---|---|
| `site_id` | yes | |
| `name` | | |
| `customer_class` | | `residential`, `small_commercial`, `large_commercial`, `industrial`, `agricultural`, `streetlight` |
| `voltage` | | `secondary`, `primary`, `subtransmission`, `transmission` |
| `profile_class` | | settlement profile for non-interval sites |
| `feeder_id` | | must exist in `network.csv` if given |
| `connected_on`, `disconnected_on` | | half-open: `disconnected_on` is the first day *not* supplied |
| `floor_area_sqm` | | used by benchmarking |
| `unmetered_load_w` | | declared load for unmetered connections |
| `tags` | | `|`-separated |

## meters.csv, channels.csv

A meter belongs to a site for a window (`installed_on`, `removed_on`). A
channel belongs to a meter and describes one stream: what it measures
(`kind`), which way (`direction`), the `multiplier` that scales a raw reading,
the `register_digits` at which a cumulative register rolls over, and the
`resolution_minutes` of its interval data. **A channel with no
`resolution_minutes` is register-only** and will be billed from `reads.csv`.

## accounts.csv, cycles.csv, agreements.csv

An account is a billing relationship: a currency, a tax zone and a billing
cycle. A cycle is `monthly` on an anchor day of 1–28, `quarterly`, or
`fixed_days` with a length.

An agreement ties one account to one site on one tariff for a span of days.
Two agreements may not cover the same site at the same time; the loader checks
this and refuses the feed if they do.

## tariffs.csv

One row per **component**, not per tariff. Rows sharing a `tariff_code` and
`effective_from` make one version.

`component_kind` is one of `fixed`, `energy`, `block`, `demand`, `reactive`,
`minimum`, `credit`. Which other columns matter depends on it:

| kind | columns |
|---|---|
| `fixed` | `rate`, `basis` (`day` or `period`) |
| `energy` | `rate`, `tou_period` |
| `block` | `blocks`, `basis` (`period` or `day`), `tou_period` |
| `demand` | `rate`, `tou_period`, `ratchet_percent`, `minimum_kw` |
| `reactive` | `rate`, `power_factor_threshold` |
| `minimum` | `amount` |
| `credit` | `rate`, `tou_period` |

Block structures are written as `upper:rate` pairs separated by `|`, with `*`
for the final unbounded block:

```
500:0.1540|2000:0.1290|*:0.1120
```

A version with any `tou_period` must name a `calendar_code`.

## calendars.csv, holidays.csv

One row per window. A window is `[start_time, end_time)` in local wall time
and may wrap midnight. **The windows of one season and day type must tile the
whole day exactly** — no gaps and no overlaps — or the calendar is rejected.
Define `weekday`, `weekend` and `holiday` schedules; a day type with no
schedule falls back to `weekday`.

## reads.csv, intervals.csv

`reads.csv` holds cumulative register readings: one per channel per day at
most. A read that is lower than the one before it is treated as a rollover of
the register, using the channel's `register_digits`.

`intervals.csv` holds interval data. `duration_minutes` may be omitted, in
which case the channel's `resolution_minutes` is used — most head-end exports
do not state an interval length, because it is a property of the meter. When
it is given it must match the channel's resolution.

`start` is an ISO-8601 instant and must fall on an interval boundary (a
30-minute channel starts on :00 or :30). A stamp without an offset is read as
UTC. A feed written in local wall time without offsets cannot tell the two
01:00 hours of an autumn transition apart; they arrive as two rows for one
interval, and two rows for one channel and start are always refused, naming
both lines, rather than added together.
`quality` is `actual`, `estimated`, `edited`, `suspect` or `missing`. A value
must be a finite number: `nan` or `inf`, which some export tools write for a
reading they do not have, is refused with its line. Send the row with quality
`missing` instead, or leave it out.

## network.csv, losses.csv

`network.csv` lists feeders and the substations they leave, with a
`loss_percent` per feeder. `losses.csv` is the voltage table: one row per
service `voltage` (`secondary`, `primary`, `subtransmission`, `transmission`)
with its `loss_percent`.

A site's loss factor comes from its feeder when the feeder has a
`loss_percent`, and from the voltage table otherwise: when the site has no
feeder, when its feeder is not in `network.csv`, or when the feeder's
`loss_percent` is blank. A blank figure means the feeder's losses have not been
measured, which is not the same as `0`. A voltage the table does not list has
no losses.
