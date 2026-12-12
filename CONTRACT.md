# Agent Swarm Theatre — binding slice contract

Crazy Concepts #5. This contract binds the three build slices. If an implementation needs to deviate, update this file in the same pull request and say why in the pull request body.

## Product truth rules

- A show is a real execution. The event log is the single source of truth for the theatre UI: nothing appears in the theatre that is not in the log.
- Agents are deterministic programmatic workers running as separate processes. They are labelled as such everywhere. No LLM is required. An optional bring-your-own-key LLM hook may exist only if it is off by default, clearly labelled, and never required for tests or shows.
- Failures must come from real code/test interaction. Do not inject syntax errors, fake test output, scripted mistakes, or pre-written failure events. A builder may use a naive first-pass strategy; the checker must run real tests against the code the builder actually wrote.
- A fix must be a real patch applied to the generated project, followed by a real retest. If the loop cannot go green within the attempt budget, the run ends as an honest give-up with the last failure preserved.
- Generated projects live under the run directory. Recorded shows shipped in `shows/` contain the event log, show metadata, and the final generated project snapshot.

## Roles and processes

Roles: `coordinator`, `planner`, `builder`, `checker`, `fixer`.

The orchestrator runs in the main process. Planner, builder, checker and fixer work runs in child processes (`python3 -m theatre.worker ...` or an equivalent documented entry point) communicating by JSON on stdin/stdout. A worker crash is itself an event (`agent_failed`) and must not hang the run: every child process has a timeout.

Agent ids are stable within a run, for example `coordinator-1`, `planner-1`, `builder-1`, `builder-2`, `checker-1`, `fixer-1`. A spec may request one or two builders; tasks with no unmet dependencies may be assigned to different builders.

## Spec format (`specs/*.json`)

```json
{
  "id": "url-shortener-core",
  "title": "URL shortener core",
  "goal": "Build a small in-memory URL shortener library.",
  "builders": 2,
  "max_fix_attempts": 3,
  "tasks": [
    {
      "id": "shorten",
      "title": "Shorten and resolve URLs",
      "file": "shortener.py",
      "depends_on": [],
      "requirements": ["..."],
      "examples": [{"call": "...", "expect": "..."}]
    }
  ],
  "tests": {
    "file": "test_project.py",
    "source": "unittest source generated into the run workspace by the checker slice"
  }
}
```

- Specs are data, not code executed by the orchestrator, except the checker test source which is written into the run workspace and executed as a test process with a timeout.
- Acceptance tests must test behaviour described in requirements/examples, including edge cases a naive first implementation plausibly misses. Tests must not be weakened during a run to make a fix pass.
- At least three specs ship: a URL-shortener core, a markdown table formatter, and a mini text chunker (final names may vary, keep the same spirit and small size).

## Event schema (JSON lines, one event per line)

Every event is a JSON object with these fields:

```json
{
  "seq": 1,
  "ts": "2026-12-12T08:30:00.000+05:30",
  "elapsed_ms": 0,
  "run_id": "20261212-url-shortener-core-a1b2c3",
  "show_id": "url-shortener-core",
  "agent_id": "builder-1",
  "role": "builder",
  "task_id": "shorten",
  "type": "code_written",
  "status": "ok",
  "message": "Wrote shortener.py (42 lines)",
  "data": {}
}
```

- `seq` starts at 1 and increases by 1 with no gaps within a run.
- `ts` is ISO 8601 with timezone. `elapsed_ms` is monotonic milliseconds since run start and never decreases.
- `task_id` may be `null` for run-level events. `data` is always an object.
- `status` is one of `info`, `working`, `ok`, `warning`, `failed`, `fixed`, `skipped`.
- Event `type` is one of:
  - `run_started`, `run_finished`, `run_failed`, `run_gave_up`
  - `spec_loaded`, `plan_created`
  - `task_assigned`, `task_started`, `task_completed`, `task_blocked`
  - `agent_started`, `agent_finished`, `agent_failed`
  - `code_written`, `code_patched`
  - `test_started`, `test_passed`, `test_failed`
  - `mistake_detected`, `diagnosis_created`, `fix_started`, `fix_applied`, `fix_verified`, `fix_failed`
  - `artefact_written`, `show_recorded`
- Mistake/fix arcs link by `data.incident_id` (for example `incident-1`). `mistake_detected`, `diagnosis_created`, `fix_started`, `fix_applied`, and the closing `fix_verified` or `fix_failed` for the same failure share the incident id.
- `test_failed` and `mistake_detected` carry `data.excerpt`: a bounded excerpt of real test output (at most 1200 characters), plus `data.test_name` when known.
- `code_written`/`code_patched` carry `data.path`, `data.lines`, and `data.sha256` of the file after the write. Full file contents are not embedded in events.
- `diagnosis_created` carries `data.diagnosis` (plain-language cause) and `data.evidence` (the failing assertion or error line it is based on).
- `run_finished` carries `data.outcome` (`green`, `gave_up`, or `failed`), `data.tasks_completed`, `data.tasks_total`, `data.incidents`, and `data.incidents_fixed`.

## Show format (`shows/<show-id>/`)

- `events.jsonl` — the exact event log from the execution.
- `show.json` — metadata: `version`, `show_id`, `title`, `spec_id`, `recorded_at`, `outcome`, `duration_ms`, `agents` (id + role), `summary` (tasks, incidents, incidents fixed), `events` (relative path, normally `events.jsonl`), `project` (relative path to final snapshot, normally `project/`).
- `project/` — final generated project files, including the acceptance tests that were run.
- `shows/index.json` — gallery index: `{"version": 1, "shows": [show metadata objects with paths relative to shows/]}`.

## Theatre UI contract (`web/`)

- Vanilla HTML/CSS/JS. No framework, no external resources, no build step.
- Loading state renders immediately; the page must never be a blank screen while data loads. Loading, empty, and error states are all designed states with plain-language text.
- Gallery: loads `../shows/index.json`, lists recorded shows with outcome, duration, incident count, and a link into replay (`?show=<show-id>`).
- Replay: loads the show metadata and `events.jsonl`, derives all state from events, and provides play/pause, speed control, and a scrub slider. Scrubbing backwards must reconstruct state correctly (state is a pure function of events up to the cursor).
- Live mode: `?live=<relative-path-to-events.jsonl>` polls the file, deduplicates by `seq`, appends new events, and follows the tail unless the user has scrubbed away. Poll failures show a visible reconnecting state, not a blank page.
- Layout: agent lanes (avatar/initials, role, current status, current task), a timeline of events, a stage area highlighting the current event, mistake moments visually distinct, and fix arcs drawn or listed as failure → diagnosis → fix → green per incident. Progress shows tasks completed/total and incidents fixed/total.
- Accessibility: keyboard-operable controls, visible focus, `prefers-reduced-motion` respected (no forced animation), colour is never the only signal (status also has text/icon).

## CLI contract

- `theatre run <spec>` — executes a build. `<spec>` is a spec id from `specs/` or a path to a spec JSON file. Options: `--out <dir>` (run workspace; default `runs/<run-id>/`), `--record <shows-dir>` (also write a recorded show), `--max-fix-attempts <n>` override.
- `theatre serve [--port <n>]` — serves the repo root locally so the theatre, shows, and a live event file can be viewed; prints the URL.
- `bin/theatre` is the executable entry point; `python3 -m theatre` works identically.
- Exit codes: `0` run finished green (or serve stopped cleanly), `2` run gave up or finished not-green, `1` usage/spec/IO error.

## Slice ownership

- Slice A (orchestrator + agents + events): `theatre/events.py`, `theatre/agents.py`, `theatre/worker.py`, `theatre/orchestrator.py`, `tests/test_events.py`, `tests/test_orchestrator.py`.
- Slice B (theatre UI): `web/index.html`, `web/theatre.css`, `web/theatre.js`, `tests/test_ui_contract.py`.
- Slice C (specs + CLI): `specs/*.json`, `theatre/cli.py`, `theatre/__main__.py`, `bin/theatre`, `tests/test_cli.py`.
- Coordinator (integration): `README.md`, `shows/**`, `docs/**`, screenshots/GIF, Pages, final verification. Slices must not edit coordinator-owned files except to fix a broken link they introduced.

## Verification bar

- `python3 -m unittest discover -s tests -v` passes with no network and no API keys.
- At least one test drives a full failure → diagnosis → fix → green loop on a fixture spec using real subprocesses and real test execution.
- Recorded shows replay in headless Chromium with zero page errors; gallery and each show load over HTTP.
- CI runs the test suite on Python 3.10 and 3.12.
