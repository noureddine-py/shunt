"""Regenerate the sample feed in ``examples/sample_utility``.

The feed is checked in so the examples and the command line work straight
from a clone, but it is generated rather than hand-written so that the load
shapes are plausible.  The generator is fully deterministic: the same seed
produces the same file, byte for byte.

    python examples/build_sample_feed.py
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

SEED = 20260101
START = datetime(2026, 1, 1, tzinfo=timezone.utc)
DAYS = 15
RESOLUTION_MINUTES = 60

ROOT = Path(__file__).resolve().parent / "sample_utility"


class Noise:
    """A tiny linear congruential generator, so runs are reproducible."""

    def __init__(self, seed: int) -> None:
        self.state = seed & 0xFFFFFFFF

    def next(self) -> float:
        self.state = (1103515245 * self.state + 12345) & 0x7FFFFFFF
        return self.state / 0x7FFFFFFF

    def between(self, low: float, high: float) -> float:
        return low + (high - low) * self.next()


def residential_shape(hour: int, weekend: bool) -> float:
    """Two peaks on a weekday, one long plateau at the weekend."""

    morning = math.exp(-((hour - 7.5) ** 2) / 3.0)
    evening = math.exp(-((hour - 19.0) ** 2) / 4.0)
    base = 0.25
    if weekend:
        return base + 0.9 * math.exp(-((hour - 12.0) ** 2) / 22.0) + 0.5 * evening
    return base + 0.7 * morning + 1.1 * evening


def commercial_shape(hour: int, weekend: bool) -> float:
    """Office hours, with a small overnight base load."""

    if weekend:
        return 0.35
    if 8 <= hour < 18:
        return 1.6 - 0.25 * math.cos((hour - 8) / 10 * math.pi)
    return 0.4


def industrial_shape(hour: int, weekend: bool) -> float:
    """Three shifts, slightly lighter at the weekend."""

    level = 3.2 if 6 <= hour < 22 else 2.4
    return level * (0.85 if weekend else 1.0)


def solar_shape(hour: int) -> float:
    """Export from a rooftop array, zero outside daylight."""

    if not 7 <= hour <= 18:
        return 0.0
    return 1.4 * math.sin((hour - 7) / 11 * math.pi) ** 2


CHANNELS = (
    ("M-1001", "1", residential_shape, 1.0, "import"),
    ("M-1002", "1", residential_shape, 1.35, "import"),
    ("M-2001", "1", commercial_shape, 4.0, "import"),
    ("M-3001", "1", industrial_shape, 55.0, "import"),
    ("M-3001", "2", solar_shape, 18.0, "export"),
)


def build_intervals() -> str:
    noise = Noise(SEED)
    lines = ["meter_id,channel_id,start,value,quality"]
    step = timedelta(minutes=RESOLUTION_MINUTES)
    for meter_id, channel_id, shape, scale, direction in CHANNELS:
        cursor = START
        for index in range(DAYS * (1440 // RESOLUTION_MINUTES)):
            hour = cursor.hour
            weekend = cursor.weekday() >= 5
            if direction == "export":
                value = shape(hour) * scale
            else:
                value = shape(hour, weekend) * scale
            value *= noise.between(0.92, 1.08)
            quality = "actual"
            # One deliberate outage, so the sample exercises estimation.
            if meter_id == "M-1002" and 100 <= index < 106:
                value = 0.0
                quality = "missing"
            lines.append(
                f"{meter_id},{channel_id},{cursor.strftime('%Y-%m-%dT%H:%M:%SZ')},{value:.4f},{quality}"
            )
            cursor += step
    return "\n".join(lines) + "\n"


def build_reads() -> str:
    """A register-only site, read monthly."""

    return (
        "meter_id,channel_id,read_on,register,read_type\n"
        "M-4001,1,2025-12-01,014230,actual\n"
        "M-4001,1,2026-01-01,014910,actual\n"
        "M-4001,1,2026-02-01,015655,actual\n"
    )


def main() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    (ROOT / "intervals.csv").write_text(build_intervals(), encoding="utf-8")
    (ROOT / "reads.csv").write_text(build_reads(), encoding="utf-8")
    print(f"wrote {ROOT / 'intervals.csv'} and {ROOT / 'reads.csv'}")


if __name__ == "__main__":
    main()
