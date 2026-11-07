"""The reference data bundle and its cross-file checks.

Individual readers validate a row against itself.  Only once every file is
loaded can the engine check that a meter's site exists, that an agreement's
tariff has a version covering its start date, or that a time-of-use tariff
names a calendar that was actually supplied.  That is what lives here.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date

from shunt.core.diagnostics import DiagnosticLog
from shunt.core.identity import ChannelKey, normalise_id
from shunt.core.registry import Registry
from shunt.model.account import Account, BillingCycle
from shunt.model.agreement import Agreement
from shunt.model.calendarspec import TouCalendar
from shunt.model.channel import Channel
from shunt.model.meter import Meter
from shunt.model.network import NetworkModel
from shunt.model.site import Site
from shunt.model.tariff import Tariff
from shunt.tariff.calendar import CalendarLibrary
from shunt.tariff.schedule import TariffLibrary

__all__ = ["ReferenceData", "build_reference"]


@dataclass(slots=True)
class ReferenceData:
    """Everything the engine knows before a single reading is loaded."""

    sites: Registry[str, Site] = field(default_factory=lambda: Registry("site"))
    meters: Registry[str, Meter] = field(default_factory=lambda: Registry("meter"))
    accounts: Registry[str, Account] = field(default_factory=lambda: Registry("account"))
    cycles: Registry[str, BillingCycle] = field(default_factory=lambda: Registry("cycle"))
    agreements: Registry[str, Agreement] = field(default_factory=lambda: Registry("agreement"))
    tariffs: TariffLibrary = field(default_factory=TariffLibrary)
    calendars: CalendarLibrary = field(default_factory=CalendarLibrary)
    network: NetworkModel = field(default_factory=NetworkModel)

    # -- lookups ------------------------------------------------------
    def meters_for_site(self, site_id: str) -> tuple[Meter, ...]:
        wanted = normalise_id(site_id, "site id")
        return tuple(meter for meter in self.meters if meter.site_id == wanted)

    def channels_for_site(self, site_id: str) -> tuple[Channel, ...]:
        return tuple(channel for meter in self.meters_for_site(site_id) for channel in meter.channels)

    def channel(self, key: ChannelKey) -> Channel:
        return self.meters.require(key.meter_id).channel(key.channel_id)

    def agreements_for_account(self, account_id: str) -> tuple[Agreement, ...]:
        wanted = normalise_id(account_id, "account id")
        return tuple(a for a in self.agreements if a.account_id == wanted)

    def agreements_for_site(self, site_id: str) -> tuple[Agreement, ...]:
        wanted = normalise_id(site_id, "site id")
        return tuple(a for a in self.agreements if a.site_id == wanted)

    def agreement_on(self, site_id: str, day: date) -> Agreement | None:
        for agreement in self.agreements_for_site(site_id):
            if agreement.covers(day):
                return agreement
        return None

    def tariff_for(self, agreement: Agreement) -> Tariff:
        return self.tariffs.require(agreement.tariff_code)

    def calendar_for(self, tariff_code: str, day: date) -> TouCalendar:
        version = self.tariffs.require(tariff_code).version_on(day)
        return self.calendars.get(version.calendar_code)

    @property
    def is_empty(self) -> bool:
        return not (len(self.sites) or len(self.meters) or len(self.accounts))

    # -- validation ---------------------------------------------------
    def validate(self, log: DiagnosticLog | None = None) -> DiagnosticLog:
        """Check every reference that crosses a file boundary.

        The findings go into ``log`` when one is given.  It is compared with
        ``None`` rather than tested for truth: a log is falsy while it is
        empty, which is exactly when a caller hands one in to be filled.
        """

        diagnostics = log if log is not None else DiagnosticLog()
        for meter in self.meters:
            if meter.site_id not in self.sites:
                diagnostics.error(
                    "meter.unknown_site",
                    "meter is installed at a site that does not exist",
                    meter_id=meter.meter_id,
                    site_id=meter.site_id,
                )
            if not meter.channels:
                diagnostics.warning(
                    "meter.no_channels",
                    "meter has no channels and will never produce data",
                    meter_id=meter.meter_id,
                )
        for site in self.sites:
            if site.feeder_id and site.feeder_id not in self.network.feeders:
                diagnostics.warning(
                    "site.unknown_feeder",
                    "site names a feeder the network model does not define",
                    site_id=site.site_id,
                    feeder_id=site.feeder_id,
                )
        for agreement in self.agreements:
            if agreement.account_id not in self.accounts:
                diagnostics.error(
                    "agreement.unknown_account",
                    "agreement names an account that does not exist",
                    agreement_id=agreement.agreement_id,
                    account_id=agreement.account_id,
                )
            if agreement.site_id not in self.sites:
                diagnostics.error(
                    "agreement.unknown_site",
                    "agreement names a site that does not exist",
                    agreement_id=agreement.agreement_id,
                    site_id=agreement.site_id,
                )
            tariff = self.tariffs.get(agreement.tariff_code)
            if tariff is None:
                diagnostics.error(
                    "agreement.unknown_tariff",
                    "agreement names a tariff that does not exist",
                    agreement_id=agreement.agreement_id,
                    tariff_code=agreement.tariff_code,
                )
            elif not tariff.has_version_on(agreement.start_on):
                diagnostics.error(
                    "agreement.tariff_not_effective",
                    "no tariff version is in force on the day the agreement starts",
                    agreement_id=agreement.agreement_id,
                    tariff_code=agreement.tariff_code,
                    start_on=agreement.start_on.isoformat(),
                )
            for meter_id in agreement.meter_ids:
                if meter_id not in self.meters:
                    diagnostics.error(
                        "agreement.unknown_meter",
                        "agreement names a meter that does not exist",
                        agreement_id=agreement.agreement_id,
                        meter_id=meter_id,
                    )
        for published in self.tariffs:
            for version in published.versions:
                if version.calendar_code and version.calendar_code not in self.calendars:
                    diagnostics.error(
                        "tariff.unknown_calendar",
                        "tariff version names a calendar that was not supplied",
                        tariff_code=published.code,
                        calendar_code=version.calendar_code,
                    )
        for site in self.sites:
            if not self.agreements_for_site(site.site_id):
                diagnostics.info(
                    "site.no_agreement",
                    "site has no supply agreement and will not be billed",
                    site_id=site.site_id,
                )
        return diagnostics

    def describe(self) -> str:
        return (
            f"{len(self.sites)} sites, {len(self.meters)} meters, {len(self.accounts)} accounts, "
            f"{len(self.agreements)} agreements, {len(self.tariffs)} tariffs"
        )


def build_reference(
    sites: Iterable[Site] = (),
    meters: Iterable[Meter] = (),
    accounts: Iterable[Account] = (),
    agreements: Iterable[Agreement] = (),
    tariffs: Iterable[Tariff] = (),
    calendars: Sequence[TouCalendar] = (),
    cycles: Iterable[BillingCycle] = (),
    network: NetworkModel | None = None,
) -> ReferenceData:
    """Assemble a :class:`ReferenceData` from parsed collections."""

    data = ReferenceData(network=network or NetworkModel())
    for site in sites:
        data.sites.add(site.site_id, site)
    for meter in meters:
        data.meters.add(meter.meter_id, meter)
    for account in accounts:
        data.accounts.add(account.account_id, account)
    for cycle in cycles:
        data.cycles.add(cycle.code, cycle)
    for agreement in agreements:
        data.agreements.add(agreement.agreement_id, agreement)
    for tariff in tariffs:
        data.tariffs.add(tariff)
    if calendars:
        data.calendars = CalendarLibrary(calendars)
    return data
