"""Resolving which tariff version applies to which days of a period.

Rating never assumes one tariff version covers a whole bill.  A period is cut
into spans, one per version in force, and each span is rated on its own days
and its own determinants.  A tariff library holds the published tariffs and
hands out the spans.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from shunt.core.errors import TariffError
from shunt.core.registry import Registry
from shunt.core.timeutil import days_between
from shunt.model.agreement import Agreement
from shunt.model.tariff import Tariff, TariffVersion

__all__ = ["RateSpan", "TariffLibrary", "spans_for", "spans_for_agreement"]


@dataclass(frozen=True, slots=True)
class RateSpan:
    """A run of days rated against one tariff version."""

    start_on: date
    end_on: date
    version: TariffVersion
    tariff_code: str

    def __post_init__(self) -> None:
        if self.end_on <= self.start_on:
            raise TariffError(
                "rate span is empty",
                start_on=self.start_on.isoformat(),
                end_on=self.end_on.isoformat(),
            )

    @property
    def days(self) -> int:
        return days_between(self.start_on, self.end_on)

    @property
    def currency(self) -> str:
        return self.version.currency

    def contains(self, day: date) -> bool:
        return self.start_on <= day < self.end_on

    def describe(self) -> str:
        return f"{self.tariff_code} {self.start_on.isoformat()}..{self.end_on.isoformat()} ({self.days} days)"


class TariffLibrary:
    """Published tariffs, addressed by code."""

    __slots__ = ("_tariffs",)

    def __init__(self, tariffs: Iterable[Tariff] = ()) -> None:
        self._tariffs: Registry[str, Tariff] = Registry("tariff")
        for tariff in tariffs:
            self._tariffs.add(tariff.code, tariff)

    def add(self, tariff: Tariff, replace: bool = False) -> Tariff:
        return self._tariffs.add(tariff.code, tariff, replace=replace)

    def require(self, code: str) -> Tariff:
        return self._tariffs.require(code.strip().upper())

    def get(self, code: str) -> Tariff | None:
        return self._tariffs.get(code.strip().upper())

    @property
    def codes(self) -> tuple[str, ...]:
        return self._tariffs.keys()

    def for_class(self, customer_class) -> tuple[Tariff, ...]:
        return tuple(tariff for tariff in self._tariffs if tariff.customer_class is customer_class)

    def __contains__(self, code: object) -> bool:
        return isinstance(code, str) and code.strip().upper() in self._tariffs

    def __len__(self) -> int:
        return len(self._tariffs)

    def __iter__(self):
        return iter(self._tariffs)


def spans_for(tariff: Tariff, start: date, end: date) -> tuple[RateSpan, ...]:
    """Cut ``[start, end)`` into one span per tariff version in force."""

    return tuple(
        RateSpan(span_start, span_end, version, tariff.code)
        for span_start, span_end, version in tariff.versions_between(start, end)
    )


def spans_for_agreement(
    agreement: Agreement,
    tariff: Tariff,
    start: date,
    end: date,
) -> tuple[RateSpan, ...]:
    """Spans for the part of ``[start, end)`` the agreement is responsible for.

    An agreement that starts or ends inside the period clips the range before
    the tariff versions are consulted, so a customer is never billed a standing
    charge for days before they took supply.
    """

    if agreement.tariff_code != tariff.code:
        raise TariffError(
            "agreement is not on this tariff",
            agreement_id=agreement.agreement_id,
            expected=agreement.tariff_code,
            found=tariff.code,
        )
    clipped = agreement.clipped_to(start, end)
    if clipped is None:
        return ()
    return spans_for(tariff, clipped[0], clipped[1])
