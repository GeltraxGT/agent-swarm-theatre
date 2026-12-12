# Agent Swarm Theatre

**Crazy Concepts #5 — watch a multi-agent build live: real tasks, real mistakes, real fixes.**

A coordinator plans a small build. Programmatic builder agents write code in
separate processes. A checker runs real acceptance tests against the code the
builder actually wrote. When a test fails, the theatre shows the mistake, the
diagnosis, the fix, and the retest — because every moment on stage comes from a
structured event log written during the actual execution. Nothing is scripted
for show.

**Live gallery:** https://geltraxgt.github.io/agent-swarm-theatre/

![Replay of the URL shortener show: mistake, diagnosis, fix, green](docs/screenshots/theatre-replay.gif)

*Replay of a recorded run, stepped event by event. The builder's first
shortener mints a fresh code on every call; the checker catches it, the fixer
diagnoses from the real failure output, patches, and the retest goes green —
three incidents in one run.*

## The recorded shows

Each show is one real execution, recorded on 2026-12-12. The event log, show
metadata, and final generated project (including the acceptance tests that were
run) ship in [`shows/`](shows/).

| Show | Agents | Incidents | Outcome |
| --- | --- | --- | --- |
| [URL shortener core](shows/url-shortener-core/) | coordinator, planner, builder, checker, fixer | 3 detected, 3 fixed | Finished green |
| [Markdown table formatter](shows/markdown-table-formatter/) | coordinator, planner, builder, checker, fixer | 3 detected, 3 fixed | Finished green |
| [Mini text chunker](shows/mini-text-chunker/) | coordinator, planner, builder, checker, fixer | 2 detected, 2 fixed | Finished green |

What actually went wrong, per show:

- **URL shortener core** — the naive builder salted its hash with a counter, so
  shortening the same URL twice minted two codes (`test_count_reflects_distinct_urls`);
  `resolve()` indexed the dict directly, so an unknown code raised `KeyError`
  instead of returning `None`; and invalid URLs were accepted instead of
  raising `ValueError`. Each failure was diagnosed from the real test output,
  patched, and retested.
- **Markdown table formatter** — the separator line stretched dashes to the
  column width and ignored alignment; ragged rows produced too few cells and
  extra cells overflowed; pipe characters were written raw, breaking the table.
- **Mini text chunker** — the text was sliced every `max_chars` characters,
  splitting words mid-word; then the overlap parameter turned out to be ignored.

![Gallery of recorded shows](docs/screenshots/gallery.png)

![A mistake moment on stage, with the real failing test](docs/screenshots/mistake-moment.png)

## Quickstart

Requires Python 3.10+. No dependencies, no network, no API keys.

```bash
git clone https://github.com/GeltraxGT/agent-swarm-theatre.git
cd agent-swarm-theatre

# Run a build and record it as a show
./bin/theatre run url-shortener-core --record shows
./bin/theatre run markdown-table-formatter
./bin/theatre run mini-text-chunker --max-fix-attempts 3

# Serve the theatre locally (gallery, replay, live mode)
./bin/theatre serve            # http://127.0.0.1:8000/web/
```

`python3 -m theatre` works identically to `./bin/theatre`. A spec can also be
a path to your own spec JSON file (see [`specs/`](specs/) and
[`CONTRACT.md`](CONTRACT.md) for the format).

Exit codes: `0` run finished green, `2` run gave up or finished not-green,
`1` usage/spec/IO error.

### Watching live

While a run executes, its event log is appended line by line. Open the theatre
in live mode to watch the tail:

```
http://127.0.0.1:8000/web/?live=../runs/<run-id>/events.jsonl
```

The page polls the log, deduplicates by sequence number, follows the tail
unless you scrub away, and shows a visible reconnecting state if polling
fails — never a blank screen.

## How it works

```
spec JSON ──► coordinator (orchestrator, main process)
                │  spawns child processes, JSON over stdin/stdout
                ├─► planner   decomposes the spec into tasks
                ├─► builder   writes code into the run workspace
                ├─► checker   writes acceptance tests, runs them for real
                └─► fixer     diagnoses real failure output, patches, retests
                │
                ▼
           events.jsonl  ◄── single source of truth
                │
                ▼
           theatre UI (web/) — gallery, replay, live tail
```

- **Agents are deterministic programmatic workers** running as separate
  processes (`python3 -m theatre.worker <role>`), each with a timeout. A
  worker crash is itself an event (`agent_failed`) and never hangs the run.
- **The event log is the truth.** Every event has a gapless `seq`, monotonic
  `elapsed_ms`, agent, role, task, type, status, message, and data. Mistake →
  diagnosis → fix → verified arcs link by `data.incident_id`;
  `test_failed`/`mistake_detected` carry a bounded excerpt of the real test
  output. The theatre derives all state from events — scrubbing backwards
  reconstructs exactly, because state is a pure function of events up to the
  cursor.
- **Failures are real.** A builder may use a naive first-pass strategy; the
  checker runs real tests against the code actually written. The fixer selects
  its patch by diagnosing the real failing output — if no diagnosis matches,
  it honestly fails rather than blindly applying a known-good version. If the
  loop cannot go green within the attempt budget, the run ends as an honest
  give-up with the last failure preserved.
- **Shows are recordings, not animations.** `theatre run --record shows`
  writes `shows/<id>/events.jsonl` (the exact log), `show.json` metadata, and
  `project/` — the final generated project including the acceptance tests —
  and updates `shows/index.json` for the gallery.

The binding details (event schema, spec format, show format, UI and CLI
contracts) live in [`CONTRACT.md`](CONTRACT.md).

## Tests

```bash
python3 -m unittest discover -s tests -v
```

61 tests: event schema, the full failure → diagnosis → fix → green loop on
real subprocesses with real test execution, honest give-up paths, show
recording, UI contract, and CLI behaviour. CI runs the suite on Python 3.10
and 3.12.

## Honest limits

- **Programmatic agents, not LLMs.** Builders use template strategies for the
  three shipped spec families; this is not general code synthesis and no LLM
  is required or called. The contract allows an optional bring-your-own-key
  LLM hook; this version does not include one.
- **Small specs.** The shipped specs are single-task libraries with 8–12
  acceptance tests each. The orchestrator supports multi-task specs with
  dependencies and two builders, but the builder strategies only cover the
  three families — an unknown spec family fails honestly (`agent_failed`,
  `run_failed`) instead of improvising.
- **Diagnosis is rule-based.** The fixer matches known failure patterns in
  real output. A failure it cannot diagnose ends in `fix_failed` or give-up,
  by design.
- **Runs are fast.** A recorded show is about a second of real execution;
  replay speed controls and event stepping exist because the theatre is for
  watching the arc, not the clock.

## What it could become

- A live window onto real agent fleets: point live mode at any system that
  emits the event schema — CI healers, code-review swarms, research agents —
  and watch mistakes and fixes as they happen.
- LLM-backed builders behind the same worker protocol, with the event log
  keeping them honest.
- Show comparison: replay two runs of the same spec side by side and diff
  their incident arcs.
- A public gallery where anyone can record and publish a show from their own
  spec.

## Crazy Concepts series

1. [Ask My Repos](https://github.com/Geltrax69/ask-my-repos) — RAG over my public repos, cited answers
2. [Commit Archaeologist](https://github.com/Geltrax69/commit-archaeologist) — why does this code exist, from commits, PRs and issues
3. [CI Healer](https://github.com/GeltraxGT/ci-healer) — diagnoses failing GitHub Actions and opens fix PRs
4. [Paper-to-Playable](https://github.com/GeltraxGT/paper-to-playable) — research paper in, interactive demo out
5. **Agent Swarm Theatre** — this repo

## Licence

MIT.
