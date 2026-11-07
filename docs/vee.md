# Validate, estimate, edit

VEE is the stage between the head-end system and the bill. It runs in that
order and the order matters:

1. **Validation** must see raw data, or a rule believes an estimate.
2. **Estimation** must run before edits, or an interpolation overwrites a
   hand-entered value.
3. **Editing** runs last, because a human looking at the estimated series is
   the final authority.

`shunt.engine.vee.pipeline.run_vee` returns every intermediate series — raw,
validated, estimated, final — so a reviewer can see what each stage did.

## Rules

A rule never deletes or changes a value. It marks intervals `SUSPECT` and
writes a diagnostic; deciding what to put in their place is estimation's job.
Rules see the original series, not each other's output, so one rule marking an
interval cannot hide it from the next.

| rule | flags | notes |
|---|---|---|
| `vee.missing` | intervals the head-end never sent | nothing to downgrade |
| `vee.negative` | negative values on an import channel | export and net channels exempt |
| `vee.capacity` | intervals implying more kW than the connection can deliver | needs a declared capacity; energy is averaged over the interval, demand compared as read, reactive not checked |
| `vee.spike` | values above a multiple of the local mean | export channels exempt: generation is zero half the day |
| `vee.flatline` | runs of identical non-zero values | a stuck register |
| `vee.zero_run` | long runs of exact zero | reported only, not downgraded; a gap ends a run |

Rules work interval by interval, so a 23- or 25-hour day is validated like any
other. A run (flatline, zero run) is found wherever it lies, including one
that starts at the first interval or ends at the last. A value whose
neighbours average zero is not judged by the spike rule: any multiple of zero
is zero, so every reading after an idle spell would otherwise be flagged.
Flagging only ever lowers an interval's quality; an interval that is already
missing stays missing.

## Estimation

Four methods, with a fallback when the first cannot run:

* **linear** — interpolate between the last good value before the gap and the
  first after it. Cannot fill a gap at either end of a series.
* **previous_day** — the same local time of day, one day earlier. Across a
  daylight transition that is 23 or 25 hours back, not 24; an hour that the
  spring transition skipped has no same time yesterday, so the fallback runs.
* **profile** — the average of the same local time of day across a supplied
  history.

"Local" is `EstimationPolicy.zone`, UTC unless set. The command line sets it to
the zone the calendar is read in (`--zone`).
* **zero** — for channels where a gap really does mean nothing happened.

Two rules are absolute: an estimate never overwrites a billable interval, and
a gap longer than the policy's limit (96 intervals by default) is left alone.
The limit is inclusive: a gap of exactly 96 intervals is filled. A gap that
touches either end of the series is left alone unless the policy allows edges,
and even then interpolation cannot fill it, having only one neighbour, so the
fallback method has to.
A month of missing data is an operational problem, not an arithmetic one, and
`EstimationResult.skipped` says exactly what was left.

Every filled interval is marked `ESTIMATED`. Downstream, that makes the
determinant estimated, which makes the invoice estimated, which puts a line on
the printed bill saying so.

## Edits

An edit is a human overruling the meter: a channel, an instant, a value, an
author and a reason. Applying the same edit twice produces the same series. An
edit for an interval the series does not contain is *rejected*, not ignored —
it usually means the wrong period was loaded, and silently dropping it would
leave the operator believing a correction was made. An edit whose instant is
not the start of an interval is rejected for the same reason.

An edited value is marked `EDITED` by default, or `ESTIMATED` if the edit says
so. It can never be marked `ACTUAL`: a value typed in by a person is not a
measurement.

Edits are applied in the order given, so a later edit to the same interval
wins. `EditResult.changes` records each one with the value and quality it
replaced; when two edits land on one interval, the second one's previous value
is the first one's, which is how the record shows it was overruled. The
diagnostics `vee.edit_applied` and `vee.edit_rejected` are written in the same
order, carrying the author, the reason and the before and after values, and
the `vee` report lists them.

## Reading the result

```sh
python -m shunt --data examples/sample_utility vee M-1002:1 --month 2026-01
```

prints the rules that triggered, the gaps that were filled and by which
method, and the quality of the series afterwards.
