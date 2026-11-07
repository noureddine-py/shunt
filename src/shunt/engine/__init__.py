"""The engine: the computations, each in its own package, none of them IO.

``series``
    the dense interval series, its arithmetic, aggregation and gaps;
``vee``
    validate, estimate and edit a series;
``derive``
    consumption from reads, demand and its ratchet, netting, losses;
``tariff``
    rate spans, calendars by period, blocks, proration, the rating engine;
``billing``
    periods, charge lines, taxes, invoices and rebills;
``settlement``
    load profiles, reconciliation, residual allocation and statements;
``analysis``
    load shapes, anomalies, benchmarks and coincidence.

Each takes domain objects and series in and gives values back.  None of them
reads a feed, knows the order a bill is built in, or prints anything: that is
:mod:`shunt.services`, :mod:`shunt.ingest` and :mod:`shunt.report`.
"""
