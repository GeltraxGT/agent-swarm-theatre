"""Deterministic programmatic agents for Agent Swarm Theatre (Slice A).

Honesty label: the builder/fixer logic here is *template-strategy code
generation* for the three shipped spec families (url-shortener-core,
markdown-table-formatter, mini-text-chunker). It is not general program
synthesis and no LLM is involved.

How a run stays honest:

* The builder writes a genuine naive first-pass implementation to disk in
  the run workspace. It plausibly misses edge cases from the spec.
* The checker writes the spec's acceptance tests into the workspace and
  runs them as a real subprocess against the code the builder wrote.
* The fixer may only patch when a diagnosis rule matches the *real*
  failing test output (failing test name / assertion / error line). Each
  rule applies one specific patch for the diagnosed class of failure. If
  no rule matches, or the matching patch is already applied, the fixer
  honestly reports that it cannot fix the failure -- it never blindly
  swaps in a known-good implementation.

Canonical registry keys are ``(spec_id, task_id)``:
``("url-shortener-core", "shorten-resolve")``,
``("markdown-table-formatter", "format-table")`` and
``("mini-text-chunker", "chunk-text")``. As a robustness fallback a family
can also be resolved from the spec id alone, the task id alone, or the
task's file name (``shortener.py`` / ``table.py`` / ``chunker.py``).
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def count_lines(text):
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def safe_join(workspace, relative):
    """Join ``relative`` onto ``workspace``, refusing paths that escape it."""
    workspace = Path(workspace).resolve()
    target = (workspace / relative).resolve()
    if workspace != target and workspace not in target.parents:
        raise ValueError("path %r escapes the run workspace" % (relative,))
    return target


def write_workspace_file(workspace, relative, text):
    target = safe_join(workspace, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return {
        "path": str(Path(relative)),
        "lines": count_lines(text),
        "sha256": sha256_text(text),
    }


# ---------------------------------------------------------------------------
# Naive first-pass implementations (genuinely written, genuinely tested)
#
# Each one is a plausible first attempt that misses edge cases from its
# spec, so real acceptance tests fail against it:
#
# * shortener: same URL shortened twice gets two codes (and count grows),
#   resolve() of an unknown code raises KeyError, invalid URLs accepted.
# * table: separator dashes stretch to column width instead of the fixed
#   markdown tokens and alignment is ignored, ragged/extra rows break the
#   rectangle, pipe characters are not escaped.
# * chunker: text is sliced every max_chars characters, splitting words
#   mid-word, and the overlap parameter is ignored.
# ---------------------------------------------------------------------------

_SHORTENER_NAIVE = '''"""In-memory URL shortener (first pass)."""

import hashlib


class URLShortener:
    """Shorten URLs to short codes and resolve them back."""

    def __init__(self):
        self._by_code = {}
        self._counter = 0

    def shorten(self, url):
        self._counter += 1
        code = hashlib.sha256(
            ("%s#%d" % (url, self._counter)).encode("utf-8")
        ).hexdigest()[:8]
        while code in self._by_code:
            self._counter += 1
            code = hashlib.sha256(
                ("%s#%d" % (url, self._counter)).encode("utf-8")
            ).hexdigest()[:8]
        self._by_code[code] = url
        return code

    def resolve(self, code):
        return self._by_code[code]

    def count(self):
        return len(self._by_code)
'''

_TABLE_NAIVE = '''"""Markdown table formatter (first pass)."""


def _render_cell(value):
    text = str(value).replace("\\r\\n", " ").replace("\\r", " ").replace("\\n", " ")
    return text.strip()


def format_table(headers, rows, align=None):
    if not headers:
        raise ValueError("headers must not be empty")
    if align is not None:
        if len(align) != len(headers):
            raise ValueError("align must have one entry per header")
        for entry in align:
            if entry not in ("left", "centre", "center", "right"):
                raise ValueError("invalid align entry: %r" % (entry,))
    headers = [_render_cell(header) for header in headers]
    rows = [[_render_cell(cell) for cell in row] for row in rows]
    widths = [max(1, len(header)) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            if index < len(widths):
                widths[index] = max(widths[index], len(cell))

    def render(cells):
        return "| " + " | ".join(
            cell.ljust(widths[index]) for index, cell in enumerate(cells)
        ) + " |"

    separator = "| " + " | ".join(
        "-" * widths[index] for index in range(len(headers))
    ) + " |"
    lines = [render(headers), separator]
    lines.extend(render(row) for row in rows)
    return "\\n".join(lines)
'''

_CHUNKER_NAIVE = '''"""Mini text chunker (first pass)."""


def chunk_text(text, max_chars, overlap=0):
    if max_chars < 1:
        raise ValueError("max_chars must be at least 1")
    if overlap < 0:
        raise ValueError("overlap must not be negative")
    if not text or not text.split():
        return []
    return [text[index:index + max_chars]
            for index in range(0, len(text), max_chars)]
'''

# Registry keyed by (spec_id, task_id) -> naive source.
BUILDER_STRATEGIES = {
    ("url-shortener-core", "shorten-resolve"): _SHORTENER_NAIVE,
    ("markdown-table-formatter", "format-table"): _TABLE_NAIVE,
    ("mini-text-chunker", "chunk-text"): _CHUNKER_NAIVE,
}

_FAMILY_BY_SPEC = {spec_id: spec_id for spec_id, _ in BUILDER_STRATEGIES}
_FAMILY_BY_TASK = {task_id: spec_id for spec_id, task_id in BUILDER_STRATEGIES}
_FAMILY_BY_FILE = {
    "shortener.py": "url-shortener-core",
    "table.py": "markdown-table-formatter",
    "chunker.py": "mini-text-chunker",
}


def resolve_family(spec_id, task):
    """Resolve a spec/task to a known strategy family, or None.

    Exact ``(spec_id, task_id)`` first, then spec id, task id, and finally
    the task file name as documented fallbacks.
    """
    task = task or {}
    task_id = task.get("id")
    if (spec_id, task_id) in BUILDER_STRATEGIES:
        return spec_id
    if spec_id in _FAMILY_BY_SPEC:
        return _FAMILY_BY_SPEC[spec_id]
    if task_id in _FAMILY_BY_TASK:
        return _FAMILY_BY_TASK[task_id]
    file_name = Path(task.get("file") or "").name
    return _FAMILY_BY_FILE.get(file_name)


def naive_source(family):
    for (spec_id, _task_id), source in BUILDER_STRATEGIES.items():
        if spec_id == family:
            return source
    return None


# ---------------------------------------------------------------------------
# Fixer patch strategies.
#
# Each patch is a targeted transformation of the current file contents.
# A patch returns the new source, or None when its anchor is missing or the
# patch is already applied (so the fixer can honestly give up instead of
# pretending). Patches for one family are order-independent: any subset can
# be applied in any order and the result still composes.
# ---------------------------------------------------------------------------


def _replace_once(source, old, new):
    if old not in source or new in source:
        return None
    return source.replace(old, new, 1)


# --- URL shortener patches -------------------------------------------------


def _patch_shortener_idempotent(source):
    if "_by_url" in source:
        return None
    source = _replace_once(
        source,
        "        self._by_code = {}\n",
        "        self._by_code = {}\n        self._by_url = {}\n",
    )
    if source is None:
        return None
    source = _replace_once(
        source,
        "    def shorten(self, url):\n",
        "    def shorten(self, url):\n"
        "        if url in self._by_url:\n"
        "            return self._by_url[url]\n",
    )
    if source is None:
        return None
    return _replace_once(
        source,
        "        self._by_code[code] = url\n        return code\n",
        "        self._by_code[code] = url\n"
        "        self._by_url[url] = code\n"
        "        return code\n",
    )


def _patch_shortener_resolve_unknown(source):
    return _replace_once(
        source,
        "    def resolve(self, code):\n        return self._by_code[code]\n",
        "    def resolve(self, code):\n"
        "        try:\n"
        "            return self._by_code.get(code)\n"
        "        except TypeError:\n"
        "            return None\n",
    )


def _patch_shortener_validation(source):
    if "_validate_url" in source:
        return None
    helper = (
        "\n\ndef _validate_url(url):\n"
        "    if not isinstance(url, str) or not url:\n"
        "        raise ValueError(\"url must be a non-empty string\")\n"
        "    if any(char.isspace() for char in url):\n"
        "        raise ValueError(\"url must not contain whitespace\")\n"
        "    for scheme in (\"http://\", \"https://\"):\n"
        "        if url.startswith(scheme):\n"
        "            host = url[len(scheme):].split(\"/\", 1)[0]\n"
        "            host = host.split(\"?\", 1)[0].split(\"#\", 1)[0]\n"
        "            if host:\n"
        "                return\n"
        "            break\n"
        "    raise ValueError(\n"
        "        \"url must start with http:// or https:// and have a host\")\n"
    )
    source = _replace_once(
        source, "import hashlib\n", "import hashlib\n" + helper
    )
    if source is None:
        return None
    # Validation must run before the idempotency cache lookup and before
    # any state changes, so a failed shorten leaves count() unchanged.
    # Anchor on the def line: the cache check (if present) follows it.
    return _replace_once(
        source,
        "    def shorten(self, url):\n",
        "    def shorten(self, url):\n        _validate_url(url)\n",
    )


# --- Markdown table patches ------------------------------------------------


def _patch_table_alignment(source):
    if "_SEPARATOR_TOKENS" in source:
        return None
    helper = (
        '_SEPARATOR_TOKENS = {\n'
        '    None: "---",\n'
        '    "left": ":---",\n'
        '    "centre": ":---:",\n'
        '    "center": ":---:",\n'
        '    "right": "---:",\n'
        '}\n\n\n'
    )
    source = _replace_once(
        source, "def _render_cell(value):", helper + "def _render_cell(value):"
    )
    if source is None:
        return None
    old_block = (
        "    def render(cells):\n"
        '        return "| " + " | ".join(\n'
        "            cell.ljust(widths[index]) for index, cell in enumerate(cells)\n"
        '        ) + " |"\n'
        "\n"
        '    separator = "| " + " | ".join(\n'
        '        "-" * widths[index] for index in range(len(headers))\n'
        '    ) + " |"\n'
    )
    new_block = (
        "    alignments = list(align) if align is not None else [None] * len(headers)\n"
        "\n"
        "    def render(cells):\n"
        "        padded = []\n"
        "        for index, cell in enumerate(cells):\n"
        '            if alignments[index] == "right":\n'
        "                padded.append(cell.rjust(widths[index]))\n"
        '            elif alignments[index] in ("centre", "center"):\n'
        "                padded.append(cell.center(widths[index]))\n"
        "            else:\n"
        "                padded.append(cell.ljust(widths[index]))\n"
        '        return "| " + " | ".join(padded) + " |"\n'
        "\n"
        '    separator = "| " + " | ".join(\n'
        "        _SEPARATOR_TOKENS[alignments[index]]\n"
        "        for index in range(len(headers))\n"
        '    ) + " |"\n'
    )
    return _replace_once(source, old_block, new_block)


def _patch_table_ragged(source):
    return _replace_once(
        source,
        "    rows = [[_render_cell(cell) for cell in row] for row in rows]\n",
        "    rows = [[_render_cell(cell) for cell in row] for row in rows]\n"
        "    rows = [\n"
        '        (row + [""] * len(headers))[:len(headers)] for row in rows\n'
        "    ]\n",
    )


def _patch_table_pipe_escape(source):
    return _replace_once(
        source,
        "    return text.strip()\n",
        '    return text.strip().replace("|", "\\\\|")\n',
    )


# --- Text chunker patches --------------------------------------------------

_CHUNKER_GREEDY = '''    words = text.split()
    chunks = []
    start = 0
    while start < len(words):
        end = start
        length = 0
        while end < len(words):
            extra = len(words[end]) if end == start else len(words[end]) + 1
            if end > start and length + extra > max_chars:
                break
            length += extra
            end += 1
            if length > max_chars:
                # A single word longer than max_chars is its own chunk.
                break
        chunks.append(" ".join(words[start:end]))
        start = end
    return chunks
'''

_CHUNKER_OVERLAP = '''    words = text.split()
    chunks = []
    index = 0
    previous = []
    while index < len(words):
        if len(words[index]) > max_chars:
            # A single over-long word is always its own chunk, even
            # when overlap is requested.
            previous = [words[index]]
            chunks.append(words[index])
            index += 1
            continue
        repeated = previous[-overlap:] if overlap else []
        # Drop the earliest repeated words until the repeated words plus
        # the next new word fit; every chunk gets >= 1 new word.
        while repeated and len(" ".join(repeated + [words[index]])) > max_chars:
            repeated = repeated[1:]
        chunk_words = repeated + [words[index]]
        index += 1
        while (index < len(words)
               and len(" ".join(chunk_words + [words[index]])) <= max_chars):
            chunk_words.append(words[index])
            index += 1
        chunks.append(" ".join(chunk_words))
        previous = chunk_words
    return chunks
'''

_CHUNKER_SLICE = (
    "    return [text[index:index + max_chars]\n"
    "            for index in range(0, len(text), max_chars)]\n"
)


def _patch_chunker_word_boundaries(source):
    return _replace_once(source, _CHUNKER_SLICE, _CHUNKER_GREEDY)


def _patch_chunker_overlap(source):
    # Overlap repeats trailing *words*, so it can only be implemented on
    # top of word-based chunking. If the naive character slicing is still
    # in place, this patch replaces it with the word-based algorithm that
    # also honours overlap; if greedy word packing is already present, it
    # swaps that block for the overlap-aware version.
    patched = _replace_once(source, _CHUNKER_SLICE, _CHUNKER_OVERLAP)
    if patched is not None:
        return patched
    return _replace_once(source, _CHUNKER_GREEDY, _CHUNKER_OVERLAP)


def _patch_chunker_empty(source):
    return _replace_once(
        source,
        "    if not text:\n        return []\n",
        "    if not text or not text.split():\n        return []\n",
    )


def _patch_chunker_validation(source):
    if "max_chars must be at least 1" in source:
        return None
    return _replace_once(
        source,
        "def chunk_text(text, max_chars, overlap=0):\n",
        "def chunk_text(text, max_chars, overlap=0):\n"
        "    if max_chars < 1:\n"
        "        raise ValueError(\"max_chars must be at least 1\")\n"
        "    if overlap < 0:\n"
        "        raise ValueError(\"overlap must not be negative\")\n",
    )


# Diagnosis rules per family, in priority order. A rule fires only when one
# of its patterns matches the real failing test name or output excerpt.
# ``diagnosis`` is the plain-language cause shown in the theatre.
DIAGNOSIS_RULES = {
    "url-shortener-core": [
        {
            "id": "shortener-validation",
            "patterns": [
                r"invalid",
                r"valueerror not raised",
                r"reject",
                r"empty url",
                r"no host",
                r"ftp",
            ],
            "diagnosis": (
                "shorten() accepts invalid URLs instead of raising "
                "ValueError: it never checks that the input is a string "
                "with no whitespace, an http:// or https:// scheme, and "
                "a non-empty host."
            ),
            "patch": _patch_shortener_validation,
        },
        {
            "id": "shortener-resolve-unknown",
            "patterns": [
                r"keyerror",
                r"unknown",
                r"does-not-exist",
                r"resolve.*none",
                r"instances_are_independent",
                r"only-in-a",
            ],
            "diagnosis": (
                "resolve() indexes the code dict directly, so an unknown "
                "code raises KeyError instead of returning None."
            ),
            "patch": _patch_shortener_resolve_unknown,
        },
        {
            "id": "shortener-idempotent",
            "patterns": [
                r"same_url",
                r"twice",
                r"idempot",
                r"duplicate",
                r"count_reflects",
                r"count\(\)",
                r"count_stays",
            ],
            "diagnosis": (
                "shorten() mints a fresh code on every call because the "
                "hash is salted with a counter and there is no URL-to-code "
                "cache, so shortening the same URL twice returns two "
                "codes and inflates count()."
            ),
            "patch": _patch_shortener_idempotent,
        },
    ],
    "markdown-table-formatter": [
        {
            "id": "table-pipe-escape",
            "patterns": [r"pipe", r"escape", r"\\\|"],
            "diagnosis": (
                "Pipe characters in headers/cells are written out raw, "
                "which breaks the markdown table structure; they must be "
                "escaped as \\| (and the escaped form counts for width)."
            ),
            "patch": _patch_table_pipe_escape,
        },
        {
            "id": "table-ragged-rows",
            "patterns": [
                r"ragged",
                r"extra_cells",
                r"truncat",
                r"padded_with_empty",
                r"indexerror",
            ],
            "diagnosis": (
                "Rows are rendered as-is, so a ragged row produces too "
                "few cells and a row with extra cells overflows the "
                "header width; rows must be padded with empty cells or "
                "truncated to the number of headers."
            ),
            "patch": _patch_table_ragged,
        },
        {
            "id": "table-alignment",
            "patterns": [
                r"align",
                r"centre",
                r"center",
                r"separator",
                r":---",
                r"---:",
                r"basic_table",
                r"column_width",
                r"empty_rows",
                r"no_trailing_newline",
            ],
            "diagnosis": (
                "The separator line stretches dashes to the column width "
                "and alignment is ignored; markdown uses fixed separator "
                "tokens (---, :---, :---:, ---:) and the align entries "
                "must also align the cell content."
            ),
            "patch": _patch_table_alignment,
        },
    ],
    "mini-text-chunker": [
        {
            "id": "chunker-overlap",
            "patterns": [r"overlap", r"repeat"],
            "diagnosis": (
                "The overlap parameter is ignored: chunks after the first "
                "must repeat up to that many trailing words of the "
                "previous chunk (dropping the earliest repeated words "
                "until they fit with the next new word)."
            ),
            "patch": _patch_chunker_overlap,
        },
        {
            "id": "chunker-empty",
            "patterns": [r"empty", r"whitespace_only", r"blank"],
            "diagnosis": (
                "Whitespace-only text is chunked instead of returning an "
                "empty list."
            ),
            "patch": _patch_chunker_empty,
        },
        {
            "id": "chunker-validation",
            "patterns": [r"invalid_arguments", r"max_chars", r"valueerror not raised"],
            "diagnosis": (
                "chunk_text() does not validate its arguments: max_chars "
                "below 1 and negative overlap must raise ValueError."
            ),
            "patch": _patch_chunker_validation,
        },
        {
            "id": "chunker-word-boundaries",
            "patterns": [
                r"mid_word",
                r"word",
                r"boundary",
                r"greedy",
                r"within_limit",
                r"exact_fit",
                r"whitespace_normalised",
                r"preserves_all_words",
                r"single_chunk",
                r"longer_than_max",
            ],
            "diagnosis": (
                "The text is sliced every max_chars characters, splitting "
                "words mid-word and keeping raw whitespace; chunks must "
                "pack whole words greedily within max_chars (a single "
                "over-long word becomes its own chunk)."
            ),
            "patch": _patch_chunker_word_boundaries,
        },
    ],
}


def extract_evidence(excerpt, test_name=None):
    """Pull the failing assertion / error line out of real test output."""
    lines = [line.rstrip() for line in (excerpt or "").splitlines()]
    for line in reversed(lines):
        stripped = line.strip()
        if re.match(
            r"^(AssertionError|KeyError|ValueError|TypeError|IndexError|"
            r"AttributeError|NameError|ImportError|ModuleNotFoundError)\b",
            stripped,
        ):
            return stripped[:300]
    for line in reversed(lines):
        if line.strip():
            return line.strip()[:300]
    return ("test %s failed" % test_name) if test_name else "test run failed"


def diagnose(family, test_name, excerpt, source):
    """Match a diagnosis rule against real failing output.

    Returns a dict with strategy_id/diagnosis/evidence, or None when no
    rule matches or every matching patch is already applied. The fixer
    must not patch on a None diagnosis.
    """
    haystack = "%s\n%s" % (test_name or "", excerpt or "")
    for rule in DIAGNOSIS_RULES.get(family, []):
        if not any(re.search(pattern, haystack, re.IGNORECASE)
                   for pattern in rule["patterns"]):
            continue
        if rule["patch"](source) is None:
            # Already applied (or anchor gone): this rule cannot be the
            # actionable cause; keep looking at other matching rules.
            continue
        return {
            "strategy_id": rule["id"],
            "diagnosis": rule["diagnosis"],
            "evidence": extract_evidence(excerpt, test_name),
        }
    return None


def apply_patch(family, strategy_id, source):
    """Apply one named patch strategy; returns new source or None."""
    for rule in DIAGNOSIS_RULES.get(family, []):
        if rule["id"] == strategy_id:
            return rule["patch"](source)
    return None


# ---------------------------------------------------------------------------
# Planner
# ---------------------------------------------------------------------------


def plan_spec(spec):
    """Validate a spec and produce a task plan with builder assignments.

    Tasks are ordered so dependencies come first (spec order breaks ties).
    Tasks at the same dependency level are independent and are assigned
    round-robin across the builders (1 or 2, per the contract), so
    independent tasks go to different builders when two are requested.
    """
    if not isinstance(spec, dict):
        raise ValueError("spec must be a JSON object")
    spec_id = spec.get("id")
    if not spec_id or not isinstance(spec_id, str):
        raise ValueError("spec is missing a string 'id'")
    tasks = spec.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("spec %r must define at least one task" % spec_id)

    by_id = {}
    for task in tasks:
        if not isinstance(task, dict) or not task.get("id"):
            raise ValueError("every task needs an 'id'")
        if task["id"] in by_id:
            raise ValueError("duplicate task id %r" % task["id"])
        if not task.get("file"):
            raise ValueError("task %r is missing its 'file'" % task["id"])
        by_id[task["id"]] = task
    for task in tasks:
        for dep in task.get("depends_on") or []:
            if dep not in by_id:
                raise ValueError(
                    "task %r depends on unknown task %r" % (task["id"], dep)
                )

    # Dependency levels (longest chain), with cycle detection.
    levels = {}

    def level(task_id, trail):
        if task_id in levels:
            return levels[task_id]
        if task_id in trail:
            raise ValueError("dependency cycle involving task %r" % task_id)
        deps = by_id[task_id].get("depends_on") or []
        value = 0 if not deps else 1 + max(
            level(dep, trail + (task_id,)) for dep in deps
        )
        levels[task_id] = value
        return value

    ordered = sorted(
        tasks, key=lambda t: (level(t["id"], ()), tasks.index(t))
    )

    try:
        builders = int(spec.get("builders", 1))
    except (TypeError, ValueError):
        builders = 1
    builders = max(1, min(2, builders))

    planned = []
    per_level_counter = {}
    for task in ordered:
        lvl = levels[task["id"]]
        slot = per_level_counter.get(lvl, 0)
        per_level_counter[lvl] = slot + 1
        planned.append(
            {
                "id": task["id"],
                "title": task.get("title") or task["id"],
                "file": task["file"],
                "depends_on": list(task.get("depends_on") or []),
                "requirements": list(task.get("requirements") or []),
                "assigned_to": "builder-%d" % (slot % builders + 1),
            }
        )
    return {"spec_id": spec_id, "builders": builders, "tasks": planned}


# ---------------------------------------------------------------------------
# Builder / checker / fixer job implementations (run inside worker.py)
# ---------------------------------------------------------------------------


def build_task(spec_id, task, workspace):
    """Write the naive first-pass implementation for one task."""
    family = resolve_family(spec_id, task)
    if family is None:
        return {
            "ok": False,
            "error": (
                "no builder strategy for spec %r task %r file %r "
                "(known families: %s)"
                % (
                    spec_id,
                    (task or {}).get("id"),
                    (task or {}).get("file"),
                    ", ".join(sorted(_FAMILY_BY_SPEC)),
                )
            ),
        }
    info = write_workspace_file(workspace, task["file"], naive_source(family))
    info.update({"ok": True, "family": family, "strategy": "naive-first-pass"})
    return info


def acceptance_test_spec(spec):
    """Return (file, source) for the spec's acceptance tests."""
    tests = spec.get("tests") or {}
    if isinstance(tests, str):
        return "test_project.py", tests
    source = tests.get("source") or spec.get("test_source")
    file_name = tests.get("file") or "test_project.py"
    return file_name, source


def _bounded_excerpt(text, limit=1200):
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    head = text[:400]
    tail = text[-(limit - len(head) - 20):]
    return head + "\n...[truncated]...\n" + tail


def _parse_test_output(output, returncode):
    """Extract failing test names and a bounded excerpt of the first failure.

    "First" means earliest in execution order (the verbose per-test lines),
    not the order unittest prints failure blocks (errors before failures).
    That keeps each incident anchored to one test the fixer can verifiably
    clear on retest.
    """
    failing = []
    for match in re.finditer(
        r"^(\w+) \(.*\) \.\.\. (?:FAIL|ERROR)$", output, re.MULTILINE
    ):
        if match.group(1) not in failing:
            failing.append(match.group(1))
    if not failing:
        for match in re.finditer(r"^(?:FAIL|ERROR): (\w+)", output, re.MULTILINE):
            if match.group(1) not in failing:
                failing.append(match.group(1))

    excerpt = ""
    lines = output.splitlines()
    first = failing[0] if failing else None
    for index, line in enumerate(lines):
        if (line.startswith("FAIL:") or line.startswith("ERROR:")) and (
            first is None or line.split(":", 1)[1].strip().startswith(first + " ")
            or line.split(":", 1)[1].strip() == first
        ):
            block = [line]
            for following in lines[index + 1:]:
                if (
                    following.startswith("=====")
                    or following.startswith("FAIL:")
                    or following.startswith("ERROR:")
                    or following.startswith("Ran ")
                ):
                    break
                block.append(following)
            excerpt = "\n".join(block).strip()
            break
    if not excerpt and returncode != 0:
        excerpt = output.strip()

    ran = re.search(r"^Ran (\d+) tests?", output, re.MULTILINE)
    return {
        "failing_tests": failing,
        "test_name": failing[0] if failing else None,
        "excerpt": _bounded_excerpt(excerpt),
        "tests_run": int(ran.group(1)) if ran else None,
    }


def run_acceptance_tests(spec, workspace, timeout=20):
    """Write the spec's acceptance tests and run them as a subprocess.

    Returns ok=True when the checker itself worked (pass or fail is in
    ``passed``); ok=False only when there is nothing runnable.
    """
    workspace = Path(workspace)
    file_name, source = acceptance_test_spec(spec)
    if not source:
        return {
            "ok": False,
            "error": "spec %r carries no acceptance test source" % spec.get("id"),
        }
    info = write_workspace_file(workspace, file_name, source)
    module = Path(file_name).stem
    env = dict(os.environ)
    env["PYTHONPATH"] = str(workspace.resolve()) + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "-v", module],
            cwd=str(workspace),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        output = (proc.stdout or "") + (proc.stderr or "")
        parsed = _parse_test_output(output, proc.returncode)
        return {
            "ok": True,
            "passed": proc.returncode == 0,
            "returncode": proc.returncode,
            "timed_out": False,
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "test_file": info,
            **parsed,
        }
    except subprocess.TimeoutExpired as exc:
        partial = ""
        if exc.stdout:
            partial += exc.stdout.decode() if isinstance(exc.stdout, bytes) else exc.stdout
        if exc.stderr:
            partial += exc.stderr.decode() if isinstance(exc.stderr, bytes) else exc.stderr
        return {
            "ok": True,
            "passed": False,
            "returncode": None,
            "timed_out": True,
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "test_file": info,
            "failing_tests": [],
            "test_name": None,
            "excerpt": _bounded_excerpt(
                "Acceptance tests timed out after %ss.\n%s" % (timeout, partial)
            ),
            "tests_run": None,
        }


def fixer_diagnose(spec_id, candidates, test_name, excerpt, workspace):
    """Diagnose a failure against the candidate task files (no writes)."""
    for task in candidates:
        family = resolve_family(spec_id, task)
        if family is None:
            continue
        target = safe_join(workspace, task["file"])
        if not target.exists():
            continue
        source = target.read_text(encoding="utf-8")
        result = diagnose(family, test_name, excerpt, source)
        if result is not None:
            result.update(
                {
                    "ok": True,
                    "matched": True,
                    "family": family,
                    "task_id": task["id"],
                    "file": task["file"],
                }
            )
            return result
    return {
        "ok": True,
        "matched": False,
        "diagnosis": (
            "No diagnosis rule matched the failing test output, so the "
            "fixer will not guess a patch."
        ),
        "evidence": extract_evidence(excerpt, test_name),
    }


def fixer_patch(spec_id, task, strategy_id, workspace):
    """Apply a previously diagnosed patch strategy to the task file."""
    family = resolve_family(spec_id, task)
    if family is None:
        return {"ok": False, "error": "no fixer strategy family for task %r"
                % ((task or {}).get("id"),)}
    target = safe_join(workspace, task["file"])
    source = target.read_text(encoding="utf-8")
    patched = apply_patch(family, strategy_id, source)
    if patched is None or patched == source:
        return {
            "ok": True,
            "fixed": False,
            "reason": (
                "patch strategy %r no longer applies to %s "
                "(already applied or anchor missing)"
                % (strategy_id, task["file"])
            ),
        }
    info = write_workspace_file(workspace, task["file"], patched)
    info.update({"ok": True, "fixed": True, "strategy_id": strategy_id})
    return info
