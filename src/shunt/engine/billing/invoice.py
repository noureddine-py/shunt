"""Invoices.

An invoice is a frozen document: an account, a period, an ordered set of
charge lines and the totals that follow from them.  Nothing in it is
recomputed on access except the sums, so an invoice that has been produced
once always renders the same way.

:class:`InvoiceBuilder` is the mutable half — it collects rated charges,
adjustments and taxes in the order the regulator expects them and hands back
an :class:`Invoice` at the end.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from shunt.core.errors import BillingError
from shunt.core.hashing import short_fingerprint
from shunt.core.identity import normalise_id
from shunt.core.money import Money, RoundingMode
from shunt.core.units import Quantity, Unit
from shunt.domain.account import Account
from shunt.domain.enums import ChargeKind
from shunt.domain.quality import Quality
from shunt.engine.tariff.components import RatedCharge

from .adjustments import Adjustment, adjustment_lines
from .charges import ChargeLine, energy_quantity, lines_from_charges, total_of
from .period import BillingPeriod
from .taxes import TaxTable, apply_taxes

__all__ = ["Invoice", "InvoiceBuilder", "invoice_number"]


def invoice_number(prefix: str, account_id: str, period: BillingPeriod, sequence: int = 1) -> str:
    """A stable, human-readable invoice identifier."""

    account = normalise_id(account_id, "account id")
    return f"{prefix.upper()}-{account}-{period.start_on.strftime('%Y%m%d')}-{sequence:03d}"


@dataclass(frozen=True, slots=True)
class Invoice:
    """A finished bill."""

    invoice_id: str
    account_id: str
    period: BillingPeriod
    lines: tuple[ChargeLine, ...]
    currency: str = "USD"
    issued_on: date | None = None
    due_on: date | None = None
    site_id: str = ""
    agreement_id: str = ""
    tariff_code: str = ""
    quality: Quality = Quality.ACTUAL
    notes: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(self, "account_id", normalise_id(self.account_id, "account id"))
        object.__setattr__(self, "currency", self.currency.strip().upper())
        if self.due_on is not None and self.issued_on is not None and self.due_on < self.issued_on:
            raise BillingError("invoice is due before it was issued", invoice_id=self.invoice_id)
        sequences = [line.sequence for line in self.lines]
        if len(set(sequences)) != len(sequences):
            raise BillingError("invoice has duplicate line numbers", invoice_id=self.invoice_id)

    @property
    def charge_lines(self) -> tuple[ChargeLine, ...]:
        return tuple(line for line in self.lines if line.kind is not ChargeKind.TAX)

    @property
    def tax_lines(self) -> tuple[ChargeLine, ...]:
        return tuple(line for line in self.lines if line.kind is ChargeKind.TAX)

    @property
    def net_total(self) -> Money:
        """Everything except tax."""

        return total_of(self.charge_lines, self.currency)

    @property
    def tax_total(self) -> Money:
        return total_of(self.tax_lines, self.currency)

    @property
    def total(self) -> Money:
        return total_of(self.lines, self.currency)

    @property
    def energy(self) -> Quantity:
        return Quantity(energy_quantity(self.lines), Unit.KWH)

    @property
    def is_estimated(self) -> bool:
        """True when any figure on the bill was not measured."""

        return not self.quality.is_measured or any(line.is_estimated for line in self.lines)

    @property
    def line_count(self) -> int:
        return len(self.lines)

    @property
    def days(self) -> int:
        return self.period.days

    def line(self, code: str) -> ChargeLine | None:
        wanted = code.strip().upper()
        for line in self.lines:
            if line.code == wanted:
                return line
        return None

    def lines_of(self, kind: ChargeKind) -> tuple[ChargeLine, ...]:
        return tuple(line for line in self.lines if line.kind is kind)

    def fingerprint(self) -> str:
        """A digest of the figures, used to detect a changed rerun."""

        return short_fingerprint(
            self.invoice_id,
            self.account_id,
            self.period.label,
            tuple((line.code, line.amount.amount) for line in self.lines),
        )

    def with_notes(self, *notes: str) -> Invoice:
        return Invoice(
            invoice_id=self.invoice_id,
            account_id=self.account_id,
            period=self.period,
            lines=self.lines,
            currency=self.currency,
            issued_on=self.issued_on,
            due_on=self.due_on,
            site_id=self.site_id,
            agreement_id=self.agreement_id,
            tariff_code=self.tariff_code,
            quality=self.quality,
            notes=self.notes + tuple(notes),
        )

    def describe(self) -> str:
        marker = " (estimated)" if self.is_estimated else ""
        return (
            f"{self.invoice_id} {self.account_id} {self.period.label} "
            f"{self.total.format()}{marker}"
        )


class InvoiceBuilder:
    """Collects charges, adjustments and taxes into one invoice."""

    __slots__ = (
        "account_id",
        "period",
        "currency",
        "rounding",
        "prefix",
        "_lines",
        "_notes",
        "site_id",
        "agreement_id",
        "tariff_code",
        "_quality",
    )

    def __init__(
        self,
        account: Account | str,
        period: BillingPeriod,
        currency: str | None = None,
        rounding: str = RoundingMode.HALF_EVEN,
        prefix: str = "INV",
    ) -> None:
        if isinstance(account, Account):
            self.account_id = account.account_id
            self.currency = (currency or account.currency).upper()
        else:
            self.account_id = normalise_id(account, "account id")
            self.currency = (currency or "USD").upper()
        self.period = period
        self.rounding = rounding
        self.prefix = prefix
        self.site_id = ""
        self.agreement_id = ""
        self.tariff_code = ""
        self._lines: list[ChargeLine] = []
        self._notes: list[str] = []
        self._quality = Quality.ACTUAL

    def for_agreement(self, agreement_id: str, site_id: str, tariff_code: str) -> InvoiceBuilder:
        self.agreement_id = normalise_id(agreement_id, "agreement id")
        self.site_id = normalise_id(site_id, "site id")
        self.tariff_code = normalise_id(tariff_code, "tariff code")
        return self

    def add_rated(self, charges: Sequence[RatedCharge]) -> InvoiceBuilder:
        self._lines.extend(lines_from_charges(charges, self.rounding, len(self._lines) + 1))
        for charge in charges:
            self._quality = self._quality.combine(charge.quality)
        return self

    def add_lines(self, lines: Iterable[ChargeLine]) -> InvoiceBuilder:
        for line in lines:
            self._lines.append(line.with_sequence(len(self._lines) + 1))
        return self

    def add_adjustments(self, adjustments: Sequence[Adjustment]) -> InvoiceBuilder:
        self._lines.extend(
            adjustment_lines(adjustments, len(self._lines) + 1, self.rounding, self.currency)
        )
        return self

    def add_taxes(self, table: TaxTable, tax_zone: str, day: date | None = None) -> InvoiceBuilder:
        """Apply the tax table; must be called after every other line is in."""

        if any(line.kind is ChargeKind.TAX for line in self._lines):
            raise BillingError("taxes have already been applied", account_id=self.account_id)
        outcome = apply_taxes(
            self._lines,
            table,
            tax_zone,
            day or self.period.last_day,
            energy_kwh=energy_quantity(self._lines),
            currency=self.currency,
            rounding=self.rounding,
        )
        self._lines.extend(outcome.lines)
        return self

    def note(self, text: str) -> InvoiceBuilder:
        if text:
            self._notes.append(text)
        return self

    def mark_quality(self, quality: Quality) -> InvoiceBuilder:
        self._quality = self._quality.combine(quality)
        return self

    @property
    def running_total(self) -> Money:
        return total_of(self._lines, self.currency)

    def build(self, sequence: int = 1, issued_on: date | None = None, due_days: int = 21) -> Invoice:
        if not self._lines:
            raise BillingError("an invoice needs at least one line", account_id=self.account_id)
        issued = issued_on or self.period.end_on
        from datetime import timedelta

        return Invoice(
            invoice_id=invoice_number(self.prefix, self.account_id, self.period, sequence),
            account_id=self.account_id,
            period=self.period,
            lines=tuple(
                line.with_sequence(index) for index, line in enumerate(self._lines, start=1)
            ),
            currency=self.currency,
            issued_on=issued,
            due_on=issued + timedelta(days=due_days),
            site_id=self.site_id,
            agreement_id=self.agreement_id,
            tariff_code=self.tariff_code,
            quality=self._quality,
            notes=tuple(self._notes),
        )


def combined_total(invoices: Iterable[Invoice], currency: str = "USD") -> Money:
    """The sum of several invoices, for an account-level statement."""

    total = Money.zero(currency)
    for invoice in invoices:
        if invoice.currency != currency:
            raise BillingError("invoices are in more than one currency", found=invoice.currency)
        total = total + invoice.total
    return total


def estimated_share(invoices: Iterable[Invoice]) -> Decimal:
    """The share of invoices in a run that carry estimated data."""

    items = list(invoices)
    if not items:
        return Decimal(0)
    estimated = sum(1 for invoice in items if invoice.is_estimated)
    return Decimal(estimated) / Decimal(len(items))
