# Tariffs and rating

## The shape of a tariff

A `Tariff` is a code and a list of `TariffVersion`s. A version is a set of
components in force for a span of days. Versions may not overlap, and only the
last may be open-ended.

Rating a billing period starts by cutting it into **rate spans**, one per
version in force, using `shunt.engine.tariff.schedule.spans_for_agreement`. Each span
is rated on its own days and its own determinants; the results are merged, and
only the *last* version's minimum charge governs — a customer is not charged
two monthly minimums because their tariff changed on the 15th.

The same rule holds for everything else a tariff states *per billing period*.
Each span carries its share of the period's days, and the demand charge and
the thresholds of a `basis="period"` block are scaled by it: a 100 kW peak at
10/kW across a change on the 16th of a 31-day month is billed 15/31 and 16/31
of 1,000, not 1,000 twice, and the first 100 kWh block is split 48.39/51.61
between the spans rather than granted to each. Per-day charges, per-unit
energy and `basis="day"` blocks already follow the span's own days.

## Determinants

`Determinants` is what a tariff is priced against:

| field | meaning |
|---|---|
| `days` | days billed in this span |
| `energy` | import energy by time-of-use period |
| `export` | export energy by period |
| `demand` | demand by period |
| `overall_demand` | the highest rolling demand in the span |
| `reactive` | reactive energy |
| `quality` | the worst quality behind any of it |

A tariff with no time-of-use structure gets a single period named `ALL`.

## Components

**Fixed.** Per day (`basis="day"`) or per period. A per-period charge is
billed exactly once for a billing period the agreement covers in full, however
many days the period has: a 30.00 monthly charge is 30.00 in January and in
February. When a rate change splits the period, the spans share it by days.

Only a period the agreement covers in part — a move-in or move-out — is
prorated, and how is a policy (`BillingOptions.proration_basis`): `none`
(bill the whole charge), `nominal_days` (a 30-day month, the default),
`calendar_days` (the length of the calendar month the period starts in) or
`billing_period` (the length of the billing period itself). Twenty days of a
31-day January at 30.00 a month is 30.00, 20.00, 19.35 and 19.35
respectively.

**Energy.** A price per kWh, optionally restricted to one period.

**Block.** Tiers, each with a ceiling and a rate, the last unbounded. With
`basis="day"` the thresholds are multiplied by the days billed, so a short
first bill does not push a customer into a higher tier.

**Demand.** A price per kW of *billing* demand, which is not the measured
demand. Three things can lift it, in this order:

1. the **ratchet** — at least *n*% of the highest demand in a trailing window
   of months;
2. the tariff's **minimum kW**;
3. the agreement's **contracted capacity**.

Each can only raise the figure, and each records a note that appears on the
invoice.

**Reactive.** At a target power factor `t`, a customer may draw
`active × tan(acos t)` of reactive energy for free; only the excess is
charged.

**Export credit.** A positive rate, rendered as a credit and subtracted from
the bill.

**Minimum.** Applied after everything else: if the charges come to less than
the floor, a top-up line makes up the difference.

## Worked example

The `IND-TOU` tariff in the sample feed, over 15 days of January:

```
SC    15 days at 12.500000 USD                       187.50
ON    14245.758 kWh at 0.118000 USD/kWh            1,681.00
MID   12248.939 kWh at 0.089000 USD/kWh            1,090.16
OFF   29264.052 kWh at 0.062000 USD/kWh            1,814.37
DEM   190.030 kW at 14.750000 USD/kW               2,802.95
EXP   2084.130 kWh at 0.048000 USD/kWh              -100.04
```

The three energy lines come from one series split by the `TOU-STD` calendar;
the demand line from a thirty-minute rolling window over the same series.
