"""Analysis: shapes, outliers, benchmarks and coincidence."""

from .anomaly import Anomaly, AnomalyReport, find_anomalies, median, median_absolute_deviation
from .benchmark import BenchmarkResult, SiteMetrics, metrics_for, percentile, rank_sites
from .coincidence import CoincidenceEntry, CoincidenceReport, coincidence_report, system_peak
from .loadshape import LoadShape, average_shape, shape_by_day_type

__all__ = [
    "Anomaly",
    "AnomalyReport",
    "BenchmarkResult",
    "CoincidenceEntry",
    "CoincidenceReport",
    "LoadShape",
    "SiteMetrics",
    "average_shape",
    "coincidence_report",
    "find_anomalies",
    "median",
    "median_absolute_deviation",
    "metrics_for",
    "percentile",
    "rank_sites",
    "shape_by_day_type",
    "system_peak",
]
