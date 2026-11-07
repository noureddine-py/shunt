"""The command-line entry point.

Errors raised inside the engine are printed as one line and turned into an
exit code; a traceback only escapes when ``--verbose`` is given, because an
operator running a billing cycle wants to know what went wrong and not where.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence

from shunt.core.errors import CliError, ShuntError

from .args import COMMANDS, build_parser, describe_commands
from .context import CliContext, build_context

__all__ = ["main", "run", "dispatch"]

_HANDLERS: dict[str, Callable[[CliContext, object], int]] = {}


def _load_handlers() -> dict[str, Callable[[CliContext, object], int]]:
    """Import the command modules once and index their handlers."""

    if _HANDLERS:
        return _HANDLERS
    from . import commands_bill, commands_data, commands_report

    modules = {
        "commands_data": commands_data,
        "commands_bill": commands_bill,
        "commands_report": commands_report,
    }
    for module_name, module in modules.items():
        for attribute in getattr(module, "__all__", ()):
            _HANDLERS[f"{module_name}:{attribute}"] = getattr(module, attribute)
    return _HANDLERS


def dispatch(context: CliContext, args) -> int:
    """Run the handler named by the parsed command."""

    handlers = _load_handlers()
    handler = handlers.get(args.spec.handler)
    if handler is None:  # pragma: no cover - guarded by the command table
        raise ShuntError("no handler for command", command=args.command)
    return handler(context, args)


def run(argv: Sequence[str] | None = None, stream=None, errors=None) -> int:
    """Parse arguments, build the context and run one command.

    Results go to ``stream`` and the one-line error to ``errors``.  From the
    shell those are standard output and standard error, so a failing command
    piped into another program leaves its output clean.  A caller that
    passes only ``stream`` gets both on it, which is what a test wants.
    """

    out = stream or sys.stdout
    err = errors or (stream if stream is not None else sys.stderr)
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        out.write("usage: shunt [--data DIR] <command>\n\ncommands:\n")
        out.write(describe_commands() + "\n")
        return 2

    def writer(text: str = "") -> None:
        out.write(text + "\n")

    try:
        if args.format == "json" and not args.spec.json:
            raise CliError(
                "this command has no JSON output",
                command=args.command,
                available=[spec.name for spec in COMMANDS if spec.json],
            )
        context = build_context(
            data_dir=args.data,
            encoding=args.encoding,
            output_format=args.format,
            zone=args.zone,
            currency=args.currency,
            resolution=args.resolution,
            verbose=args.verbose,
            writer=writer,
        )
        return dispatch(context, args)
    except ShuntError as exc:
        err.write(f"error: {exc}\n")
        if args.verbose:
            raise
        return 2


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover - thin wrapper
    return run(argv)


if __name__ == "__main__":  # pragma: no cover - module entry point
    raise SystemExit(main())
