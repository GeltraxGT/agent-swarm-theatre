"""Structured event log for Agent Swarm Theatre (Slice A).

The event log is the single source of truth for a run: one JSON object per
line (JSONL), appended and flushed as each event happens so a live theatre
page can poll the file and see events in real time.

Schema is binding per CONTRACT.md:
  seq (gapless, from 1), ts (ISO 8601 with timezone), elapsed_ms (monotonic
  milliseconds since run start, never decreasing), run_id, show_id,
  agent_id, role, task_id (may be null), type, status, message, data (object).
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

EVENT_TYPES = frozenset(
    {
        "run_started",
        "run_finished",
        "run_failed",
        "run_gave_up",
        "spec_loaded",
        "plan_created",
        "task_assigned",
        "task_started",
        "task_completed",
        "task_blocked",
        "agent_started",
        "agent_finished",
        "agent_failed",
        "code_written",
        "code_patched",
        "test_started",
        "test_passed",
        "test_failed",
        "mistake_detected",
        "diagnosis_created",
        "fix_started",
        "fix_applied",
        "fix_verified",
        "fix_failed",
        "artefact_written",
        "show_recorded",
    }
)

STATUSES = frozenset(
    {"info", "working", "ok", "warning", "failed", "fixed", "skipped"}
)

ROLES = frozenset({"coordinator", "planner", "builder", "checker", "fixer"})


class EventLog:
    """Append-only JSONL event log for one run.

    If the file already contains events (for example a resumed append),
    ``seq`` continues after the last existing line so the sequence stays
    gapless within the file. The orchestrator normally starts each run in a
    fresh directory, so ``seq`` starts at 1.
    """

    def __init__(self, path, run_id, show_id):
        self.path = Path(path)
        self.run_id = run_id
        self.show_id = show_id
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._seq = 0
        if self.path.exists():
            with self.path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    if line.strip():
                        self._seq += 1
        self._started = time.perf_counter()
        self._last_elapsed_ms = 0
        self._lock = threading.Lock()
        self._handle = self.path.open("a", encoding="utf-8")

    @property
    def seq(self):
        """Sequence number of the most recently emitted event (0 if none)."""
        return self._seq

    def elapsed_ms(self):
        """Monotonic milliseconds since this log was opened."""
        return max(
            self._last_elapsed_ms,
            int((time.perf_counter() - self._started) * 1000),
        )

    def emit(self, agent_id, role, task_id, type, status, message, data=None):
        """Validate and append one event; returns the event dict.

        Raises ValueError for an unknown event type, status, or role, or if
        ``data`` is not a JSON object (dict) / None.
        """
        if type not in EVENT_TYPES:
            raise ValueError(
                "unknown event type %r (expected one of %s)"
                % (type, ", ".join(sorted(EVENT_TYPES)))
            )
        if status not in STATUSES:
            raise ValueError(
                "unknown event status %r (expected one of %s)"
                % (status, ", ".join(sorted(STATUSES)))
            )
        if role not in ROLES:
            raise ValueError(
                "unknown agent role %r (expected one of %s)"
                % (role, ", ".join(sorted(ROLES)))
            )
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise ValueError("event data must be an object (dict), got %s"
                             % data.__class__.__name__)

        with self._lock:
            self._seq += 1
            elapsed = self.elapsed_ms()
            self._last_elapsed_ms = elapsed
            event = {
                "seq": self._seq,
                "ts": datetime.now(timezone.utc).astimezone().isoformat(
                    timespec="milliseconds"
                ),
                "elapsed_ms": elapsed,
                "run_id": self.run_id,
                "show_id": self.show_id,
                "agent_id": agent_id,
                "role": role,
                "task_id": task_id,
                "type": type,
                "status": status,
                "message": message,
                "data": dict(data),
            }
            self._handle.write(json.dumps(event, ensure_ascii=False) + "\n")
            # Flush on every event: live polling must see events as they happen.
            self._handle.flush()
            return event

    def close(self):
        if not self._handle.closed:
            self._handle.flush()
            self._handle.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def load_events(path):
    """Load all events from a JSONL event log file, in file order."""
    events = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                events.append(json.loads(line))
    return events
