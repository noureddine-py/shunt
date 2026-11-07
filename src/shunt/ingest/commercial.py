"""Reading accounts, cycles, agreements and the network model."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal

from shunt.core.registry import Registry
from shunt.core.textio import read_records
from shunt.errors import IngestError
from shunt.model.account import Account, BillingCycle
from shunt.model.agreement import Agreement
from shunt.model.enums import CustomerClass, CycleKind, ServiceVoltage
from shunt.model.network import Feeder, LossFactors, NetworkModel, Substation

from .coerce import (
    field_date,
    field_decimal,
    field_enum,
    field_id,
    field_int,
    field_text,
    located,
    optional_date,
    optional_decimal,
    reject_duplicates,
)
from .spec import spec_for

__all__ = ["parse_cycles", "parse_accounts", "parse_agreements", "parse_network", "parse_losses", "DEFAULT_CYCLE"]

#: Used when an account names no cycle, so a minimal feed still bills.
DEFAULT_CYCLE = BillingCycle("MONTHLY-1", CycleKind.MONTHLY, anchor_day=1)


def parse_cycles(text: str) -> tuple[BillingCycle, ...]:
    """Read ``cycles.csv``."""

    spec = spec_for("cycles")
    _, rows = read_records(text, required=spec.required)
    cycles: list[BillingCycle] = []
    for row in rows:
        with located(row):
            cycles.append(
                BillingCycle(
                    code=field_text(row, "cycle_code"),
                    kind=field_enum(row, "kind", CycleKind.parse, CycleKind.MONTHLY),
                    anchor_day=field_int(row, "anchor_day", 1),
                    length_days=field_int(row, "length_days", 30),
                )
            )
    reject_duplicates([(cycle.code, row.line) for cycle, row in zip(cycles, rows)], "cycle_code")
    return tuple(cycles)


def parse_accounts(
    text: str,
    cycles: Sequence[BillingCycle] = (),
) -> tuple[Account, ...]:
    """Read ``accounts.csv``, resolving each account's billing cycle."""

    spec = spec_for("accounts")
    _, rows = read_records(text, required=spec.required)
    by_code: Mapping[str, BillingCycle] = {cycle.code: cycle for cycle in cycles}
    accounts: list[Account] = []
    for row in rows:
        cycle_code = row.optional("cycle_code")
        if cycle_code is None:
            cycle = DEFAULT_CYCLE
        else:
            normalised = field_id(row, "cycle_code", "cycle code")
            if normalised not in by_code:
                raise IngestError(
                    "account names a cycle that is not defined",
                    line=row.line,
                    cycle_code=cycle_code,
                    known=sorted(by_code)[:5],
                )
            cycle = by_code[normalised]
        with located(row):
            accounts.append(
                Account(
                    account_id=field_text(row, "account_id"),
                    name=field_text(row, "name", ""),
                    customer_class=field_enum(
                        row, "customer_class", CustomerClass.parse, CustomerClass.RESIDENTIAL
                    ),
                    currency=field_text(row, "currency", "USD"),
                    cycle=cycle,
                    tax_zone=field_text(row, "tax_zone", "DEFAULT"),
                    opened_on=optional_date(row, "opened_on"),
                    closed_on=optional_date(row, "closed_on"),
                )
            )
    reject_duplicates([(account.account_id, row.line) for account, row in zip(accounts, rows)], "account_id")
    return tuple(accounts)


def parse_agreements(text: str) -> tuple[Agreement, ...]:
    """Read ``agreements.csv``."""

    spec = spec_for("agreements")
    _, rows = read_records(text, required=spec.required)
    agreements: list[Agreement] = []
    for row in rows:
        meters = row.optional("meter_ids")
        with located(row):
            agreements.append(
                Agreement(
                    agreement_id=field_text(row, "agreement_id"),
                    account_id=field_text(row, "account_id"),
                    site_id=field_text(row, "site_id"),
                    tariff_code=field_text(row, "tariff_code"),
                    start_on=field_date(row, "start_on"),
                    end_on=optional_date(row, "end_on"),
                    contracted_demand_kw=optional_decimal(row, "contracted_demand_kw"),
                    ratchet_percent=optional_decimal(row, "ratchet_percent"),
                    power_factor_target=optional_decimal(row, "power_factor_target"),
                    meter_ids=tuple(part.strip() for part in meters.split("|") if part.strip()) if meters else (),
                )
            )
    reject_duplicates(
        [(agreement.agreement_id, row.line) for agreement, row in zip(agreements, rows)],
        "agreement_id",
    )
    _check_overlaps(agreements)
    return tuple(agreements)


def _check_overlaps(agreements: Sequence[Agreement]) -> None:
    by_site: dict[str, list[Agreement]] = {}
    for agreement in agreements:
        by_site.setdefault(agreement.site_id, []).append(agreement)
    for site_id, group in by_site.items():
        ordered = sorted(group, key=lambda a: a.start_on)
        for earlier, later in zip(ordered, ordered[1:]):
            if earlier.overlaps(later):
                raise IngestError(
                    "two agreements cover the same site at the same time",
                    site_id=site_id,
                    first=earlier.agreement_id,
                    second=later.agreement_id,
                )


def parse_network(text: str) -> NetworkModel:
    """Read ``network.csv`` into a :class:`~shunt.model.network.NetworkModel`."""

    spec = spec_for("network")
    _, rows = read_records(text, required=spec.required)
    substations: Registry[str, Substation] = Registry("substation")
    feeders: Registry[str, Feeder] = Registry("feeder")
    for row in rows:
        with located(row):
            substation_id = field_text(row, "substation_id")
            key = field_id(row, "substation_id", "substation id")
            if key not in substations:
                substations.add(
                    key,
                    Substation(
                        substation_id=substation_id,
                        name=field_text(row, "substation_name", ""),
                        voltage=field_enum(
                            row,
                            "substation_voltage",
                            ServiceVoltage.parse,
                            ServiceVoltage.SUBTRANSMISSION,
                        ),
                    ),
                )
            feeder = Feeder(
                feeder_id=field_text(row, "feeder_id"),
                substation_id=substation_id,
                name=field_text(row, "name", ""),
                nominal_voltage=field_enum(row, "nominal_voltage", ServiceVoltage.parse, ServiceVoltage.PRIMARY),
                loss_percent=optional_decimal(row, "loss_percent"),
            )
            feeders.add(feeder.feeder_id, feeder)
    model = NetworkModel(substations, Registry("feeder"), LossFactors())
    for feeder in feeders:
        model.add_feeder(feeder)
    return model


def parse_losses(text: str) -> LossFactors:
    """Read ``losses.csv``: the loss percentage for each service voltage.

    These are the figures a site settles at when its feeder has none of its
    own, or when it is not on a feeder the network model knows.  A voltage
    the file does not list has no losses.
    """

    spec = spec_for("losses")
    _, rows = read_records(text, required=spec.required)
    entries: list[tuple[ServiceVoltage, Decimal]] = []
    for row in rows:
        with located(row):
            entries.append(
                (
                    field_enum(row, "voltage", ServiceVoltage.parse),
                    field_decimal(row, "loss_percent"),
                )
            )
    reject_duplicates([(voltage.label, row.line) for (voltage, _), row in zip(entries, rows)], "voltage")
    for (voltage, percent), row in zip(entries, rows):
        if not -100 < percent < 100:
            raise IngestError(
                "loss percent is out of range",
                line=row.line,
                voltage=voltage.label,
                value=str(percent),
            )
    return LossFactors(tuple(entries))
