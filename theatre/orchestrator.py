"""Orchestrator: runs one spec build as a real multi-agent execution.

The orchestrator (coordinator) runs in the main process and spawns
planner/builder/checker/fixer child processes (``python3 -m
theatre.worker <role>``, JSON on stdin/stdout) for every unit of agent
work. Every child process has a timeout; a crash, timeout, or malformed
reply becomes an ``agent_failed`` event and a failed run, never a hang.

Flow: run_started -> spec_loaded -> planner -> plan_created -> per task
task_assigned/task_started/builder/code_written/task_completed -> checker
runs the real acceptance tests -> on failure mistake_detected ->
diagnosis_created -> fix_started -> fix_applied/code_patched -> retest ->
fix_verified or fix_failed (all linked by data.incident_id), repeating
until green or the fix-attempt budget is exhausted (honest run_gave_up).
run_finished always closes the log with the contract summary fields.

``task_completed`` means the builder finished writing that task's code;
whether the whole project is green is the checker/fixer loop's verdict,
reported in the run outcome.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .events import EventLog

_REPO_ROOT = Path(__file__).resolve().parent.parent

_EXIT_CODES = {"green": 0, "gave_up": 2, "failed": 1}


class _WorkerFailure(Exception):
    """A child worker crashed, timed out, or replied with garbage."""


def _run_worker(role, job, timeout):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(_REPO_ROOT) + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    job = dict(job, role=role)
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "theatre.worker", role],
            input=json.dumps(job),
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(_REPO_ROOT),
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise _WorkerFailure(
            "%s worker timed out after %ss" % (role, timeout)
        )
    stdout = (proc.stdout or "").strip()
    try:
        result = json.loads(stdout.splitlines()[-1]) if stdout else None
    except (json.JSONDecodeError, IndexError):
        result = None
    if result is None or not isinstance(result, dict):
        detail = (proc.stderr or stdout or "").strip()[-500:]
        raise _WorkerFailure(
            "%s worker crashed (exit %s): %s" % (role, proc.returncode, detail)
        )
    if not result.get("ok"):
        raise _WorkerFailure(
            "%s worker reported an error: %s" % (role, result.get("error"))
        )
    return result


def run_spec(spec, out_dir, record_dir=None, max_fix_attempts=None,
             worker_timeout=30, test_timeout=20):
    """Execute one spec build.

    ``spec`` is the parsed spec dict; ``out_dir`` is the run workspace
    (generated project + events.jsonl land there); ``record_dir``, when
    given, is a shows/ directory to also record the show into;
    ``max_fix_attempts`` overrides the spec's budget (default 3).

    Returns a dict: outcome ('green'|'gave_up'|'failed'), exit_code
    (0/2/1), run_id, events_path, show_dir (or None), summary
    {tasks_completed, tasks_total, incidents, incidents_fixed},
    duration_ms.

    Raises ValueError for a malformed spec or budget (a usage error;
    the CLI maps it to exit code 1).
    """
    if not isinstance(spec, dict) or not spec.get("id"):
        raise ValueError("spec must be an object with a string 'id'")
    spec_id = spec["id"]
    title = spec.get("title") or spec_id
    if max_fix_attempts is None:
        max_fix_attempts = spec.get("max_fix_attempts", 3)
    try:
        max_fix_attempts = int(max_fix_attempts)
    except (TypeError, ValueError):
        raise ValueError("max_fix_attempts must be an integer")
    if max_fix_attempts < 0:
        raise ValueError("max_fix_attempts must not be negative")

    run_id = "%s-%s-%s" % (
        datetime.now().strftime("%Y%m%d"),
        spec_id,
        uuid.uuid4().hex[:6],
    )
    if out_dir is None:
        out_dir = Path("runs") / run_id
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    events_path = out_dir / "events.jsonl"
    if events_path.exists() and events_path.stat().st_size > 0:
        raise ValueError(
            "%s already contains an event log; refusing to mix runs" % events_path
        )
    log = EventLog(events_path, run_id=run_id, show_id=spec_id)
    agents_seen = [("coordinator-1", "coordinator")]

    def note_agent(agent_id, role):
        if (agent_id, role) not in agents_seen:
            agents_seen.append((agent_id, role))

    def emit(agent_id, role, task_id, type, status, message, data=None):
        note_agent(agent_id, role)
        return log.emit(agent_id, role, task_id, type, status, message, data)

    def run_agent(role, agent_id, task_id, job, timeout, description):
        emit(agent_id, role, task_id, "agent_started", "working",
             "%s started: %s" % (agent_id, description))
        try:
            result = _run_worker(role, job, timeout)
        except _WorkerFailure as exc:
            emit(agent_id, role, task_id, "agent_failed", "failed", str(exc))
            raise
        emit(agent_id, role, task_id, "agent_finished", "ok",
             "%s finished: %s" % (agent_id, description))
        return result

    tasks_total = len(spec.get("tasks") or [])
    tasks_completed = 0
    incidents = 0
    incidents_fixed = 0
    outcome = "failed"
    failure_reason = None
    plan = None

    try:
        emit("coordinator-1", "coordinator", None, "run_started", "info",
             "Run started for %r" % title,
             {"spec_id": spec_id, "title": title,
              "max_fix_attempts": max_fix_attempts})
        emit("coordinator-1", "coordinator", None, "spec_loaded", "info",
             "Loaded spec %s (%d task(s))" % (spec_id, tasks_total),
             {"spec_id": spec_id, "title": title, "tasks": tasks_total,
              "builders": spec.get("builders", 1)})

        planned = run_agent(
            "planner", "planner-1", None, {"spec": spec}, worker_timeout,
            "plan the build",
        )
        plan = planned["plan"]
        tasks_total = len(plan["tasks"])
        emit("planner-1", "planner", None, "plan_created", "ok",
             "Plan created: %d task(s) across %d builder(s)"
             % (tasks_total, plan["builders"]),
             {"builders": plan["builders"],
              "tasks": [t["id"] for t in plan["tasks"]],
              "assignments": {t["id"]: t["assigned_to"] for t in plan["tasks"]}})

        for task in plan["tasks"]:
            builder_id = task["assigned_to"]
            emit("coordinator-1", "coordinator", task["id"], "task_assigned",
                 "info", "Task %s assigned to %s" % (task["id"], builder_id),
                 {"builder": builder_id, "file": task["file"],
                  "depends_on": task["depends_on"]})
            emit(builder_id, "builder", task["id"], "task_started", "working",
                 "%s started task %s (%s)"
                 % (builder_id, task["id"], task["title"]))
            try:
                built = run_agent(
                    "builder", builder_id, task["id"],
                    {"spec_id": spec_id, "task": task,
                     "workspace": str(out_dir.resolve())},
                    worker_timeout, "build %s" % task["file"],
                )
            except _WorkerFailure as exc:
                emit("coordinator-1", "coordinator", task["id"], "task_blocked",
                     "failed", "Task %s blocked: %s" % (task["id"], exc))
                raise
            emit(builder_id, "builder", task["id"], "code_written", "ok",
                 "Wrote %s (%d lines)" % (built["path"], built["lines"]),
                 {"path": built["path"], "lines": built["lines"],
                  "sha256": built["sha256"], "strategy": built.get("strategy")})
            tasks_completed += 1
            emit(builder_id, "builder", task["id"], "task_completed", "ok",
                 "Task %s completed by %s" % (task["id"], builder_id),
                 {"path": built["path"]})

        counters = {"incidents": 0, "incidents_fixed": 0}
        try:
            result = _check_fix_loop(
                spec=spec, spec_id=spec_id, plan=plan, out_dir=out_dir,
                emit=emit, run_agent=run_agent,
                max_fix_attempts=max_fix_attempts,
                worker_timeout=worker_timeout, test_timeout=test_timeout,
                counters=counters,
            )
        finally:
            incidents = counters["incidents"]
            incidents_fixed = counters["incidents_fixed"]
        outcome = result["outcome"]
        failure_reason = result.get("reason")
    except _WorkerFailure as exc:
        outcome = "failed"
        failure_reason = str(exc)
    except ValueError as exc:
        # Planner/spec validation errors surface through the worker as a
        # worker failure; a ValueError here is an orchestrator-level
        # problem with the spec or workspace.
        outcome = "failed"
        failure_reason = str(exc)

    summary = {
        "tasks_completed": tasks_completed,
        "tasks_total": tasks_total,
        "incidents": incidents,
        "incidents_fixed": incidents_fixed,
    }

    if outcome == "gave_up":
        emit("coordinator-1", "coordinator", None, "run_gave_up", "warning",
             "Run gave up: %s" % (failure_reason or "fix budget exhausted"),
             dict(summary, reason=failure_reason))
    elif outcome == "failed":
        emit("coordinator-1", "coordinator", None, "run_failed", "failed",
             "Run failed: %s" % (failure_reason or "unknown error"),
             dict(summary, reason=failure_reason))

    show_dir = None
    if record_dir is not None:
        show_dir = _record_show(
            record_dir=Path(record_dir), spec_id=spec_id, title=title,
            outcome=outcome, summary=summary, agents_seen=agents_seen,
            out_dir=out_dir, log=log, emit=emit,
        )

    duration_ms = log.elapsed_ms()
    emit("coordinator-1", "coordinator", None, "run_finished",
         "ok" if outcome == "green" else "warning" if outcome == "gave_up"
         else "failed",
         "Run finished: %s (%d/%d tasks, %d incident(s), %d fixed)"
         % (outcome, tasks_completed, tasks_total, incidents, incidents_fixed),
         dict(summary, outcome=outcome, duration_ms=duration_ms))
    log.close()

    if show_dir is not None:
        # The recorded events.jsonl must be the exact final log, including
        # artefact_written/show_recorded/run_finished, so copy it after
        # the last event and refresh the recorded duration.
        shutil.copyfile(events_path, show_dir / "events.jsonl")
        _refresh_show_duration(record_dir, spec_id, log.elapsed_ms())

    return {
        "outcome": outcome,
        "exit_code": _EXIT_CODES[outcome],
        "run_id": run_id,
        "events_path": str(events_path),
        "show_dir": str(show_dir) if show_dir is not None else None,
        "summary": summary,
        "duration_ms": log.elapsed_ms(),
    }


def _check_fix_loop(spec, spec_id, plan, out_dir, emit, run_agent,
                    max_fix_attempts, worker_timeout, test_timeout, counters):
    """Checker/fixer loop. Returns outcome + incident counters."""
    incidents = 0
    incidents_fixed = 0
    fix_attempts = 0
    pending = None  # incident dict awaiting retest verification
    tests_announced = False
    sole_task_id = plan["tasks"][0]["id"] if len(plan["tasks"]) == 1 else None

    while True:
        emit("checker-1", "checker", sole_task_id, "test_started", "working",
             "Running acceptance tests"
             + (" (retest for %s)" % pending["incident_id"] if pending else ""),
             {"incident_id": pending["incident_id"]} if pending else {})
        checked = run_agent(
            "checker", "checker-1", sole_task_id,
            {"spec": spec, "workspace": str(out_dir.resolve()),
             "timeout": test_timeout},
            test_timeout + worker_timeout, "run acceptance tests",
        )
        if not tests_announced and checked.get("test_file"):
            tests_announced = True
            info = checked["test_file"]
            emit("checker-1", "checker", sole_task_id, "artefact_written",
                 "info",
                 "Acceptance tests written to %s (%d lines)"
                 % (info["path"], info["lines"]),
                 {"path": info["path"], "lines": info["lines"],
                  "sha256": info["sha256"], "kind": "acceptance_tests"})

        if checked["passed"]:
            emit("checker-1", "checker", sole_task_id, "test_passed", "ok",
                 "All acceptance tests passed (%s test(s))"
                 % (checked.get("tests_run") or "?"),
                 {"tests_run": checked.get("tests_run"),
                  "duration_ms": checked.get("duration_ms"),
                  **({"incident_id": pending["incident_id"]} if pending else {})})
            if pending is not None:
                incidents_fixed += 1
                counters["incidents_fixed"] = incidents_fixed
                emit("fixer-1", "fixer", pending["task_id"], "fix_verified",
                     "fixed",
                     "Fix for %s verified: acceptance tests are green"
                     % pending["incident_id"],
                     {"incident_id": pending["incident_id"],
                      "strategy_id": pending["strategy_id"]})
            return {"outcome": "green", "incidents": incidents,
                    "incidents_fixed": incidents_fixed}

        # --- a real failure -------------------------------------------------
        emit("checker-1", "checker", sole_task_id, "test_failed", "failed",
             "Acceptance tests failed: %s"
             % (checked.get("test_name") or "test run error"),
             {"test_name": checked.get("test_name"),
              "excerpt": checked.get("excerpt", ""),
              "failing_tests": checked.get("failing_tests", []),
              "tests_run": checked.get("tests_run"),
              "timed_out": checked.get("timed_out", False),
              **({"incident_id": pending["incident_id"]} if pending else {})})

        if pending is not None:
            # Did the pending fix at least clear its own failing test?
            # The checker's full failing-test list is the evidence.
            still_failing = checked.get("failing_tests") or []
            if pending["test_name"] and pending["test_name"] not in still_failing:
                incidents_fixed += 1
                counters["incidents_fixed"] = incidents_fixed
                emit("fixer-1", "fixer", pending["task_id"], "fix_verified",
                     "fixed",
                     "Fix for %s verified: %s no longer fails "
                     "(a different test now fails)"
                     % (pending["incident_id"], pending["test_name"]),
                     {"incident_id": pending["incident_id"],
                      "strategy_id": pending["strategy_id"],
                      "verified_by": "failing_test_cleared"})
            else:
                emit("fixer-1", "fixer", pending["task_id"], "fix_failed",
                     "failed",
                     "Fix for %s did not clear %s"
                     % (pending["incident_id"],
                        pending["test_name"] or "the failing test"),
                     {"incident_id": pending["incident_id"],
                      "strategy_id": pending["strategy_id"]})
            pending = None

        incidents += 1
        counters["incidents"] = incidents
        incident_id = "incident-%d" % incidents
        emit("checker-1", "checker", sole_task_id, "mistake_detected",
             "warning",
             "Mistake detected: %s" % (checked.get("test_name") or "test failure"),
             {"incident_id": incident_id,
              "test_name": checked.get("test_name"),
              "excerpt": checked.get("excerpt", "")})

        if fix_attempts >= max_fix_attempts:
            return {
                "outcome": "gave_up", "incidents": incidents,
                "incidents_fixed": incidents_fixed,
                "reason": (
                    "fix budget exhausted (%d attempt(s)); last failure: %s"
                    % (max_fix_attempts,
                       checked.get("test_name") or "test run error")
                ),
            }

        diagnosed = run_agent(
            "fixer", "fixer-1", sole_task_id,
            {"action": "diagnose", "spec_id": spec_id,
             "candidates": plan["tasks"],
             "test_name": checked.get("test_name"),
             "excerpt": checked.get("excerpt", ""),
             "workspace": str(out_dir.resolve())},
            worker_timeout, "diagnose %s" % incident_id,
        )
        emit("fixer-1", "fixer", diagnosed.get("task_id") or sole_task_id,
             "diagnosis_created",
             "info" if diagnosed.get("matched") else "warning",
             "Diagnosis for %s: %s" % (incident_id, diagnosed["diagnosis"]),
             {"incident_id": incident_id,
              "diagnosis": diagnosed["diagnosis"],
              "evidence": diagnosed.get("evidence", ""),
              "matched": bool(diagnosed.get("matched")),
              "strategy_id": diagnosed.get("strategy_id")})
        emit("fixer-1", "fixer", diagnosed.get("task_id") or sole_task_id,
             "fix_started", "working",
             "Fix started for %s" % incident_id,
             {"incident_id": incident_id,
              "strategy_id": diagnosed.get("strategy_id")})

        if not diagnosed.get("matched"):
            emit("fixer-1", "fixer", sole_task_id, "fix_failed", "failed",
                 "No fix attempted for %s: no diagnosis rule matched "
                 "the real test output" % incident_id,
                 {"incident_id": incident_id, "reason": "no_diagnosis"})
            return {
                "outcome": "gave_up", "incidents": incidents,
                "incidents_fixed": incidents_fixed,
                "reason": "no diagnosis rule matched %s"
                          % (checked.get("test_name") or "the failing test"),
            }

        task = next(t for t in plan["tasks"] if t["id"] == diagnosed["task_id"])
        patched = run_agent(
            "fixer", "fixer-1", task["id"],
            {"action": "patch", "spec_id": spec_id, "task": task,
             "strategy_id": diagnosed["strategy_id"],
             "workspace": str(out_dir.resolve())},
            worker_timeout, "patch %s" % task["file"],
        )
        if not patched.get("fixed"):
            emit("fixer-1", "fixer", task["id"], "fix_failed", "failed",
                 "Fix for %s could not be applied: %s"
                 % (incident_id, patched.get("reason")),
                 {"incident_id": incident_id,
                  "strategy_id": diagnosed["strategy_id"],
                  "reason": patched.get("reason")})
            return {
                "outcome": "gave_up", "incidents": incidents,
                "incidents_fixed": incidents_fixed,
                "reason": patched.get("reason") or "patch did not apply",
            }

        fix_attempts += 1
        emit("fixer-1", "fixer", task["id"], "fix_applied", "info",
             "Fix applied for %s via %s"
             % (incident_id, diagnosed["strategy_id"]),
             {"incident_id": incident_id,
              "strategy_id": diagnosed["strategy_id"],
              "path": patched["path"]})
        emit("fixer-1", "fixer", task["id"], "code_patched", "fixed",
             "Patched %s (%d lines)" % (patched["path"], patched["lines"]),
             {"incident_id": incident_id, "path": patched["path"],
              "lines": patched["lines"], "sha256": patched["sha256"]})
        pending = {
            "incident_id": incident_id,
            "task_id": task["id"],
            "test_name": checked.get("test_name"),
            "strategy_id": diagnosed["strategy_id"],
        }


def _record_show(record_dir, spec_id, title, outcome, summary, agents_seen,
                 out_dir, log, emit):
    """Write shows/<show-id>/ (project snapshot + show.json) and index it.

    events.jsonl is copied by the caller after the final event so the
    recorded log is exact; artefact_written/show_recorded are emitted here.
    """
    show_dir = record_dir / spec_id
    project_dir = show_dir / "project"
    project_dir.mkdir(parents=True, exist_ok=True)
    for source in sorted(out_dir.rglob("*")):
        if not source.is_file():
            continue
        relative = source.relative_to(out_dir)
        if relative.name == "events.jsonl" or "__pycache__" in relative.parts:
            continue
        if relative.suffix == ".pyc":
            continue
        destination = project_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)

    metadata = {
        "version": 1,
        "show_id": spec_id,
        "title": title,
        "spec_id": spec_id,
        "recorded_at": datetime.now(timezone.utc).astimezone().isoformat(
            timespec="seconds"
        ),
        "outcome": outcome,
        "duration_ms": log.elapsed_ms(),
        "agents": [{"id": agent_id, "role": role}
                   for agent_id, role in agents_seen],
        "summary": dict(
            summary, tasks=summary["tasks_completed"]
        ),
        "events": "events.jsonl",
        "project": "project/",
    }
    (show_dir / "show.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
    )
    _update_index(record_dir, metadata)
    emit("coordinator-1", "coordinator", None, "artefact_written", "info",
         "Show artefacts written to %s" % show_dir,
         {"path": str(show_dir), "kind": "show"})
    emit("coordinator-1", "coordinator", None, "show_recorded", "ok",
         "Show recorded: %s (%s)" % (spec_id, outcome),
         {"show_id": spec_id, "outcome": outcome, "path": str(show_dir)})
    return show_dir


def _index_entry(metadata):
    entry = dict(metadata)
    entry["events"] = "%s/events.jsonl" % metadata["show_id"]
    entry["project"] = "%s/project/" % metadata["show_id"]
    entry["show"] = "%s/show.json" % metadata["show_id"]
    return entry


def _update_index(record_dir, metadata):
    record_dir.mkdir(parents=True, exist_ok=True)
    index_path = record_dir / "index.json"
    shows = []
    if index_path.exists():
        try:
            existing = json.loads(index_path.read_text(encoding="utf-8"))
            shows = [s for s in existing.get("shows", [])
                     if s.get("show_id") != metadata["show_id"]]
        except (json.JSONDecodeError, AttributeError):
            shows = []
    shows.append(_index_entry(metadata))
    shows.sort(key=lambda s: s.get("show_id") or "")
    index_path.write_text(
        json.dumps({"version": 1, "shows": shows}, indent=2) + "\n",
        encoding="utf-8",
    )


def _refresh_show_duration(record_dir, spec_id, duration_ms):
    show_json = Path(record_dir) / spec_id / "show.json"
    try:
        metadata = json.loads(show_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    metadata["duration_ms"] = duration_ms
    show_json.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    _update_index(Path(record_dir), metadata)
