# The command line

```
shunt [--data DIR] [--encoding ENC] [--zone ZONE] [--currency CUR] [--resolution MIN]
      [--format text|json] [-v] <command>
```

`--data` is the feed directory (default `.`). `--encoding` is the text
encoding its files are written in (default `utf-8`); a file that is not valid
in it is reported with its name and line, not read with replacement
characters. `--zone` overrides the time zone
the calendar is read in; the zones that ship with the engine are `UTC`,
`NA_EASTERN`, `NA_CENTRAL`, `NA_PACIFIC`, `EU_CENTRAL` and `AU_EASTERN`.

Commands that work over a period take either `--month YYYY-MM` or both
`--from` and `--to`. Ranges are half-open: `--from 2026-01-01 --to 2026-02-01`
is the whole of January.

`-v` may be given before or after the command.

## Commands

| command | what it does | exit code |
|---|---|---|
| `describe` | what the feed contains; `-v` adds the file format | 0 |
| `validate` | every diagnostic from the load | 1 if any are errors |
| `channels` | interval channels and the share of usable data | 1 if none matched |
| `vee CHANNEL` | the VEE pipeline over one channel, stage by stage | 0 |
| `bill` | bill every agreement in the period; `--detail` prints each invoice, and the `data` column names the worst quality behind any invoice not billed entirely on measured data | 1 if any were skipped |
| `invoice AGREEMENT` | one invoice in full | 1 if it could not be billed |
| `determinants AGREEMENT` | the quantities a bill would be rated on | 0 |
| `settle FEEDER --delivered KWH` | reconcile a feeder, listing sites with incomplete data | 1 if not publishable |
| `shape SITE` | the average day of a site | 1 if no whole days |
| `anomalies SITE` | whole local days that do not look like the others, compared per 24 hours so the daylight-transition days are not flagged for their length | 1 if there are too few whole days to judge |
| `benchmark` | rank sites with usable data against others of their class; ties share a rank, and a site alone in its class has no percentile | 1 if no site has usable data |

An error inside the engine is printed as one line on standard error, with the
context that locates it, and exits 2. Pass `-v` to re-raise it with a
traceback.

## JSON output

`--format json` makes `describe`, `validate`, `bill`, `invoice` and `settle`
write one JSON document to standard output instead of a report; the exit codes
are the same. Any other command refuses the flag with exit 2 rather than
printing text a program would fail to parse.

The documents are meant to be diffed and parsed:

* keys are sorted, so the same inputs give the same bytes;
* every figure is a string in plain notation (`"7775.67"`, `"0.138500"`),
  because most JSON parsers would read a number as a binary float. Read them
  back with `Decimal(text)`. Counts and line numbers are integers;
* money is `{"amount": ..., "currency": ...}`, energy and power
  `{"value": ..., "unit": ...}`, and figures keep their full precision, so the
  shares of a settlement add back to its residual exactly;
* dates are ISO 8601, and a missing value is `null`.

An error is still one line on standard error, so standard output is either a
whole document or empty.

```sh
python -m shunt --data examples/sample_utility --format json \
    bill --month 2026-01 > january.json
```

## Examples

```sh
# what is in the feed
python -m shunt --data examples/sample_utility describe

# bill January, printing each invoice
python -m shunt --data examples/sample_utility bill --month 2026-01 --detail

# why is this bill estimated?
python -m shunt --data examples/sample_utility vee M-1002:1 --month 2026-01

# what would this agreement be rated on?
python -m shunt --data examples/sample_utility determinants AG-3001 --month 2026-01

# does the feeder reconcile?
python -m shunt --data examples/sample_utility \
    settle F-01 --delivered 1600 --from 2026-01-01 --to 2026-01-16
```

## Scripting

Every command writes to the stream it is given, so the entry point is usable
from a test or another program. Errors go to `errors` when it is given, and to
the same stream otherwise:

```python
import io

from shunt.cli.main import run

stream, errors = io.StringIO(), io.StringIO()
code = run(["--data", "examples/sample_utility", "describe"], stream, errors)
```
