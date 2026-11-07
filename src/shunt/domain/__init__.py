"""The domain: what a distributor knows, and the readings its meters produce.

Sites, meters, channels, accounts, agreements, tariffs, calendars and the
network are the *reference data*; register reads and interval records are the
*meter data*.  :class:`ReferenceData` holds the first with its cross-checks,
and :class:`Feed` holds both.  Everything here is plain data with invariants;
nothing reads files or computes a bill.
"""

from .account import Account, BillingCycle
from .agreement import Agreement
from .calendar import (
    FLAT_PERIOD,
    CalendarLibrary,
    DaySchedule,
    Season,
    TouCalendar,
    TouWindow,
    flat_calendar,
)
from .channel import Channel
from .enums import (
    AdjustmentReason,
    ChannelKind,
    ChargeKind,
    CustomerClass,
    CycleKind,
    DayType,
    Direction,
    MeterStatus,
    PeriodKind,
    ProfileClass,
    ReadType,
    ServiceVoltage,
)
from .feed import Feed, group_intervals, group_reads
from .meter import Meter
from .network import Feeder, LossFactors, NetworkModel, Substation
from .quality import Quality, QualityMix, worst
from .reading import IntervalRecord, RegisterRead
from .reference import ReferenceData, build_reference
from .site import Site
from .tariff import (
    Block,
    BlockEnergyCharge,
    DemandCharge,
    EnergyCharge,
    ExportCredit,
    FixedCharge,
    MinimumCharge,
    RateComponent,
    ReactiveCharge,
    Tariff,
    TariffLibrary,
    TariffVersion,
)

__all__ = [
    "Account",
    "AdjustmentReason",
    "Agreement",
    "BillingCycle",
    "Block",
    "BlockEnergyCharge",
    "CalendarLibrary",
    "Channel",
    "ChannelKind",
    "ChargeKind",
    "CustomerClass",
    "CycleKind",
    "DaySchedule",
    "DayType",
    "DemandCharge",
    "Direction",
    "EnergyCharge",
    "ExportCredit",
    "FLAT_PERIOD",
    "Feed",
    "Feeder",
    "FixedCharge",
    "IntervalRecord",
    "LossFactors",
    "Meter",
    "MeterStatus",
    "MinimumCharge",
    "NetworkModel",
    "PeriodKind",
    "ProfileClass",
    "Quality",
    "QualityMix",
    "RateComponent",
    "ReactiveCharge",
    "ReadType",
    "ReferenceData",
    "RegisterRead",
    "Season",
    "ServiceVoltage",
    "Site",
    "Substation",
    "Tariff",
    "TariffLibrary",
    "TariffVersion",
    "TouCalendar",
    "TouWindow",
    "build_reference",
    "flat_calendar",
    "group_intervals",
    "group_reads",
    "worst",
]
