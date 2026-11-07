"""Profiles, allocation, reconciliation and statements."""

from datetime import date
from decimal import Decimal

import pytest
from conftest import instant

from shunt.errors import SettlementError
from shunt.model.enums import DayType, ProfileClass
from shunt.model.quality import Quality
from shunt.settlement.allocation import AllocationBasis, allocate_residual
from shunt.settlement.profile import (
    LoadProfile,
    ProfileLibrary,
    compare_shapes,
    flat_profile,
    shape_series,
)
from shunt.settlement.reconcile import loss_adjusted_total, reconcile
from shunt.settlement.statement import build_statement, total_settled
from shunt.units import Quantity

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
