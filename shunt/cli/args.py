"""Command-line argument definitions.

The parser is built from a table rather than by hand so that ``shunt help``
and the README can be generated from the same source as the parser itself, and
so a new command is one entry rather than a scattering of edits.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass, field

__all__ = ["CommandSpec", "COMMANDS", "build_parser", "command_names", "describe_commands"]


@dataclass(frozen=True, slots=True)
class CommandSpec:
    """One subcommand: its name, what it does, and the flags it accepts."""

    name: str
    summary: str
    handler: str
    needs_period: bool = False
    arguments: tuple[tuple[str, dict], ...] = field(default_factory=tuple)
    #: Whether the command can write its result as JSON (``--format json``).
    json: bool = False

    def describe(self) -> str:
        return f"{self.name:<12} {self.summary}"


COMMANDS: tuple[CommandSpec, ...] = (
    CommandSpec(
        name="describe",
        summary="show what the feed contains",
        handler="commands_data:describe",
        json=True,
    ),
    CommandSpec(
        name="validate",
        summary="load the feed and report every diagnostic",
        handler="commands_data:validate",
        arguments=(("--severity", {"default": "info", "help": "lowest severity to print"}),),
        json=True,
    ),
    CommandSpec(
        name="channels",
        summary="list channels and how much usable data each has",
        handler="commands_data:channels",
        needs_period=True,
        arguments=(("--site", {"default": None, "help": "limit to one site"}),),
    ),
    CommandSpec(
        name="vee",
        summary="run validate/estimate/edit over one channel and show the result",
        handler="commands_data:vee",
        needs_period=True,
        arguments=(("channel", {"help": "channel key, written meter:channel"}),),
    ),
    CommandSpec(
        name="bill",
        summary="bill every agreement for a period",
        handler="commands_bill:bill",
        needs_period=True,
        arguments=(
            ("--detail", {"action": "store_true", "help": "print each invoice in full"}),
            ("--demand-window", {"type": int, "default": 30, "help": "demand window in minutes"}),
        ),
        json=True,
    ),
    CommandSpec(
        name="invoice",
        summary="bill one agreement and print the invoice",
        handler="commands_bill:invoice",
        needs_period=True,
        arguments=(("agreement", {"help": "agreement id"}),),
        json=True,
    ),
    CommandSpec(
        name="determinants",
        summary="show the quantities a bill would be rated on",
        handler="commands_bill:determinants",
        needs_period=True,
        arguments=(("agreement", {"help": "agreement id"}),),
    ),
    CommandSpec(
        name="settle",
        summary="reconcile a feeder against the sites behind it",
        handler="commands_report:settle",
        needs_period=True,
        arguments=(
            ("feeder", {"help": "feeder id"}),
            ("--delivered", {"required": True, "help": "energy delivered to the feeder, in kWh"}),
            ("--tolerance", {"default": "0.005", "help": "acceptable residual share"}),
        ),
        json=True,
    ),
    CommandSpec(
        name="shape",
        summary="show the average daily shape of a site",
        handler="commands_report:shape",
        needs_period=True,
        arguments=(("site", {"help": "site id"}),),
    ),
    CommandSpec(
        name="anomalies",
        summary="flag days that do not look like the others",
        handler="commands_report:anomalies",
        needs_period=True,
        arguments=(
            ("site", {"help": "site id"}),
            ("--threshold", {"default": "3.5", "help": "deviations before a day is flagged"}),
        ),
    ),
    CommandSpec(
        name="benchmark",
        summary="rank sites against others of their class",
        handler="commands_report:benchmark",
        needs_period=True,
        arguments=(("--measure", {"default": "daily", "help": "consumption, daily, peak, load_factor or intensity"}),),
    ),
)


def command_names() -> tuple[str, ...]:
    return tuple(spec.name for spec in COMMANDS)


def describe_commands() -> str:
    return "\n".join(spec.describe() for spec in COMMANDS)


def build_parser(commands: Sequence[CommandSpec] = COMMANDS) -> argparse.ArgumentParser:
    """Build the whole parser, one subparser per command."""

    parser = argparse.ArgumentParser(
        prog="shunt",
        description="Metering, tariff and settlement engine.",
    )
    parser.add_argument("--data", default=".", help="directory holding the feed CSV files")
    parser.add_argument("--encoding", default="utf-8", help="text encoding of the feed files")
    parser.add_argument("--zone", default=None, help="time zone the calendar is read in")
    parser.add_argument("--currency", default=None, help="three letter currency code")
    parser.add_argument("--resolution", type=int, default=None, help="interval resolution in minutes")
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="write the result as text or as JSON (describe, validate, bill, invoice, settle)",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="print diagnostics as well as results")

    subparsers = parser.add_subparsers(dest="command", metavar="command")
    for spec in commands:
        sub = subparsers.add_parser(spec.name, help=spec.summary, description=spec.summary)
        # Accepted after the command as well as before it; SUPPRESS keeps the
        # subparser from overwriting a --verbose that was given globally.
        sub.add_argument(
            "-v",
            "--verbose",
            action="store_true",
            default=argparse.SUPPRESS,
            help="print diagnostics as well as results",
        )
        if spec.needs_period:
            sub.add_argument("--month", default=None, help="a whole month, written YYYY-MM")
            sub.add_argument("--from", dest="from_date", default=None, help="first day, inclusive")
            sub.add_argument("--to", dest="to_date", default=None, help="last day, exclusive")
        for name, options in spec.arguments:
            sub.add_argument(name, **options)
        sub.set_defaults(spec=spec)
    return parser


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    return build_parser().parse_args(argv)
