"""Standard load profiles.

Not every site has an interval meter, but every site has to be settled against
a half-hourly wholesale market.  The answer the industry settled on is the
standard load profile: a normalised shape, one value per interval of a day,
per class of customer and kind of day.  A site's period consumption is spread
over the period using the shape, and the result is treated as if it had been
measured.

Shapes are held normalised — every day's values sum to one — so scaling a
shape by a period total gives energy directly.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from shunt.core.errors import SettlementError
from shunt.core.identity import normalise_id
from shunt.core.timeutil import TimeZoneSpec, minutes_of_day
from shunt.core.units import Unit, to_decimal
from shunt.domain.enums import DayType, ProfileClass
from shunt.domain.quality import Quality
from shunt.engine.series.frame import IntervalSeries

__all__ = ["LoadProfile", "ProfileLibrary", "flat_profile", "shape_series"]


@dataclass(frozen=True, slots=True)
class LoadProfile:
    """A normalised daily shape per kind of day."""

    code: str
    resolution_minutes: int = 30
    shapes: tuple[tuple[DayType, tuple[Decimal, ...]], ...] = field(default_factory=tuple)
    profile_class: ProfileClass = ProfileClass.DOMESTIC_UNRESTRICTED

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", normalise_id(self.code, "profile code"))
        if self.resolution_minutes <= 0 or 1440 % self.resolution_minutes:
            raise SettlementError("profile resolution must divide a day", code=self.code)
        if not self.shapes:
            raise SettlementError("profile has no shapes", code=self.code)
        expected = 1440 // self.resolution_minutes
        normalised: list[tuple[DayType, tuple[Decimal, ...]]] = []
        for day_type, values in self.shapes:
            if len(values) != expected:
                raise SettlementError(
                    "profile shape has the wrong number of intervals",
                    code=self.code,
                    day_type=day_type.label,
                    expected=expected,
                    found=len(values),
                )
            decimals = tuple(to_decimal(value) for value in values)
            if any(value < 0 for value in decimals):
                raise SettlementError("profile values must not be negative", code=self.code)
            total = sum(decimals, Decimal(0))
            if total == 0:
                raise SettlementError("profile shape sums to zero", code=self.code, day_type=day_type.label)
            normalised.append((day_type, tuple(value / total for value in decimals)))
        object.__setattr__(self, "shapes", tuple(normalised))

    @property
    def intervals_per_day(self) -> int:
        return 1440 // self.resolution_minutes

    @property
    def day_types(self) -> tuple[DayType, ...]:
        return tuple(day_type for day_type, _ in self.shapes)

    def shape_for(self, day_type: DayType) -> tuple[Decimal, ...]:
        for member, values in self.shapes:
            if member is day_type:
                return values
        for member, values in self.shapes:
            if member is DayType.WEEKDAY:
                return values
        raise SettlementError("profile has no usable shape", code=self.code, day_type=day_type.label)

    def peak_slot(self, day_type: DayType = DayType.WEEKDAY) -> int:
        shape = self.shape_for(day_type)
        return max(range(len(shape)), key=lambda index: shape[index])

    def describe(self) -> str:
        return f"{self.code} ({len(self.shapes)} day types at {self.resolution_minutes} min)"


def flat_profile(code: str = "FLAT", resolution_minutes: int = 30) -> LoadProfile:
    """A profile with no shape at all: every interval equal."""

    count = 1440 // resolution_minutes
    values = tuple(Decimal(1) for _ in range(count))
    return LoadProfile(
        code=code,
        resolution_minutes=resolution_minutes,
        shapes=tuple((day_type, values) for day_type in DayType),
    )


class ProfileLibrary:
    """The load profiles a deployment knows."""

    __slots__ = ("_profiles", "_default")

    def __init__(self, profiles: Iterable[LoadProfile] = (), default: LoadProfile | None = None) -> None:
        self._profiles: dict[str, LoadProfile] = {}
        for profile in profiles:
            self.add(profile)
        self._default = default or flat_profile()

    def add(self, profile: LoadProfile) -> LoadProfile:
        if profile.code in self._profiles:
            raise SettlementError("duplicate profile", code=profile.code)
        self._profiles[profile.code] = profile
        return profile

    def require(self, code: str) -> LoadProfile:
        wanted = normalise_id(code, "profile code")
        if wanted not in self._profiles:
            raise SettlementError("unknown profile", code=code, known=sorted(self._profiles))
        return self._profiles[wanted]

    def get(self, code: str | None) -> LoadProfile:
        if code is None:
            return self._default
        return self.require(code)

    def for_class(self, profile_class: ProfileClass) -> tuple[LoadProfile, ...]:
        return tuple(p for p in self._profiles.values() if p.profile_class is profile_class)

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(sorted(self._profiles))

    def __len__(self) -> int:
        return len(self._profiles)

    def __contains__(self, code: object) -> bool:
        return isinstance(code, str) and normalise_id(code, "profile code") in self._profiles


def shape_series(
    total: object,
    profile: LoadProfile,
    start: datetime,
    days: int,
    zone: TimeZoneSpec,
    day_types: Mapping[object, DayType] | None = None,
    quality: Quality = Quality.ESTIMATED,
) -> IntervalSeries:
    """Spread ``total`` over ``days`` local days using the profile's shape.

    ``start`` must be the start of a local day.  Each interval takes the
    shape's value for the local time it starts at, so across a daylight
    transition the 23-hour day skips the slots of the hour that never
    happened, the 25-hour day uses the repeated hour's slots twice, and the
    series ends exactly where the last local day does.  Laying a fixed day's
    worth of slots end to end instead moves every later interval an hour
    off the clock and runs the series an hour past (or short of) the period.

    Every value is marked estimated: a profiled series is a model of a site's
    consumption, not a measurement of it, and nothing downstream should be
    able to mistake the two.
    """

    amount = to_decimal(total)
    if days <= 0:
        raise SettlementError("cannot shape energy over a non-positive number of days", days=days)
    first_day = zone.local_date(start)
    if zone.day_start(first_day) != start:
        raise SettlementError(
            "a profiled series starts at the beginning of a local day",
            start=start.isoformat(),
            zone=zone.name,
        )
    step = timedelta(minutes=profile.resolution_minutes)
    shares: list[Decimal] = []
    for offset in range(days):
        current = first_day + timedelta(days=offset)
        day_type = (day_types or {}).get(current, DayType.WEEKEND if current.weekday() >= 5 else DayType.WEEKDAY)
        shape = profile.shape_for(day_type)
        cursor = zone.day_start(current)
        day_end = zone.day_start(current + timedelta(days=1))
        if (day_end - cursor) % step:
            raise SettlementError(
                "a local day is not a whole number of profile intervals",
                day=current.isoformat(),
                resolution=profile.resolution_minutes,
            )
        while cursor < day_end:
            shares.append(shape[minutes_of_day(zone.to_wall(cursor)) // profile.resolution_minutes])
            cursor += step
    total_share = sum(shares, Decimal(0))
    if total_share == 0:
        raise SettlementError("profile shares sum to zero", code=profile.code)
    # The last interval with a share takes whatever the divisions left
    # behind, so a shaped series always sums to exactly the total it was
    # given.  Settlement will not balance if it does not, and an interval the
    # shape says is empty should stay empty.
    last = max(index for index, share in enumerate(shares) if share > 0)
    values: list[Decimal] = []
    allocated = Decimal(0)
    for index, share in enumerate(shares):
        if index == last:
            values.append(amount - allocated)
            continue
        portion = amount * share / total_share
        allocated += portion
        values.append(portion)
    return IntervalSeries(
        start,
        profile.resolution_minutes,
        tuple(values),
        tuple(quality for _ in values),
        Unit.KWH,
    )


def compare_shapes(left: LoadProfile, right: LoadProfile, day_type: DayType = DayType.WEEKDAY) -> Decimal:
    """The total absolute difference between two shapes, in ``[0, 2]``."""

    if left.resolution_minutes != right.resolution_minutes:
        raise SettlementError("cannot compare profiles at different resolutions")
    first = left.shape_for(day_type)
    second = right.shape_for(day_type)
    return sum((abs(a - b) for a, b in zip(first, second)), Decimal(0))
