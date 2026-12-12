"""Command-line interface for Agent Swarm Theatre (Slice C).

Commands:
    theatre run <spec> [--out <dir>] [--record <shows-dir>]
                       [--max-fix-attempts <n>]
    theatre serve [--port <n>]

Exit codes (CONTRACT.md): 0 green / clean serve stop, 2 gave up or
not-green, 1 usage/spec/IO error.

The orchestrator (Slice A) is imported lazily inside the ``run`` command so
``--help`` and ``serve`` work even if that slice is absent. The agreed
orchestrator signature is::

    run_spec(spec, out_dir, record_dir=..., max_fix_attempts=...) -> dict
        {outcome, exit_code, run_id, events_path, show_dir, summary}

``out_dir=None`` lets the orchestrator default to ``runs/<run-id>/``;
``max_fix_attempts=None`` lets it use the spec's own budget.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import importlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SPECS_DIR = REPO_ROOT / "specs"
DEFAULT_PORT = 8000


class SpecError(ValueError):
    """Raised for an unresolvable, unreadable, or invalid spec."""


# --------------------------------------------------------------------------
# Spec resolution and validation
# --------------------------------------------------------------------------

def available_spec_ids(specs_dir: Path | None = None) -> list[str]:
    directory = Path(specs_dir) if specs_dir is not None else SPECS_DIR
    if not directory.is_dir():
        return []
    return sorted(p.stem for p in directory.glob("*.json"))


def resolve_spec(spec_arg: str, specs_dir: Path | None = None) -> Path:
    """Resolve a spec id (from ``specs/``) or a path to a spec JSON file."""
    if not spec_arg or not str(spec_arg).strip():
        raise SpecError("no spec given")
    arg = str(spec_arg).strip()
    candidate = Path(arg).expanduser()
    if candidate.is_file():
        return candidate
    directory = Path(specs_dir) if specs_dir is not None else SPECS_DIR
    by_name = directory / f"{arg}.json"
    if by_name.is_file():
        return by_name
    # Fall back to matching the ``id`` field inside specs/*.json, in case a
    # file name ever differs from the spec id it contains.
    if directory.is_dir():
        for path in sorted(directory.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get("id") == arg:
                return path
    known = available_spec_ids(directory)
    hint = f" Known spec ids: {', '.join(known)}." if known else ""
    raise SpecError(
        f"spec not found: {arg!r} (not a file path and no specs/{arg}.json).{hint}"
    )


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_spec(spec: object, source: str = "<spec>") -> dict:
    """Validate the contract spec shape; raise SpecError with a clear message."""
    def fail(message: str) -> None:
        raise SpecError(f"invalid spec {source}: {message}")

    if not isinstance(spec, dict):
        fail("top level must be a JSON object")
    for field in ("id", "title", "goal", "builders", "max_fix_attempts",
                  "tasks", "tests"):
        if field not in spec:
            fail(f"missing required field {field!r}")
    for field in ("id", "title", "goal"):
        if not isinstance(spec[field], str) or not spec[field].strip():
            fail(f"{field!r} must be a non-empty string")
    if not _is_int(spec["builders"]) or spec["builders"] not in (1, 2):
        fail("'builders' must be 1 or 2")
    if not _is_int(spec["max_fix_attempts"]) or spec["max_fix_attempts"] < 0:
        fail("'max_fix_attempts' must be an integer >= 0")
    tasks = spec["tasks"]
    if not isinstance(tasks, list) or not tasks:
        fail("'tasks' must be a non-empty list")
    seen_ids: set[str] = set()
    for index, task in enumerate(tasks):
        where = f"tasks[{index}]"
        if not isinstance(task, dict):
            fail(f"{where} must be an object")
        for field in ("id", "title", "file", "depends_on",
                      "requirements", "examples"):
            if field not in task:
                fail(f"{where} is missing required field {field!r}")
        for field in ("id", "title", "file"):
            if not isinstance(task[field], str) or not task[field].strip():
                fail(f"{where}.{field} must be a non-empty string")
        if task["id"] in seen_ids:
            fail(f"duplicate task id {task['id']!r}")
        seen_ids.add(task["id"])
        if not isinstance(task["depends_on"], list) or not all(
            isinstance(d, str) for d in task["depends_on"]
        ):
            fail(f"{where}.depends_on must be a list of task id strings")
        if not isinstance(task["requirements"], list) or not all(
            isinstance(r, str) for r in task["requirements"]
        ):
            fail(f"{where}.requirements must be a list of strings")
        if not isinstance(task["examples"], list):
            fail(f"{where}.examples must be a list")
    tests = spec["tests"]
    if not isinstance(tests, dict):
        fail("'tests' must be an object with 'file' and 'source'")
    for field in ("file", "source"):
        if not isinstance(tests.get(field), str) or not tests[field].strip():
            fail(f"tests.{field} must be a non-empty string")
    return spec


def load_spec(path: Path) -> dict:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise SpecError(f"cannot read spec {path}: {exc}") from exc
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise SpecError(f"spec {path} is not valid JSON: {exc}") from exc
    return validate_spec(data, source=str(path))


# --------------------------------------------------------------------------
# Argument parsing (usage errors exit 1, per contract, not argparse's 2)
# --------------------------------------------------------------------------

class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # noqa: D102 - argparse hook
        self.print_usage(sys.stderr)
        self.exit(1, f"{self.prog}: error: {message}\n")


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="theatre",
        description=(
            "Agent Swarm Theatre: watch deterministic programmatic agents "
            "build, fail, diagnose, fix, and retest — live or as a replay."
        ),
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    run = sub.add_parser(
        "run",
        help="execute a build from a spec id (specs/) or a spec JSON path",
        description="Execute a build and print a human summary.",
    )
    run.add_argument("spec", help="spec id from specs/ or path to a spec JSON file")
    run.add_argument("--out", metavar="<dir>", default=None,
                     help="run workspace directory (default: runs/<run-id>/)")
    run.add_argument("--record", metavar="<shows-dir>", default=None,
                     help="also write a recorded show into this shows directory")
    run.add_argument("--max-fix-attempts", metavar="<n>", type=int, default=None,
                     help="override the spec's max_fix_attempts budget")

    serve = sub.add_parser(
        "serve",
        help="serve the repo root so the theatre, shows, and live events can be viewed",
        description="Serve the repo root over HTTP (Ctrl-C to stop).",
    )
    serve.add_argument("--port", metavar="<n>", type=int, default=DEFAULT_PORT,
                       help=f"port to listen on (default: {DEFAULT_PORT})")
    return parser


# --------------------------------------------------------------------------
# run command
# --------------------------------------------------------------------------

def _summary_value(summary: object, result: dict, *keys: str):
    for key in keys:
        if isinstance(summary, dict) and summary.get(key) is not None:
            return summary[key]
        if result.get(key) is not None:
            return result[key]
    return None


def _print_run_summary(spec: dict, result: dict) -> None:
    outcome = result.get("outcome") or "unknown"
    run_id = result.get("run_id")
    summary = result.get("summary")

    header = f"Run {run_id}: {outcome}" if run_id else f"Run: {outcome}"
    print(header)
    print(f"  Spec: {spec.get('id')} — {spec.get('title')}")
    if isinstance(summary, str) and summary.strip():
        print(f"  Summary: {summary.strip()}")

    tasks_done = _summary_value(summary, result, "tasks_completed", "tasks_done")
    tasks_total = _summary_value(summary, result, "tasks_total")
    if tasks_total is None and isinstance(summary, dict):
        tasks_total = summary.get("tasks")
    if tasks_done is not None or tasks_total is not None:
        print(f"  Tasks: {tasks_done if tasks_done is not None else '?'}/"
              f"{tasks_total if tasks_total is not None else '?'} completed")

    incidents = _summary_value(summary, result, "incidents", "incidents_total")
    incidents_fixed = _summary_value(summary, result, "incidents_fixed")
    if incidents is not None or incidents_fixed is not None:
        print(f"  Incidents: {incidents_fixed if incidents_fixed is not None else '?'}"
              f"/{incidents if incidents is not None else '?'} fixed")

    events_path = result.get("events_path")
    if events_path:
        print(f"  Events: {events_path}")
    show_dir = result.get("show_dir")
    if show_dir:
        print(f"  Show: {show_dir}")
    print("  Theatre: run `theatre serve`, then open "
          f"http://127.0.0.1:{DEFAULT_PORT}/web/ for the gallery")
    if events_path:
        try:
            relative = Path(events_path).resolve().relative_to(REPO_ROOT)
            live = f"../{relative.as_posix()}"
        except (ValueError, OSError):
            live = str(events_path)
        print(f"           live mode: http://127.0.0.1:{DEFAULT_PORT}/web/?live={live}")


def cmd_run(args: argparse.Namespace) -> int:
    if args.max_fix_attempts is not None and args.max_fix_attempts < 0:
        print("error: --max-fix-attempts must be >= 0", file=sys.stderr)
        return 1
    try:
        spec_path = resolve_spec(args.spec)
        spec = load_spec(spec_path)
    except SpecError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    try:
        orchestrator = importlib.import_module("theatre.orchestrator")
    except Exception as exc:  # Slice A absent or broken: clear error, exit 1.
        print(f"error: orchestrator unavailable (theatre.orchestrator): {exc}",
              file=sys.stderr)
        return 1
    run_spec = getattr(orchestrator, "run_spec", None)
    if not callable(run_spec):
        print("error: theatre.orchestrator has no callable run_spec",
              file=sys.stderr)
        return 1

    out_dir = Path(args.out) if args.out else None
    record_dir = Path(args.record) if args.record else None
    try:
        result = run_spec(
            spec,
            out_dir,
            record_dir=record_dir,
            max_fix_attempts=args.max_fix_attempts,
        )
    except Exception as exc:
        print(f"error: run failed: {exc}", file=sys.stderr)
        return 1
    if not isinstance(result, dict):
        print("error: orchestrator returned an unexpected result", file=sys.stderr)
        return 1

    _print_run_summary(spec, result)
    outcome = result.get("outcome")
    if outcome is not None:
        return 0 if outcome == "green" else 2
    exit_code = result.get("exit_code")
    return exit_code if exit_code in (0, 1, 2) else 2


# --------------------------------------------------------------------------
# serve command
# --------------------------------------------------------------------------

class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        pass


def make_server(port: int, directory: Path | None = None) -> http.server.ThreadingHTTPServer:
    """Create (but do not start) an HTTP server for ``directory``.

    ``port=0`` binds an ephemeral port; read the real one from
    ``server.server_address[1]``. Exposed for tests.
    """
    root = Path(directory) if directory is not None else REPO_ROOT
    handler = functools.partial(_QuietHandler, directory=str(root))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    return server


def cmd_serve(args: argparse.Namespace) -> int:
    if not (0 <= args.port <= 65535):
        print("error: --port must be between 0 and 65535", file=sys.stderr)
        return 1
    try:
        server = make_server(args.port, REPO_ROOT)
    except OSError as exc:
        print(f"error: cannot serve on port {args.port}: {exc}", file=sys.stderr)
        return 1
    port = server.server_address[1]
    print(f"Serving {REPO_ROOT} at http://127.0.0.1:{port}/", flush=True)
    print(f"  Gallery:   http://127.0.0.1:{port}/web/")
    print(f"  Live mode: http://127.0.0.1:{port}/web/?live=../runs/<run-id>/events.jsonl")
    print("Press Ctrl-C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        # --help exits 0; usage errors exit 1 (see _Parser.error).
        return int(exc.code) if isinstance(exc.code, int) else 1
    if not getattr(args, "command", None):
        parser.print_usage(sys.stderr)
        print("theatre: error: a command is required (run or serve); "
              "see `theatre --help`", file=sys.stderr)
        return 1
    if args.command == "run":
        return cmd_run(args)
    if args.command == "serve":
        return cmd_serve(args)
    parser.print_usage(sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
