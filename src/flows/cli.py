"""review: a reviewer records its own typed review, and readers follow each finding.

review record <task> <file> [--fallback-for <harness>:<session>] [--dispatch-key <key>]
review record <task> <file> --relayed-from <source>            record a relayed review of a committed tree
review dispatch open|run <task> <request.json>                   open or run a bound impl review
review dispatch inspect <task> [--key <key>] [--resume]          inspect or reconcile a Band slot
review dispatch cancel <task> <key> [--native-abort-proof FILE] stop admission and reconcile
review decide <task> <kind> <n> <file>                             publish decisions on round n
review show <task> [--kind spec|plan|impl] [--round n] [--json]    each round and finding's history

Exit codes: 0 published or read, or a retry found the published round or set; 1 refused,
nothing written, or the evidence cannot be read; 2 usage.
Executables: `tasks` and `relay` on PATH, or FLOW_GATE_TASKS and FLOW_GATE_RELAY.
Contract: docs/flow-machine.md (review records).
"""

import argparse
import json
from pathlib import Path
import sys

from flows.commands import decide, dispatch as dispatch_command, record, show
from flows.commands.refusal import Refusal, Usage
from flows.review import band, dispatch

__all__ = ["main"]

KINDS = ("spec", "plan", "impl")


def _parser():
    parser = argparse.ArgumentParser(prog="review", description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog=__doc__.split("\n\n", 1)[1])
    commands = parser.add_subparsers(dest="command", required=True)
    recording = commands.add_parser("record", help="publish one review round")
    recording.add_argument("task")
    recording.add_argument("file", type=Path)
    recording.add_argument("--fallback-for", metavar="HARNESS:SESSION",
                           help="record a review received from a reviewer that could not run this")
    recording.add_argument("--dispatch-key")
    recording.add_argument("--relayed-from", metavar="SOURCE",
                           help="record an implementation review of a full commit from a stable source locator")
    deciding = commands.add_parser("decide", help="publish decisions on one recorded review")
    deciding.add_argument("task")
    deciding.add_argument("kind", choices=KINDS)
    deciding.add_argument("round", type=_round)
    deciding.add_argument("file", type=Path)
    showing = commands.add_parser("show", help="each round and each finding's history")
    showing.add_argument("task")
    showing.add_argument("--kind", choices=KINDS)
    showing.add_argument("--round", type=_round)
    showing.add_argument("--json", action="store_true")
    dispatching = commands.add_parser("dispatch", help="bind and inspect an attended impl review")
    operations = dispatching.add_subparsers(dest="operation", required=True)
    opening = operations.add_parser("open")
    opening.add_argument("task")
    opening.add_argument("file", type=Path)
    inspecting = operations.add_parser("inspect")
    inspecting.add_argument("task")
    inspecting.add_argument("--resume", action="store_true")
    inspecting.add_argument("--key")
    running = operations.add_parser("run")
    running.add_argument("task")
    running.add_argument("file", type=Path)
    cancelling = operations.add_parser("cancel")
    cancelling.add_argument("task")
    cancelling.add_argument("key")
    cancelling.add_argument("--native-abort-proof", type=Path)
    return parser


def _round(text):
    if not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"round {text!r} is not a positive integer")
    return int(text)


def main(argv: list[str]) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit as stop:
        return int(stop.code or 0)
    try:
        if args.command == "record":
            return record.record(args.task, args.file, args.fallback_for, Path.cwd(), args.dispatch_key,
                                 relayed_from=args.relayed_from)
        if args.command == "decide":
            return decide.decide(args.task, args.kind, args.round, args.file, Path.cwd())
        if args.command == "dispatch":
            if args.operation == "open":
                result = dispatch.open_slot(args.task, args.file, Path.cwd())
            elif args.operation == "run":
                result = dispatch_command.run(args.task, args.file, Path.cwd())
            elif args.operation == "cancel":
                if args.native_abort_proof:
                    result = dispatch.abort_native(args.task, args.key, args.native_abort_proof)
                else:
                    result = dispatch_command.resume(args.task, args.key, Path.cwd(), cancel=True)
            elif args.resume:
                result = dispatch_command.resume(args.task, args.key, Path.cwd())
            else:
                result = dispatch.inspect(args.task, args.key)
            print(json.dumps(result))
            return 0
        return show.show(args.task, args.kind, args.round, args.json)
    except Usage as error:
        print(f"review: usage: {error}", file=sys.stderr)
        return 2
    except (Refusal, dispatch.DispatchError, band.BandError) as error:
        print(f"review: {error}", file=sys.stderr)
        return 1
