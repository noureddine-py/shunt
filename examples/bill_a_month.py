"""Bill the sample feed for a fortnight and print what came out.

    PYTHONPATH=. python examples/bill_a_month.py
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from shunt.core.config import EngineConfig, lookup_zone
from shunt.engine.billing.period import BillingPeriod
from shunt.engine.billing.taxes import TaxRule, TaxTable
from shunt.ingest.catalog import DirectorySource, load_feed
from shunt.report.invoice import render_invoice, render_invoice_list
from shunt.report.quality import render_diagnostics
from shunt.services.billing import BillingOptions, run_billing

FEED = Path(__file__).resolve().parent / "sample_utility"
PERIOD = BillingPeriod(date(2026, 1, 1), date(2026, 1, 16))


def main() -> None:
    feed = load_feed(DirectorySource(FEED))
    print(feed.describe())
    print()

    options = BillingOptions(
        config=EngineConfig(zone=lookup_zone("UTC"), currency="USD"),
        taxes=TaxTable(
            [
                TaxRule("STATE", percent="4.5", description="State energy tax"),
                TaxRule("CITY", percent="1.5", tax_zone="CITY", compound=True),
            ]
        ),
    )
    run = run_billing(feed, PERIOD, options)

    print(render_invoice_list(run.invoices, f"billing {PERIOD.label}"))
    print()

    biggest = max(run.invoices, key=lambda invoice: invoice.total.amount)
    print(render_invoice(biggest))

    if len(run.diagnostics):
        print()
        print(render_diagnostics(run.diagnostics))


if __name__ == "__main__":
    main()
