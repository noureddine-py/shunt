"""Profiles, allocation, reconciliation and statements."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from shunt.core.errors import SettlementError
from shunt.core.units import Quantity
from shunt.domain.enums import DayType, ProfileClass
from shunt.domain.quality import Quality
from shunt.engine.settlement.allocation import AllocationBasis, allocate_residual
from shunt.engine.settlement.profile import (
    LoadProfile,
    ProfileLibrary,
    compare_shapes,
    flat_profile,
    shape_series,
)
from shunt.engine.settlement.reconcile import loss_adjusted_total, reconcile
from shunt.engine.settlement.statement import build_statement, total_settled
from tests.builders import instant

TOTALS = {"S-1": Quantity("600"), "S-2": Quantity("400")}


class TestProfiles:
    def test_shapes_are_normalised_on_construction(self):
        profile = LoadProfile(
            "P", resolution_minutes=720, shapes=((DayType.WEEKDAY, (Decimal(3), Decimal(1))),)
        )
        assert profile.shape_for(DayType.WEEKDAY) == (Decimal("0.75"), Decimal("0.25"))

    def test_a_shape_must_have_one_value_per_interval(self):
        with pytest.raises(SettlementError):
            LoadProfile("P", resolution_minutes=720, shapes=((DayType.WEEKDAY, (Decimal(1),)),))

    def test_a_zero_shape_is_refused(self):
        with pytest.raises(SettlementError):
            LoadProfile("P", 720, ((DayType.WEEKDAY, (Decimal(0), Decimal(0))),))

    def test_missing_day_types_fall_back_to_weekday(self):
        profile = LoadProfile("P", 720, ((DayType.WEEKDAY, (Decimal(1), Decimal(1))),))
        assert profile.shape_for(DayType.HOLIDAY) == profile.shape_for(DayType.WEEKDAY)

    def test_the_flat_profile_is_even(self):
        profile = flat_profile(resolution_minutes=60)
        assert profile.intervals_per_day == 24
        assert profile.peak_slot() == 0

    def test_shaping_spreads_a_total_and_marks_it_estimated(self, utc_zone):
        built = shape_series(240, flat_profile(resolution_minutes=60), instant(), 2, utc_zone)
        assert built.count == 48
        assert built.billable_total().value == Decimal(240)
        assert built.worst_quality() is Quality.ESTIMATED

    @staticmethod
    def _evening_profile(slots=4):
        """Everything in the half-hours from 18:00 local, nothing else."""

        shape = tuple(Decimal(1) if 36 <= slot < 36 + slots else Decimal(0) for slot in range(48))
        return LoadProfile("EVE", 30, ((DayType.WEEKDAY, shape), (DayType.WEEKEND, shape)))

    @pytest.mark.parametrize(("first", "count"), [(date(2026, 3, 8), 46), (date(2026, 11, 1), 50)])
    def test_shaping_follows_the_local_clock_across_a_transition(self, eastern_zone, first, count):
        start = eastern_zone.day_start(first)
        built = shape_series(100, self._evening_profile(), start, 1, eastern_zone)
        assert built.count == count
        assert built.end == eastern_zone.day_start(first + timedelta(days=1))
        busy = {eastern_zone.to_wall(i.start).strftime("%H:%M") for i in built if i.value}
        assert busy == {"18:00", "18:30", "19:00", "19:30"}
        assert built.total().value == Decimal(100)

    def test_a_shaped_month_ends_where_the_month_does(self, eastern_zone):
        start = eastern_zone.day_start(date(2026, 3, 1))
        built = shape_series(3100, flat_profile(), start, 31, eastern_zone)
        assert built.end == eastern_zone.day_start(date(2026, 4, 1))
        assert built.total().value == Decimal(3100)

    def test_shaping_starts_at_a_local_midnight(self, eastern_zone):
        with pytest.raises(SettlementError):
            shape_series(10, flat_profile(), instant(), 1, eastern_zone)

    def test_an_empty_slot_stays_empty_when_the_rounding_is_absorbed(self, utc_zone):
        built = shape_series(100, self._evening_profile(slots=3), instant(), 1, utc_zone)
        assert built.values[-1] == 0
        assert built.total().value == Decimal(100)

    def test_shaping_needs_at_least_one_day(self, utc_zone):
        with pytest.raises(SettlementError):
            shape_series(1, flat_profile(), instant(), 0, utc_zone)

    def test_the_library_looks_profiles_up(self):
        library = ProfileLibrary([flat_profile("P1")])
        assert library.require("p1").code == "P1"
        assert library.get(None).code == "FLAT"
        assert "P1" in library
        with pytest.raises(SettlementError):
            library.require("NOPE")

    def test_duplicate_profiles_are_refused(self):
        library = ProfileLibrary([flat_profile("P1")])
        with pytest.raises(SettlementError):
            library.add(flat_profile("P1"))

    def test_comparing_identical_shapes_gives_zero(self):
        assert compare_shapes(flat_profile("A"), flat_profile("B")) == Decimal(0)

    def test_profiles_carry_a_class(self):
        profile = LoadProfile(
            "P", 720, ((DayType.WEEKDAY, (Decimal(1), Decimal(1))),), ProfileClass.UNMETERED
        )
        assert profile.profile_class is ProfileClass.UNMETERED


class TestAllocation:
    def test_consumption_basis_shares_in_proportion(self):
        result = allocate_residual(Quantity("10"), TOTALS)
        assert result.share_for("S-1").allocated.value == Decimal(6)
        assert result.allocated_total.value == Decimal(10)
        assert result.is_balanced

    def test_equal_basis_splits_evenly(self):
        result = allocate_residual(Quantity("10"), TOTALS, AllocationBasis.EQUAL)
        assert result.share_for("S-2").allocated.value == Decimal(5)

    def test_profiled_only_puts_it_all_on_the_profiled_sites(self):
        result = allocate_residual(Quantity("10"), TOTALS, AllocationBasis.PROFILED_ONLY, profiled=["S-2"])
        assert result.share_for("S-1").allocated.is_zero
        assert result.share_for("S-2").allocated.value == Decimal(10)

    def test_zero_weights_leave_the_residual_unallocated(self):
        result = allocate_residual(Quantity("10"), TOTALS, AllocationBasis.PROFILED_ONLY)
        assert not result.is_balanced
        assert result.unallocated.value == Decimal(10)

    @pytest.mark.parametrize("basis", list(AllocationBasis))
    @pytest.mark.parametrize("residual", ["100", "-100", "0.001", "-7777.777777"])
    def test_shares_add_back_to_the_residual_exactly_on_every_basis(self, basis, residual):
        metered = {"S-1": Quantity("1"), "S-2": Quantity("1"), "S-3": Quantity("1"), "S-4": Quantity("5")}
        result = allocate_residual(Quantity(residual), metered, basis, profiled=["S-1", "S-2", "S-3"])
        assert result.is_balanced
        assert sum((share.allocated.value for share in result.shares), Decimal(0)) == Decimal(residual)

    def test_the_rounding_difference_never_lands_on_an_exempt_site(self):
        metered = {"P-1": Quantity("1"), "P-2": Quantity("1"), "P-3": Quantity("1"), "M-1": Quantity("5")}
        result = allocate_residual(
            Quantity("100"), metered, AllocationBasis.PROFILED_ONLY, profiled=["P-1", "P-2", "P-3"]
        )
        assert result.share_for("M-1").allocated.value == 0
        idle_last = {"S-1": Quantity("1"), "S-2": Quantity("2"), "S-3": Quantity("0")}
        consumption = allocate_residual(Quantity("100"), idle_last)
        assert consumption.share_for("S-3").allocated.value == 0

    def test_a_net_exporter_carries_no_share_of_the_residual(self):
        metered = {"S-1": Quantity("100"), "S-2": Quantity("-90")}
        result = allocate_residual(Quantity("10"), metered)
        assert result.share_for("S-1").allocated.value == Decimal(10)
        assert result.share_for("S-2").allocated.value == 0

    def test_two_spellings_of_one_site_are_refused(self):
        with pytest.raises(SettlementError):
            allocate_residual(Quantity("10"), {"S-1": Quantity("1"), "s-1 ": Quantity("2")})

    def test_allocation_needs_sites(self):
        with pytest.raises(SettlementError):
            allocate_residual(Quantity("10"), {})

    def test_basis_parsing(self):
        assert AllocationBasis.parse("pro-rata") is AllocationBasis.CONSUMPTION
        with pytest.raises(SettlementError):
            AllocationBasis.parse("lottery")


class TestReconciliation:
    def test_losses_are_taken_off_before_the_residual(self):
        result = reconcile(Quantity("1050"), TOTALS, {"S-1": Decimal("1.05"), "S-2": Decimal("1.05")})
        assert result.accounted.value == Decimal(1000)
        assert result.losses.value == Decimal("50.00")
        assert result.residual.value == Decimal("0.00")
        assert result.within_tolerance

    def test_an_unexplained_gap_falls_outside_tolerance(self):
        result = reconcile(Quantity("1100"), TOTALS)
        assert not result.within_tolerance
        assert result.residual_share > Decimal("0.05")

    def test_more_metered_than_delivered_is_a_shortfall(self):
        result = reconcile(Quantity("900"), TOTALS)
        assert result.is_shortfall

    def test_nothing_delivered_against_metered_sites_is_not_reconciled(self):
        result = reconcile(Quantity("0"), TOTALS)
        assert result.residual.value == Decimal(-1000)
        assert result.residual_share is None
        assert not result.within_tolerance
        assert "undefined" in result.describe()

    def test_nothing_delivered_and_nothing_metered_reconciles(self):
        result = reconcile(Quantity("0"), {"S-1": Quantity("0")})
        assert result.residual_share == 0 and result.within_tolerance

    def test_a_negative_delivered_figure_is_refused(self):
        with pytest.raises(SettlementError):
            reconcile(Quantity("-1000"), TOTALS)

    def test_loss_factors_must_be_positive(self):
        with pytest.raises(SettlementError):
            loss_adjusted_total(TOTALS, {"S-1": Decimal(0)})

    def test_tolerance_must_not_be_negative(self):
        with pytest.raises(SettlementError):
            reconcile(Quantity("1000"), TOTALS, tolerance="-0.1")


class TestStatement:
    def test_a_statement_reconciles_and_allocates(self):
        statement = build_statement("F-1", date(2026, 1, 1), date(2026, 2, 1), Quantity("1004"), TOTALS)
        assert statement.days == 31
        assert statement.residual.value == Decimal(4)
        assert statement.site_count == 2
        assert statement.settled_for("S-1").value == Decimal("602.4")
        assert total_settled(statement).value == Decimal(1004)

    def test_a_statement_with_a_data_gap_is_not_publishable_however_small_the_residual(self):
        gaps = [("s-2", "12 of 744 intervals missing or suspect")]
        statement = build_statement(
            "F-1", date(2026, 1, 1), date(2026, 2, 1), Quantity("1004"), TOTALS, data_gaps=gaps
        )
        assert statement.reconciliation.within_tolerance
        assert not statement.is_complete and not statement.is_publishable
        assert statement.data_gaps == (("S-2", "12 of 744 intervals missing or suspect"),)
        assert statement.superseded_by("rerun").data_gaps == statement.data_gaps

    def test_a_statement_for_a_feeder_that_delivered_nothing_is_not_publishable(self):
        statement = build_statement("F-1", date(2026, 1, 1), date(2026, 2, 1), Quantity("0"), TOTALS)
        assert not statement.is_publishable

    def test_a_statement_outside_tolerance_is_not_publishable(self):
        statement = build_statement("F-1", date(2026, 1, 1), date(2026, 2, 1), Quantity("1100"), TOTALS)
        assert not statement.is_publishable

    def test_versions_increment_without_changing_the_id(self):
        statement = build_statement("F-1", date(2026, 1, 1), date(2026, 2, 1), Quantity("1000"), TOTALS)
        superseded = statement.superseded_by("recalculated")
        assert superseded.version == 2
        assert superseded.statement_id == statement.statement_id
        assert superseded.notes == ("recalculated",)

    def test_the_fingerprint_covers_the_inputs(self):
        first = build_statement("F-1", date(2026, 1, 1), date(2026, 2, 1), Quantity("1000"), TOTALS)
        second = build_statement(
            "F-1", date(2026, 1, 1), date(2026, 2, 1), Quantity("1000"), {"S-1": Quantity("500"), "S-2": Quantity("500")}
        )
        assert first.fingerprint() != second.fingerprint()

    def test_an_unknown_site_is_an_error(self):
        statement = build_statement("F-1", date(2026, 1, 1), date(2026, 2, 1), Quantity("1000"), TOTALS)
        with pytest.raises(SettlementError):
            statement.settled_for("S-9")

    def test_a_statement_needs_sites_and_a_real_period(self):
        with pytest.raises(SettlementError):
            build_statement("F-1", date(2026, 1, 1), date(2026, 2, 1), Quantity("1000"), {})
        with pytest.raises(SettlementError):
            build_statement("F-1", date(2026, 2, 1), date(2026, 1, 1), Quantity("1000"), TOTALS)
