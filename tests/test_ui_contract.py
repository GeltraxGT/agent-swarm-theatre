"""Static contract tests for the theatre UI (Slice B).

No network, no browser: these checks pin the binding parts of CONTRACT.md's
"Theatre UI contract" so a refactor cannot quietly drop them.
"""

import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
INDEX = WEB / "index.html"
CSS = WEB / "theatre.css"
JS = WEB / "theatre.js"


def read(path):
    return path.read_text(encoding="utf-8")


class TestFilesExist(unittest.TestCase):
    def test_ui_files_exist(self):
        for path in (INDEX, CSS, JS):
            self.assertTrue(path.is_file(), f"missing {path.relative_to(ROOT)}")

    def test_html_links_local_assets_only(self):
        html = read(INDEX)
        self.assertIn('href="theatre.css"', html)
        self.assertIn('src="theatre.js"', html)


class TestNoExternalResources(unittest.TestCase):
    def test_no_external_urls_anywhere(self):
        for path in (INDEX, CSS, JS):
            # The SVG favicon's xmlns is a namespace identifier, never fetched.
            text = read(path).replace("http://www.w3.org/2000/svg", "")
            self.assertNotRegex(text, r"https?://", f"external URL in {path.name}")
            self.assertNotRegex(text, r"""(?:src|href)\s*=\s*["']//""",
                                f"protocol-relative URL in {path.name}")

    def test_no_css_imports_or_remote_urls(self):
        css = read(CSS)
        self.assertNotIn("@import", css)
        self.assertNotRegex(css, r"url\(\s*['\"]?(?:https?:)?//")

    def test_no_framework_or_build_artifacts(self):
        js = read(JS)
        for marker in ("require(", "import ", "React", "Vue", "angular"):
            self.assertNotIn(marker, js)


class TestLoadingAndStates(unittest.TestCase):
    def test_loading_state_in_static_html(self):
        html = read(INDEX)
        self.assertIn('id="loading-state"', html)
        # Plain-language loading text must render before any JS runs:
        # it lives in the static markup and is not hidden.
        loading = re.search(r'id="loading-state"[^>]*>', html)
        self.assertIsNotNone(loading)
        self.assertNotIn("hidden", loading.group(0))
        self.assertIn("Loading the theatre", html)

    def test_empty_and_error_states_present(self):
        html = read(INDEX)
        for element_id in ("gallery-empty", "gallery-error",
                           "show-empty", "show-error", "reconnecting"):
            self.assertIn(f'id="{element_id}"', html)
        self.assertIn("No shows recorded yet", html)
        self.assertIn("reconnecting", html.lower())

    def test_honest_label_present(self):
        html = read(INDEX)
        self.assertIn("Programmatic agents", html)
        self.assertIn("real execution, real mistakes, real fixes", html)


class TestRequiredControlsAndRegions(unittest.TestCase):
    def test_required_ids_present(self):
        html = read(INDEX)
        for element_id in (
            "gallery-view", "gallery-list", "show-view", "show-title",
            "play-pause", "step-back", "step-forward", "scrub",
            "time-readout", "follow-tail",
            "progress-tasks", "progress-incidents",
            "agent-lanes", "stage", "timeline", "fix-arcs",
            "back-to-gallery",
        ):
            self.assertIn(f'id="{element_id}"', html, f"missing #{element_id}")

    def test_speed_controls_cover_contract_speeds(self):
        html = read(INDEX)
        for speed in ("0.5", "1", "2", "4"):
            self.assertIn(f'data-speed="{speed}"', html)
        self.assertIn("aria-pressed", html)

    def test_scrub_is_labelled_range_input(self):
        html = read(INDEX)
        self.assertRegex(html, r'<input[^>]+type="range"[^>]+id="scrub"')
        self.assertRegex(html, r'<label[^>]+for="scrub"')

    def test_controls_are_native_keyboard_operable_elements(self):
        html = read(INDEX)
        for element_id in ("play-pause", "step-back", "step-forward", "follow-tail"):
            self.assertRegex(html, rf'<button[^>]+id="{element_id}"')


class TestJsBehaviourHooks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = read(JS)

    def test_gallery_fetches_shows_index(self):
        self.assertIn("../shows/index.json", self.js)

    def test_replay_mode_reads_show_param_and_event_log(self):
        self.assertIn('params.get("show")', self.js)
        self.assertIn("show.json", self.js)
        self.assertIn("events.jsonl", self.js)
        self.assertIn("?show=", self.js)

    def test_live_mode_polls_and_dedupes_by_seq(self):
        self.assertIn('params.get("live")', self.js)
        self.assertIn("seenSeq", self.js)
        self.assertRegex(self.js, r"seenSeq\[ev\.seq\]")
        self.assertIn("POLL_MS = 500", self.js)
        self.assertIn("reconnecting", self.js)

    def test_state_is_pure_function_of_events_up_to_cursor(self):
        self.assertIn("function deriveState(events, cursor", self.js)
        self.assertIn("function cursorForTime", self.js)
        self.assertIn("elapsed_ms", self.js)

    def test_mistake_and_fix_arc_handling(self):
        for token in ("mistake_detected", "test_failed", "diagnosis_created",
                      "fix_applied", "fix_verified", "incident_id",
                      "excerpt", "diagnosis"):
            self.assertIn(token, self.js)

    def test_event_text_never_injected_as_html(self):
        # Event messages/excerpts are untrusted text; they must go through
        # textContent, never innerHTML.
        self.assertNotIn("innerHTML", self.js)
        self.assertIn("textContent", self.js)

    def test_reduced_motion_respected_in_js(self):
        self.assertIn("prefers-reduced-motion", self.js)


class TestCssAccessibility(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = read(CSS)

    def test_prefers_reduced_motion_block(self):
        self.assertIn("@media (prefers-reduced-motion: reduce)", self.css)

    def test_visible_focus_style(self):
        self.assertIn(":focus-visible", self.css)

    def test_mistake_moments_distinct_beyond_colour(self):
        # Striped pattern + banner/tag classes, not colour alone.
        self.assertIn("repeating-linear-gradient", self.css)
        self.assertIn(".mistake-banner", self.css)
        self.assertIn(".event-tag-mistake", self.css)

    def test_responsive_breakpoints(self):
        self.assertRegex(self.css, r"@media \(max-width:")


@unittest.skipUnless(shutil.which("node"), "node not available")
class TestJsSyntax(unittest.TestCase):
    def test_theatre_js_parses(self):
        result = subprocess.run(
            ["node", "--check", str(JS)],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
