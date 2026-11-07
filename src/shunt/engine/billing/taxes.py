"""Taxes and levies.

Two shapes cover almost every jurisdiction the engine has met: a percentage of
some subset of the bill, and a fixed amount per unit of energy.  Both are
effective-dated and scoped to a tax zone, and a percentage tax may be
*compound*, meaning it is charged on the other taxes as well as on the energy.

Compound taxes are applied in declaration order, so a table that lists a state
tax before a city tax makes the city tax fall on the state tax and not the
other way round.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from shunt.core.errors import BillingError
from shunt.core.identity import normalise_id
from shunt.core.money import Money, RoundingMode
from shunt.core.units import Quantity, Unit, to_decimal
from shunt.domain.enums import ChargeKind

from .charges import ChargeLine

__all__ = ["TaxRule", "TaxTable", "apply_taxes", "TaxOutcome"]


@dataclass(frozen=True, slots=True)
class TaxRule:
    """One tax, either a percentage of a base or an amount per unit."""

    code: str
    description: str = ""
    percent: Decimal | None = None
    per_kwh: Decimal | None = None
    tax_zone: str = "DEFAULT"
    applies_to: tuple[ChargeKind, ...] = field(default_factory=tuple)
    compound: bool = False
    effective_from: date | None = None
    effective_to: date | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", normalise_id(self.code, "tax code"))
        object.__setattr__(self, "tax_zone", normalise_id(self.tax_zone, "tax zone"))
        if (self.percent is None) == (self.per_kwh is None):
            raise BillingError("a tax is either a percentage or a per-unit amount", code=self.code)
        for name in ("percent", "per_kwh"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, to_decimal(value))
        if self.percent is not None and self.percent < 0:
            raise BillingError("tax percentage must not be negative", code=self.code)
        if self.compound and self.percent is None:
            raise BillingError("only a percentage tax can be compound", code=self.code)
        if (
            self.effective_from is not None
            and self.effective_to is not None
            and self.effective_to <= self.effective_from
        ):
            raise BillingError("tax rule ends on or before it starts", code=self.code)

    @property
    def is_percentage(self) -> bool:
        return self.percent is not None

    def covers(self, day: date) -> bool:
        if self.effective_from is not None and day < self.effective_from:
            return False
        return self.effective_to is None or day < self.effective_to

    def applies_to_kind(self, kind: ChargeKind) -> bool:
        if not self.applies_to:
            return kind.is_taxable
        return kind in self.applies_to

    def describe(self) -> str:
        basis = f"{self.percent}%" if self.is_percentage else f"{self.per_kwh}/kWh"
        return f"{self.code} {basis} in {self.tax_zone}"


class TaxTable:
    """The tax rules a deployment knows, in declaration order."""

    __slots__ = ("_rules",)

    def __init__(self, rules: Iterable[TaxRule] = ()) -> None:
        self._rules: list[TaxRule] = list(rules)

    def add(self, rule: TaxRule) -> TaxRule:
        self._rules.append(rule)
        return rule

    def rules_for(self, tax_zone: str, day: date) -> tuple[TaxRule, ...]:
        wanted = normalise_id(tax_zone, "tax zone")
        return tuple(
            rule
            for rule in self._rules
            if rule.tax_zone in (wanted, "DEFAULT") and rule.covers(day)
        )

    @property
    def rules(self) -> tuple[TaxRule, ...]:
        return tuple(self._rules)

    def __len__(self) -> int:
        return len(self._rules)

    def __iter__(self):
        return iter(self._rules)


@dataclass(frozen=True, slots=True)
class TaxOutcome:
    """The tax lines produced for one invoice, and the bases used.

    ``base`` is everything at least one rule applies to. Each percentage rule is
    charged on its own subset of that (the lines its ``applies_to`` names), plus
    the earlier taxes when it is compound.
    """

    lines: tuple[ChargeLine, ...]
    base: Money
    total: Money

    @property
    def is_zero(self) -> bool:
        return self.total.is_zero

    def describe(self) -> str:
        return f"{len(self.lines)} tax lines on {self.base.format()} = {self.total.format()}"


def _rule_base(rule: TaxRule, lines: Sequence[ChargeLine], currency: str) -> Money:
    base = Money.zero(currency)
    for line in lines:
        if line.is_taxable and rule.applies_to_kind(line.kind):
            base = base + line.signed_amount
    return base


def apply_taxes(
    lines: Sequence[ChargeLine],
    table: TaxTable,
    tax_zone: str,
    day: date,
    energy_kwh: Decimal | None = None,
    currency: str = "USD",
    rounding: str = RoundingMode.HALF_EVEN,
) -> TaxOutcome:
    """Produce the tax lines for a set of charge lines."""

    rules = table.rules_for(tax_zone, day)
    base = Money.zero(currency)
    for line in lines:
        covered = not rules or any(rule.applies_to_kind(line.kind) for rule in rules)
        if covered and line.is_taxable:
            base = base + line.signed_amount

    tax_lines: list[ChargeLine] = []
    running = Money.zero(currency)
    sequence = (max((line.sequence for line in lines), default=0)) + 1

    for rule in rules:
        if rule.percent is not None:
            # Each rule is charged on the lines it applies to, not on everything
            # some rule in the table applies to: an energy-only levy must not
            # fall on the fixed charge just because VAT does.
            subject = _rule_base(rule, lines, currency)
            if rule.compound:
                subject = subject + running
            amount = (subject * (rule.percent / Decimal(100))).rounded(rounding)
            quantity = None
        else:
            if energy_kwh is None or rule.per_kwh is None:
                raise BillingError("a per-unit tax needs a billed energy figure", code=rule.code)
            amount = Money(rule.per_kwh * energy_kwh, currency).rounded(rounding)
            quantity = Quantity(energy_kwh, Unit.KWH)
        if amount.is_zero:
            continue
        tax_lines.append(
            ChargeLine(
                sequence=sequence,
                code=rule.code,
                kind=ChargeKind.TAX,
                description=rule.description or rule.code,
                amount=amount,
                quantity=quantity,
                detail=(rule.describe(),),
            )
        )
        sequence += 1
        running = running + amount

    return TaxOutcome(tuple(tax_lines), base, running)
