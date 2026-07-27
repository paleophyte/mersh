"""mersh entrypoint: Cisco-style Meraki Dashboard CLI."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from mersh.cli.engine import (
    CLI,
    load_cli_spec_from_package,
    load_contexts,
    load_contexts_from_package,
    merge_contexts,
    merge_specs,
)
from mersh.cli.handlers import FUNCTIONS
from mersh.cli.repl import configure_logging, run_cli_repl
from mersh.session import MESSAGE, MerakiSession


def _load_merged_contexts(cli_spec: Path | None):
    if cli_spec:
        generated = load_contexts(cli_spec)
    else:
        generated = load_contexts_from_package("mersh", "data/cli_commands.json")
    manual_root = load_cli_spec_from_package("mersh.cli", "commands_manual.json")
    manual_ctx = load_contexts_from_package("mersh.cli", "commands_contexts.json")
    contexts = merge_contexts(generated, manual_ctx)
    contexts["root"] = merge_specs(contexts.get("root", []), manual_root)
    return contexts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cisco-style CLI for Meraki Dashboard API")
    parser.add_argument(
        "--cli-spec",
        type=Path,
        default=None,
        help="Override path to generated cli_commands.json",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=0,
        help="Increase logging verbosity",
    )
    parser.add_argument(
        "-c",
        "--command",
        action="append",
        default=[],
        help="Run a single command (non-interactive); repeatable",
    )
    args = parser.parse_args(argv)

    log_level = logging.WARNING
    if args.verbose == 1:
        log_level = logging.INFO
    elif args.verbose >= 2:
        log_level = logging.DEBUG

    logging.basicConfig(level=log_level, force=True)
    configure_logging(log_level, MESSAGE)

    if args.verbose < 2:
        logging.getLogger("meraki").setLevel(logging.WARNING)
        logging.getLogger("urllib3").setLevel(logging.WARNING)

    ctx = MerakiSession(logging.getLogger("mersh"))
    try:
        contexts = _load_merged_contexts(args.cli_spec)
    except (FileNotFoundError, ModuleNotFoundError, OSError):
        print(
            "% Generated CLI data missing. Run: python -m mersh.generate",
            file=sys.stderr,
        )
        return 1

    cli_obj = CLI(ctx, contexts, FUNCTIONS, ctx.log, initial_context="root")
    ctx.cli = cli_obj
    cli_obj.prompt_callback = ctx.prompt_str

    if args.command:
        for cmd in args.command:
            try:
                cli_obj.exec_line(cmd)
            except SystemExit:
                return 0
        return 0

    try:
        run_cli_repl(cli_obj)
    finally:
        ctx.stop_event.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
