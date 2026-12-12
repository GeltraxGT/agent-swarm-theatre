"""Worker entry point: one agent job per child process (Slice A).

Usage: ``python3 -m theatre.worker <role>``

Reads exactly one JSON job from stdin and writes exactly one JSON result
to stdout. Roles: planner, builder, checker, fixer. The orchestrator runs
every planner/builder/checker/fixer job through this entry point with a
timeout, so a worker crash or hang is survivable: it becomes an
``agent_failed`` event, never a hung run.

Job shapes (all include ``role``; ``action`` defaults per role):
  planner: {"spec": {...}}
  builder: {"spec_id": ..., "task": {...}, "workspace": "..."}
  checker: {"spec": {...}, "workspace": "...", "timeout": 20}
  fixer diagnose: {"action": "diagnose", "spec_id": ..., "candidates": [task...],
                   "test_name": ..., "excerpt": ..., "workspace": "..."}
  fixer patch:    {"action": "patch", "spec_id": ..., "task": {...},
                   "strategy_id": ..., "workspace": "..."}

Results always carry ``ok`` (did the worker itself succeed). A checker
result additionally carries ``passed``; a fixer patch result carries
``fixed``. Errors are reported as {"ok": false, "error": "..."} on stdout
with exit code 0, except malformed input, which exits 2.
"""

from __future__ import annotations

import json
import sys

from . import agents


def run_job(job):
    role = job.get("role")
    action = job.get("action")
    if role == "planner":
        return {"ok": True, "plan": agents.plan_spec(job["spec"])}
    if role == "builder":
        return agents.build_task(job.get("spec_id"), job["task"], job["workspace"])
    if role == "checker":
        return agents.run_acceptance_tests(
            job["spec"], job["workspace"], timeout=job.get("timeout", 20)
        )
    if role == "fixer":
        if action == "diagnose":
            return agents.fixer_diagnose(
                job.get("spec_id"),
                job.get("candidates") or [],
                job.get("test_name"),
                job.get("excerpt") or "",
                job["workspace"],
            )
        if action == "patch":
            return agents.fixer_patch(
                job.get("spec_id"), job["task"], job["strategy_id"], job["workspace"]
            )
        return {"ok": False, "error": "unknown fixer action %r" % (action,)}
    return {"ok": False, "error": "unknown worker role %r" % (role,)}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    raw = sys.stdin.read()
    try:
        job = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "error": "invalid JSON job: %s" % exc}))
        return 2
    if argv:
        # The role on the command line is authoritative; the job may omit it.
        job.setdefault("role", argv[0])
        if job.get("role") != argv[0]:
            print(json.dumps({
                "ok": False,
                "error": "role mismatch: argv %r vs job %r" % (argv[0], job.get("role")),
            }))
            return 2
    try:
        result = run_job(job)
    except Exception as exc:  # worker must report, never traceback to stdout
        result = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
