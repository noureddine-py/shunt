# Settlement

Billing asks what one customer owes. Settlement asks whether the energy the
network delivered can be accounted for by the customers behind it.

## Losses

Energy metered at a customer's terminals is less than the energy bought on
their behalf, because the wires in between lose some. `shunt.engine.derive.losses`
grosses metered energy up by a loss factor, taken from the site's feeder when
the feeder has a measured loss figure and from the voltage table
(`losses.csv`) otherwise. Billing uses the metered figure; settlement uses the
grossed-up one. Keeping the two apart is the whole point of the module.

## Profiles

A site without an interval meter still has to settle half-hourly. The industry
answer is the standard load profile: a normalised shape, one value per
interval of a day, per class of customer and kind of day. The site's period
consumption is spread over the period using the shape.

Shapes are held normalised, so scaling by a period total gives energy
directly, and the last interval of a shaped series that the shape gives any
weight absorbs the rounding — a shaped series always sums to exactly the total
it was given, or settlement does not balance, and a slot the shape leaves
empty stays empty.

A shape is a day of local wall-clock slots, and a shaped series follows the
local clock: each interval takes the slot for the local time it starts at. The
23-hour spring day skips the slots of the hour that never happened, the
25-hour autumn day uses the repeated hour's slots twice, and the series ends
exactly where the last local day ends. A shaped series must start at a local
midnight.

Every shaped value is marked `ESTIMATED`. A profiled series is a model of a
site's consumption, not a measurement of it.

## Reconciliation

`shunt.engine.settlement.reconcile` compares three figures:

* **delivered** — what the network measured at the supply point;
* **accounted** — the sum of the customers' metered energy;
* **losses** — the difference the loss factors explain.

What is left is the **residual**: theft, unmetered supply, meter error, and
whatever the loss factors did not capture. A run whose residual share is
outside tolerance (0.5% by default) is investigated, not published.

The residual share is the residual divided by what was delivered. When nothing
was delivered but customers were metered, the share is undefined
(`residual_share` is `None`) and the run is outside tolerance: a supply-point
meter that read zero is a fault, not a perfect reconciliation. A negative
delivered figure is refused outright.

A reconciliation is only as good as the customer figures in it. A site whose
series still has missing or suspect intervals after VEE, or that has no
interval data at all, is a **data gap**: its figure understates what it drew,
so the residual overstates what is unaccounted for, and spreading that
residual would bill the other sites for the missing data. A statement records
its gaps (`SettlementStatement.data_gaps`, each a site and a reason) and is not
publishable while it has any, however small the residual looks.

## Allocation

The residual has to go somewhere. Which sites carry it is a policy:

* `consumption` — pro rata, the usual default;
* `equal` — evenly, regardless of size;
* `profiled_only` — entirely on the profiled sites, on the argument that the
  interval-metered figures are the ones we trust.

On the consumption basis a site's weight is its metered energy; a site that
exported more than it imported weighs nothing rather than a negative amount,
which would hand it a share of the opposite sign and inflate everyone else's.
If no site carries any weight (all idle, or no profiled sites on the
profiled-only basis) the whole residual is left unallocated and the statement
is not publishable.

The allocation is computed so the parts add back to the residual exactly, on
every basis and whatever its sign: the last site that carries a weight absorbs
the rounding difference, so a site exempt from the residual never receives a
sliver of it. A site listed twice, under any spelling of its id, is refused.

## Statements

A `SettlementStatement` is the published result: the reconciliation, the
allocation, and a fingerprint of the inputs so a later run can be shown to
have used the same data. Statements are immutable; a corrected run produces a
new version with the same id.

```sh
python -m shunt --data examples/sample_utility \
    settle F-01 --delivered 1600 --from 2026-01-01 --to 2026-01-16
```

takes each site's energy over the days it was connected, lists the sites with
incomplete data under "incomplete data", and exits non-zero when the statement
is not publishable.

The command is a thin wrapper over `shunt.settle_feeder`, which a program can
call directly:

```python
from datetime import date

from shunt import DirectorySource, Quantity, SettlementOptions, load_feed, settle_feeder

feed = load_feed(DirectorySource("examples/sample_utility"))
statement = settle_feeder(
    feed, "F-01", date(2026, 1, 1), date(2026, 1, 16), Quantity("1600"),
    SettlementOptions(tolerance="0.01"),
)
if not statement.is_publishable:
    for site_id, reason in statement.data_gaps:
        print(site_id, reason)
```
