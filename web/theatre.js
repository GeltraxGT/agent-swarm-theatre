/*
 * Agent Swarm Theatre — vanilla JS, no framework, no external resources.
 *
 * Modes:
 *   (default)        Gallery: fetch ../shows/index.json
 *   ?show=<show-id>  Replay: fetch ../shows/<id>/show.json + events.jsonl
 *   ?live=<path>     Live: poll a relative events.jsonl path, dedupe by seq
 *
 * The event log is the single source of truth. All on-stage state is a pure
 * function of the events up to the cursor, so scrubbing backwards rebuilds
 * exactly the state that was shown on the way forwards.
 */
"use strict";

/* ------------------------------------------------------------------ */
/* Constants                                                           */
/* ------------------------------------------------------------------ */

var POLL_MS = 500;
var SPEEDS = [0.5, 1, 2, 4];

var STATUS_META = {
  info:    { icon: "i",      label: "Info" },
  working: { icon: "\u25D0", label: "Working" },
  ok:      { icon: "\u2713", label: "OK" },
  warning: { icon: "!",      label: "Warning" },
  failed:  { icon: "\u2715", label: "Failed" },
  fixed:   { icon: "\u271A", label: "Fixed" },
  skipped: { icon: "\u21B7", label: "Skipped" },
  waiting: { icon: "\u2026", label: "Waiting" }
};

var OUTCOME_META = {
  green:   { icon: "\u2713", label: "Finished green" },
  gave_up: { icon: "!",      label: "Gave up honestly" },
  failed:  { icon: "\u2715", label: "Run failed" }
};

var MISTAKE_TYPES = { mistake_detected: true, test_failed: true };

/* ------------------------------------------------------------------ */
/* Small DOM helpers (textContent only — event text is never HTML)     */
/* ------------------------------------------------------------------ */

function el(tag, className, text) {
  var node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function byId(id) { return document.getElementById(id); }

function show(node) { node.hidden = false; }
function hide(node) { node.hidden = true; }

function statusBadge(status) {
  var meta = STATUS_META[status] || STATUS_META.info;
  var wrap = el("span", "status status-" + (STATUS_META[status] ? status : "info"));
  var icon = el("span", "status-icon", meta.icon);
  icon.setAttribute("aria-hidden", "true");
  wrap.appendChild(icon);
  wrap.appendChild(el("span", null, meta.label));
  return wrap;
}

function formatClock(ms) {
  if (!isFinite(ms) || ms < 0) ms = 0;
  var totalSeconds = ms / 1000;
  var minutes = Math.floor(totalSeconds / 60);
  var seconds = totalSeconds - minutes * 60;
  var secText = seconds.toFixed(1);
  if (seconds < 10) secText = "0" + secText;
  return minutes + ":" + secText;
}

function formatDuration(ms) {
  if (ms === null || ms === undefined || !isFinite(ms)) return "duration unknown";
  if (ms < 1000) return Math.round(ms) + " ms";
  if (ms < 60000) return (ms / 1000).toFixed(1).replace(/\.0$/, "") + " s";
  return formatClock(ms) + " min";
}

function humanizeType(type) {
  return String(type || "event").replace(/_/g, " ");
}

function initialsFor(agentId, role) {
  var source = String(agentId || role || "?");
  var parts = source.split(/[-_\s]+/).filter(Boolean);
  var letters = "";
  for (var i = 0; i < parts.length && letters.length < 2; i++) {
    letters += parts[i].charAt(0).toUpperCase();
  }
  return letters || "?";
}

var reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

/* ------------------------------------------------------------------ */
/* Event parsing                                                       */
/* ------------------------------------------------------------------ */

function parseEventsJsonl(text) {
  var events = [];
  var lines = String(text || "").split(/\r?\n/);
  for (var i = 0; i < lines.length; i++) {
    var line = lines[i].trim();
    if (!line) continue;
    try {
      var event = JSON.parse(line);
      if (event && typeof event === "object") events.push(normalizeEvent(event));
    } catch (err) {
      /* A torn final line during a live write is expected; skip it and
         pick it up complete on the next poll. */
    }
  }
  return events;
}

function normalizeEvent(event) {
  if (!event.data || typeof event.data !== "object") event.data = {};
  if (typeof event.elapsed_ms !== "number" || !isFinite(event.elapsed_ms)) {
    event.elapsed_ms = 0;
  }
  if (typeof event.seq !== "number") event.seq = 0;
  return event;
}

function sortEvents(events) {
  return events.slice().sort(function (a, b) {
    if (a.seq !== b.seq) return a.seq - b.seq;
    return a.elapsed_ms - b.elapsed_ms;
  });
}

/* ------------------------------------------------------------------ */
/* Pure state derivation: events up to cursor -> everything on stage   */
/* ------------------------------------------------------------------ */

function deriveState(events, cursor, seedAgents, knownTotals) {
  var agents = [];
  var agentById = {};
  var tasksCompleted = {};
  var tasksSeen = {};
  var incidents = {};       // incident_id -> arc record
  var incidentOrder = [];
  var tasksTotal = knownTotals.tasksTotal || 0;
  var incidentsTotal = knownTotals.incidentsTotal || 0;

  function ensureAgent(agentId, role) {
    if (!agentId) return null;
    if (!agentById[agentId]) {
      var agent = {
        id: agentId,
        role: role || "agent",
        status: "waiting",
        currentTask: null,
        lastMessage: null,
        lastSeq: 0
      };
      agentById[agentId] = agent;
      agents.push(agent);
    }
    if (role) agentById[agentId].role = role;
    return agentById[agentId];
  }

  (seedAgents || []).forEach(function (seed) {
    if (seed && seed.id) ensureAgent(seed.id, seed.role);
  });

  function ensureIncident(incidentId) {
    if (!incidents[incidentId]) {
      incidents[incidentId] = {
        id: incidentId,
        failure: null,
        diagnosis: null,
        fixStarted: null,
        fixApplied: null,
        verified: null,
        fixFailed: null
      };
      incidentOrder.push(incidentId);
    }
    return incidents[incidentId];
  }

  var upto = Math.min(cursor, events.length - 1);
  for (var i = 0; i <= upto; i++) {
    var ev = events[i];
    var agent = ensureAgent(ev.agent_id, ev.role);
    if (agent) {
      agent.status = STATUS_META[ev.status] ? ev.status : "info";
      agent.lastMessage = ev.message || null;
      agent.lastSeq = ev.seq;
      /* The coordinator assigns tasks; it does not hold them. */
      if (ev.task_id && agent.role !== "coordinator") agent.currentTask = ev.task_id;
      if (ev.type === "task_completed" || ev.type === "task_blocked") {
        agents.forEach(function (other) {
          if (other.currentTask === ev.task_id) other.currentTask = null;
        });
      }
      if (ev.type === "agent_finished" || ev.type === "agent_failed") {
        agent.currentTask = null;
      }
    }

    if (ev.task_id) tasksSeen[ev.task_id] = true;
    if (ev.type === "task_completed" && ev.task_id) {
      tasksCompleted[ev.task_id] = true;
    }

    var data = ev.data || {};
    if (ev.type === "plan_created") {
      if (typeof data.tasks_total === "number") tasksTotal = Math.max(tasksTotal, data.tasks_total);
      if (typeof data.task_count === "number") tasksTotal = Math.max(tasksTotal, data.task_count);
      if (Array.isArray(data.tasks)) tasksTotal = Math.max(tasksTotal, data.tasks.length);
      if (typeof data.tasks === "number") tasksTotal = Math.max(tasksTotal, data.tasks);
    }
    if (ev.type === "run_finished" || ev.type === "run_gave_up" || ev.type === "run_failed") {
      if (typeof data.tasks_total === "number") tasksTotal = Math.max(tasksTotal, data.tasks_total);
      if (typeof data.incidents === "number") incidentsTotal = Math.max(incidentsTotal, data.incidents);
    }

    var incidentId = data.incident_id;
    if (incidentId) {
      var arc = ensureIncident(String(incidentId));
      if (ev.type === "mistake_detected" || ev.type === "test_failed") {
        if (!arc.failure) arc.failure = ev;
      } else if (ev.type === "diagnosis_created") {
        arc.diagnosis = ev;
      } else if (ev.type === "fix_started") {
        arc.fixStarted = ev;
      } else if (ev.type === "fix_applied" || ev.type === "code_patched") {
        arc.fixApplied = ev;
      } else if (ev.type === "fix_verified") {
        arc.verified = ev;
      } else if (ev.type === "fix_failed") {
        arc.fixFailed = ev;
      }
    }
  }

  var completedCount = Object.keys(tasksCompleted).length;
  var seenCount = Object.keys(tasksSeen).length;
  if (!tasksTotal) tasksTotal = seenCount;
  tasksTotal = Math.max(tasksTotal, completedCount);

  var arcs = incidentOrder.map(function (id) { return incidents[id]; });
  var fixedCount = arcs.filter(function (arc) { return !!arc.verified; }).length;
  if (!incidentsTotal) incidentsTotal = arcs.length;
  incidentsTotal = Math.max(incidentsTotal, arcs.length);

  return {
    agents: agents,
    current: upto >= 0 ? events[upto] : null,
    cursor: upto,
    tasksCompleted: completedCount,
    tasksTotal: tasksTotal,
    incidentsFixed: fixedCount,
    incidentsTotal: incidentsTotal,
    arcs: arcs
  };
}

/* ------------------------------------------------------------------ */
/* Gallery                                                             */
/* ------------------------------------------------------------------ */

function summaryNumber(showMeta, keys) {
  var summary = (showMeta && showMeta.summary) || {};
  for (var i = 0; i < keys.length; i++) {
    if (typeof summary[keys[i]] === "number") return summary[keys[i]];
    if (typeof showMeta[keys[i]] === "number") return showMeta[keys[i]];
  }
  return null;
}

function renderGallery(shows) {
  var list = byId("gallery-list");
  list.textContent = "";
  hide(byId("gallery-empty"));
  hide(byId("gallery-error"));

  if (!shows.length) {
    show(byId("gallery-empty"));
    return;
  }

  shows.forEach(function (showMeta) {
    var showId = showMeta.show_id || showMeta.id || "";
    var card = el("a", "show-card");
    card.href = "?show=" + encodeURIComponent(showId);

    var outcome = showMeta.outcome || "unknown";
    var outcomeMeta = OUTCOME_META[outcome];
    var badge = el("span", "outcome-badge outcome-" + (outcomeMeta ? outcome : "unknown"));
    badge.appendChild(el("span", null, outcomeMeta ? outcomeMeta.icon : "?"));
    badge.appendChild(el("span", null, outcomeMeta ? outcomeMeta.label : "Outcome: " + outcome));
    card.appendChild(badge);

    card.appendChild(el("h3", "show-card-title", showMeta.title || showId || "Untitled show"));

    var metaBits = [];
    if (showMeta.spec_id) metaBits.push("Spec: " + showMeta.spec_id);
    if (showMeta.recorded_at) {
      var when = new Date(showMeta.recorded_at);
      if (!isNaN(when.getTime())) metaBits.push("Recorded " + when.toLocaleString());
    }
    if (Array.isArray(showMeta.agents) && showMeta.agents.length) {
      metaBits.push(showMeta.agents.length + (showMeta.agents.length === 1 ? " agent" : " agents"));
    }
    if (metaBits.length) card.appendChild(el("p", "show-card-meta", metaBits.join("  \u00B7  ")));

    var incidents = summaryNumber(showMeta, ["incidents", "incidents_total"]);
    var incidentsFixed = summaryNumber(showMeta, ["incidents_fixed", "fixed"]);
    var tasks = summaryNumber(showMeta, ["tasks", "tasks_total"]);
    var tasksCompleted = summaryNumber(showMeta, ["tasks_completed", "completed"]);

    var stats = el("p", "show-card-stats");
    var duration = el("span");
    duration.appendChild(el("strong", null, formatDuration(showMeta.duration_ms)));
    duration.appendChild(document.createTextNode(" run"));
    stats.appendChild(duration);

    if (incidents !== null) {
      var inc = el("span");
      var fixedText = incidentsFixed === null ? "?" : String(incidentsFixed);
      inc.appendChild(el("strong", null, fixedText + " / " + incidents));
      inc.appendChild(document.createTextNode(" incidents fixed"));
      stats.appendChild(inc);
    }
    if (tasks !== null) {
      var t = el("span");
      var doneText = tasksCompleted === null ? "?" : String(tasksCompleted);
      t.appendChild(el("strong", null, doneText + " / " + tasks));
      t.appendChild(document.createTextNode(" tasks completed"));
      stats.appendChild(t);
    }
    card.appendChild(stats);

    card.appendChild(el("span", "show-card-cta", "Replay this show \u2192"));
    list.appendChild(card);
  });
}

function loadGallery() {
  hide(byId("back-to-gallery"));
  show(byId("loading-state"));
  hide(byId("gallery-view"));
  hide(byId("show-view"));

  fetch("../shows/index.json", { cache: "no-store" })
    .then(function (res) {
      if (!res.ok) throw new Error("HTTP " + res.status);
      return res.json();
    })
    .then(function (index) {
      var shows = index && Array.isArray(index.shows) ? index.shows : [];
      hide(byId("loading-state"));
      show(byId("gallery-view"));
      renderGallery(shows);
    })
    .catch(function (err) {
      hide(byId("loading-state"));
      show(byId("gallery-view"));
      byId("gallery-list").textContent = "";
      hide(byId("gallery-empty"));
      byId("gallery-error-text").textContent =
        "The gallery index (shows/index.json) could not be read (" + err.message + "). " +
        "If no show has been recorded yet, record one with the theatre CLI and try again.";
      show(byId("gallery-error"));
    });
}

/* ------------------------------------------------------------------ */
/* Show view (replay + live share the same stage)                      */
/* ------------------------------------------------------------------ */

var player = {
  mode: "replay",          // "replay" | "live"
  events: [],
  seenSeq: {},             // seq -> true, for live dedupe
  meta: null,
  seedAgents: [],
  knownTotals: { tasksTotal: 0, incidentsTotal: 0 },
  timeMs: 0,
  durationMs: 0,
  playing: false,
  speed: 1,
  following: false,        // live tail following
  rafId: null,
  lastFrameAt: null,
  pollTimer: null,
  livePath: null,
  timelineBuiltFor: -1
};

function cursorForTime(timeMs) {
  var lo = -1;
  for (var i = 0; i < player.events.length; i++) {
    if (player.events[i].elapsed_ms <= timeMs) lo = i;
    else break;
  }
  return lo;
}

function recomputeDuration() {
  var max = 0;
  player.events.forEach(function (ev) {
    if (ev.elapsed_ms > max) max = ev.elapsed_ms;
  });
  if (player.meta && typeof player.meta.duration_ms === "number") {
    max = Math.max(max, player.meta.duration_ms);
  }
  player.durationMs = max;
  var scrub = byId("scrub");
  scrub.max = String(Math.max(max, 0));
}

function setTime(timeMs, opts) {
  opts = opts || {};
  player.timeMs = Math.max(0, Math.min(timeMs, Math.max(player.durationMs, timeMs)));
  if (!opts.keepFollowing && player.mode === "live") {
    player.following = player.timeMs >= player.durationMs && player.events.length > 0;
  }
  renderShow(opts);
}

function renderShow(opts) {
  opts = opts || {};
  var hasEvents = player.events.length > 0;
  hide(byId("loading-state"));
  show(byId("show-view"));
  show(byId("back-to-gallery"));

  if (!hasEvents) {
    hide(byId("show-body"));
    if (player.mode === "live") {
      byId("show-empty-text").textContent =
        "Waiting for the first event from the live log. As soon as an agent acts, it will appear on stage here.";
    }
    show(byId("show-empty"));
    return;
  }
  hide(byId("show-empty"));
  hide(byId("show-error"));
  show(byId("show-body"));

  var cursor = cursorForTime(player.timeMs);
  var state = deriveState(player.events, cursor, player.seedAgents, player.knownTotals);

  renderControls(cursor);
  renderProgress(state, cursor);
  renderLanes(state);
  renderStage(state);
  renderArcs(state);
  renderTimeline(cursor, opts.scrollTimeline);
}

function renderControls(cursor) {
  var atEnd = cursor >= player.events.length - 1 && player.timeMs >= player.durationMs;
  var playBtn = byId("play-pause");
  if (player.playing) {
    byId("play-pause-icon").textContent = "\u275A\u275A";
    byId("play-pause-text").textContent = "Pause";
    playBtn.setAttribute("aria-label", "Pause");
  } else if (atEnd && player.mode === "replay") {
    byId("play-pause-icon").textContent = "\u21BA";
    byId("play-pause-text").textContent = "Replay";
    playBtn.setAttribute("aria-label", "Replay from the beginning");
  } else {
    byId("play-pause-icon").textContent = "\u25B6";
    byId("play-pause-text").textContent = "Play";
    playBtn.setAttribute("aria-label", "Play");
  }

  var scrub = byId("scrub");
  if (document.activeElement !== scrub) scrub.value = String(Math.round(player.timeMs));
  byId("time-readout").textContent =
    formatClock(player.timeMs) + " / " + formatClock(player.durationMs);

  var speedBtns = document.querySelectorAll(".speed-btn");
  speedBtns.forEach(function (btn) {
    var isCurrent = parseFloat(btn.getAttribute("data-speed")) === player.speed;
    btn.setAttribute("aria-pressed", isCurrent ? "true" : "false");
  });

  var followBtn = byId("follow-tail");
  if (player.mode === "live" && !player.following) show(followBtn);
  else hide(followBtn);
}

function renderProgress(state, cursor) {
  byId("progress-tasks").textContent = state.tasksCompleted + " / " + state.tasksTotal;
  byId("progress-incidents").textContent = state.incidentsFixed + " / " + state.incidentsTotal;

  var tasksBar = byId("progress-tasks-bar");
  tasksBar.setAttribute("aria-valuemax", String(state.tasksTotal));
  tasksBar.setAttribute("aria-valuenow", String(state.tasksCompleted));
  byId("progress-tasks-fill").style.width =
    (state.tasksTotal ? (100 * state.tasksCompleted / state.tasksTotal) : 0) + "%";

  var incBar = byId("progress-incidents-bar");
  incBar.setAttribute("aria-valuemax", String(state.incidentsTotal));
  incBar.setAttribute("aria-valuenow", String(state.incidentsFixed));
  byId("progress-incidents-fill").style.width =
    (state.incidentsTotal ? (100 * state.incidentsFixed / state.incidentsTotal) : 0) + "%";

  byId("event-count").textContent =
    "Event " + (cursor + 1) + " of " + player.events.length +
    (player.mode === "live" ? (player.following ? " \u00B7 following live tail" : " \u00B7 live, paused at your position") : "");
}

function renderLanes(state) {
  var list = byId("agent-lanes");
  list.textContent = "";
  var currentAgentId = state.current ? state.current.agent_id : null;

  if (!state.agents.length) {
    list.appendChild(el("li", "lane-task", "No agents have appeared in the log yet."));
    return;
  }

  state.agents.forEach(function (agent) {
    var lane = el("li", "lane");
    lane.setAttribute("data-role", agent.role || "");
    if (agent.id === currentAgentId) lane.classList.add("lane-active");
    if (agent.status === "failed") lane.classList.add("lane-failed");

    var avatar = el("span", "avatar", initialsFor(agent.id, agent.role));
    avatar.setAttribute("aria-hidden", "true");
    lane.appendChild(avatar);

    var body = el("div");
    body.appendChild(el("p", "lane-name", agent.id));
    body.appendChild(el("p", "lane-role", agent.role || "agent"));

    var statusLine = el("p", "lane-status");
    statusLine.appendChild(statusBadge(agent.status));
    body.appendChild(statusLine);

    var taskLine = el("p", "lane-task");
    taskLine.appendChild(el("span", "lane-task-label", "Task "));
    taskLine.appendChild(document.createTextNode(agent.currentTask || "—"));
    body.appendChild(taskLine);

    lane.appendChild(body);
    list.appendChild(lane);
  });
}

function detailBlock(label, text, isExcerpt, excerptClass) {
  var block = el("div", "detail-block");
  block.appendChild(el("p", "detail-label", label));
  if (isExcerpt) {
    block.appendChild(el("pre", "excerpt" + (excerptClass ? " " + excerptClass : ""), text));
  } else {
    block.appendChild(el("p", "detail-text", text));
  }
  return block;
}

function renderStage(state) {
  var stage = byId("stage");
  stage.textContent = "";
  var ev = state.current;

  if (!ev) {
    stage.appendChild(el("p", "stage-waiting",
      "The curtain is up. Press play — the first event is about to happen."));
    return;
  }

  var isMistake = !!MISTAKE_TYPES[ev.type];
  var isFixed = ev.type === "fix_verified";
  var card = el("div", isMistake ? "stage-mistake" : null);

  if (isMistake) {
    card.appendChild(el("p", "mistake-banner", "\u26A0 Mistake moment"));
  } else if (isFixed) {
    card.appendChild(el("p", "mistake-banner stage-fixed-banner", "\u2713 Fixed — back to green"));
  }

  var kicker = el("p", "stage-kicker");
  kicker.appendChild(el("span", "stage-type", humanizeType(ev.type)));
  kicker.appendChild(statusBadge(ev.status));
  kicker.appendChild(el("span", null, "at " + formatClock(ev.elapsed_ms) + " \u00B7 event #" + ev.seq));
  if (ev.data && ev.data.incident_id) {
    kicker.appendChild(el("span", null, String(ev.data.incident_id)));
  }
  card.appendChild(kicker);

  card.appendChild(el("p", "stage-message", ev.message || humanizeType(ev.type)));

  var actor = el("p", "stage-actor");
  actor.appendChild(el("strong", null, ev.agent_id || "unknown agent"));
  actor.appendChild(document.createTextNode(
    " (" + (ev.role || "agent") + ")" + (ev.task_id ? " \u00B7 task: " + ev.task_id : "")));
  card.appendChild(actor);

  var data = ev.data || {};
  if (data.test_name) card.appendChild(detailBlock("Failing test", data.test_name));
  if (data.diagnosis) card.appendChild(detailBlock("Diagnosis", data.diagnosis));
  if (data.evidence) card.appendChild(detailBlock("Evidence", data.evidence, true, "excerpt-neutral"));
  if (data.excerpt) card.appendChild(detailBlock("Real test output (excerpt)", data.excerpt, true));
  if (data.path) {
    var fileBits = [String(data.path)];
    if (typeof data.lines === "number") fileBits.push(data.lines + " lines");
    card.appendChild(detailBlock("File", fileBits.join(" \u00B7 ")));
  }
  if (ev.type === "run_finished" || ev.type === "run_gave_up" || ev.type === "run_failed") {
    var bits = [];
    if (data.outcome) bits.push("Outcome: " + data.outcome);
    if (typeof data.tasks_completed === "number" && typeof data.tasks_total === "number") {
      bits.push("Tasks " + data.tasks_completed + " / " + data.tasks_total);
    }
    if (typeof data.incidents === "number") {
      bits.push("Incidents fixed " + (data.incidents_fixed || 0) + " / " + data.incidents);
    }
    if (bits.length) card.appendChild(detailBlock("Run summary", bits.join("  \u00B7  ")));
  }

  stage.appendChild(card);
}

function arcStep(label, event, stateClass, fallbackText) {
  var step = el("li", "arc-step " + stateClass);
  var heading = el("span", "arc-step-label");
  var icon = event ? (STATUS_META[event.status] || STATUS_META.info).icon : "\u2026";
  heading.appendChild(el("span", null, icon));
  heading.appendChild(el("span", null, label));
  step.appendChild(heading);
  var text = event ? (event.message || humanizeType(event.type)) : fallbackText;
  if (event && event.data && event.data.diagnosis && label === "Diagnosis") {
    text = event.data.diagnosis;
  }
  step.appendChild(el("p", "arc-step-text", text));
  return step;
}

function renderArcs(state) {
  var wrap = byId("fix-arcs");
  wrap.textContent = "";
  var empty = byId("fix-arcs-empty");
  if (!state.arcs.length) {
    show(empty);
    return;
  }
  hide(empty);

  state.arcs.forEach(function (arc) {
    var box = el("article", "arc");
    var title = el("h4", "arc-title");
    title.appendChild(el("span", null, arc.id));
    if (arc.verified) title.appendChild(statusBadge("fixed"));
    else if (arc.fixFailed) title.appendChild(statusBadge("failed"));
    else title.appendChild(statusBadge("working"));
    box.appendChild(title);

    var steps = el("ol", "arc-steps");
    steps.appendChild(arcStep("Failure", arc.failure,
      arc.failure ? "arc-step-failed" : "", "Not recorded yet"));

    steps.appendChild(arcStep("Diagnosis", arc.diagnosis,
      arc.diagnosis ? "arc-step-done" : (arc.failure ? "arc-step-current" : ""),
      arc.failure ? "Waiting for diagnosis\u2026" : "—"));

    var fixEvent = arc.fixApplied || arc.fixStarted;
    steps.appendChild(arcStep("Fix", fixEvent,
      arc.fixApplied ? "arc-step-done" : (arc.fixStarted ? "arc-step-current" : ""),
      arc.diagnosis ? "Waiting for the fix\u2026" : "—"));

    if (arc.verified) {
      steps.appendChild(arcStep("Green", arc.verified, "arc-step-green", ""));
    } else if (arc.fixFailed) {
      steps.appendChild(arcStep("Fix failed", arc.fixFailed, "arc-step-failed", ""));
    } else {
      steps.appendChild(arcStep("Green", null,
        arc.fixApplied ? "arc-step-current" : "",
        arc.fixApplied ? "Retesting\u2026" : "—"));
    }
    box.appendChild(steps);
    wrap.appendChild(box);
  });
}

function buildTimeline() {
  var list = byId("timeline");
  list.textContent = "";
  player.events.forEach(function (ev, index) {
    var item = el("li", "timeline-item");
    if (MISTAKE_TYPES[ev.type]) item.classList.add("timeline-mistake");
    if (ev.type === "fix_verified") item.classList.add("timeline-fixed");
    item.setAttribute("data-index", String(index));

    var btn = el("button", "timeline-btn");
    btn.type = "button";
    btn.setAttribute("aria-label",
      "Jump to event " + ev.seq + " at " + formatClock(ev.elapsed_ms) + ": " + (ev.message || humanizeType(ev.type)));

    btn.appendChild(el("span", "timeline-time", formatClock(ev.elapsed_ms)));
    var icon = el("span", "timeline-icon status-" + (STATUS_META[ev.status] ? ev.status : "info"),
      (STATUS_META[ev.status] || STATUS_META.info).icon);
    icon.setAttribute("aria-hidden", "true");
    btn.appendChild(icon);

    var main = el("span", "timeline-main");
    var message = el("span", "timeline-message", ev.message || humanizeType(ev.type));
    if (MISTAKE_TYPES[ev.type]) message.appendChild(el("span", "event-tag event-tag-mistake", "Mistake"));
    if (ev.type === "fix_verified") message.appendChild(el("span", "event-tag event-tag-fixed", "Fixed"));
    main.appendChild(message);
    main.appendChild(el("span", "timeline-meta",
      (ev.agent_id || "") + " \u00B7 " + humanizeType(ev.type) +
      (ev.data && ev.data.incident_id ? " \u00B7 " + ev.data.incident_id : "")));
    btn.appendChild(main);

    btn.addEventListener("click", function () {
      pausePlayback();
      player.following = false;
      setTime(ev.elapsed_ms);
    });

    item.appendChild(btn);
    list.appendChild(item);
  });
  player.timelineBuiltFor = player.events.length;
}

function renderTimeline(cursor, scrollIntoView) {
  if (player.timelineBuiltFor !== player.events.length) buildTimeline();
  var items = byId("timeline").children;
  for (var i = 0; i < items.length; i++) {
    items[i].classList.toggle("timeline-current", i === cursor);
    items[i].classList.toggle("timeline-future", i > cursor);
    var btn = items[i].firstChild;
    if (btn) {
      if (i === cursor) btn.setAttribute("aria-current", "true");
      else btn.removeAttribute("aria-current");
    }
  }
  if (scrollIntoView && cursor >= 0 && items[cursor]) {
    items[cursor].scrollIntoView({
      block: "nearest",
      behavior: reducedMotion.matches ? "auto" : "smooth"
    });
  }
}

/* ------------------------------------------------------------------ */
/* Playback                                                            */
/* ------------------------------------------------------------------ */

function stopRaf() {
  if (player.rafId !== null) cancelAnimationFrame(player.rafId);
  player.rafId = null;
  player.lastFrameAt = null;
}

function pausePlayback() {
  player.playing = false;
  stopRaf();
}

function playPlayback() {
  if (player.mode === "replay" && player.timeMs >= player.durationMs) {
    player.timeMs = 0; // replay from the top
  }
  player.playing = true;
  player.lastFrameAt = null;
  stopRaf();
  player.rafId = requestAnimationFrame(frame);
  renderShow();
}

function frame(now) {
  if (!player.playing) return;
  if (player.lastFrameAt === null) player.lastFrameAt = now;
  var delta = now - player.lastFrameAt;
  player.lastFrameAt = now;

  var next = player.timeMs + delta * player.speed;
  if (next >= player.durationMs) {
    next = player.durationMs;
    if (player.mode === "live") {
      player.following = true; // caught up: ride the tail
    } else {
      player.playing = false;
    }
  }
  var before = cursorForTime(player.timeMs);
  player.timeMs = next;
  var after = cursorForTime(player.timeMs);
  renderShow({ scrollTimeline: after !== before });
  if (player.playing) player.rafId = requestAnimationFrame(frame);
}

function stepEvent(direction) {
  pausePlayback();
  player.following = false;
  var cursor = cursorForTime(player.timeMs);
  var target = cursor + direction;
  if (direction > 0 && player.timeMs < (player.events[cursor] ? player.events[cursor].elapsed_ms : 0)) {
    target = cursor;
  }
  target = Math.max(0, Math.min(target, player.events.length - 1));
  if (player.events[target]) setTime(player.events[target].elapsed_ms);
}

function wireControls() {
  byId("play-pause").addEventListener("click", function () {
    if (player.playing) {
      pausePlayback();
      if (player.mode === "live") player.following = false;
      renderShow();
    } else {
      playPlayback();
    }
  });
  byId("step-back").addEventListener("click", function () { stepEvent(-1); });
  byId("step-forward").addEventListener("click", function () { stepEvent(1); });

  byId("scrub").addEventListener("input", function (event) {
    pausePlayback();
    player.following = false;
    setTime(parseFloat(event.target.value) || 0);
  });

  document.querySelectorAll(".speed-btn").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var speed = parseFloat(btn.getAttribute("data-speed"));
      if (SPEEDS.indexOf(speed) !== -1) player.speed = speed;
      renderShow();
    });
  });

  byId("follow-tail").addEventListener("click", function () {
    player.following = true;
    pausePlayback();
    setTime(player.durationMs, { keepFollowing: true });
  });
}

/* ------------------------------------------------------------------ */
/* Replay loading                                                      */
/* ------------------------------------------------------------------ */

function applyShowMeta(meta, fallbackTitle) {
  player.meta = meta || null;
  player.seedAgents = meta && Array.isArray(meta.agents) ? meta.agents : [];
  player.knownTotals = {
    tasksTotal: summaryNumber(meta || {}, ["tasks", "tasks_total"]) || 0,
    incidentsTotal: summaryNumber(meta || {}, ["incidents", "incidents_total"]) || 0
  };

  byId("show-title").textContent = (meta && meta.title) || fallbackTitle;
  var bits = [];
  if (meta && meta.outcome) {
    var outcomeMeta = OUTCOME_META[meta.outcome];
    bits.push(outcomeMeta ? outcomeMeta.label : "Outcome: " + meta.outcome);
  }
  if (meta && typeof meta.duration_ms === "number") {
    bits.push(formatDuration(meta.duration_ms) + " run");
  }
  if (meta && meta.spec_id) bits.push("Spec: " + meta.spec_id);
  if (meta && meta.recorded_at) {
    var when = new Date(meta.recorded_at);
    if (!isNaN(when.getTime())) bits.push("Recorded " + when.toLocaleString());
  }
  byId("show-meta").textContent = bits.join("  \u00B7  ");
}

function loadReplay(showId) {
  player.mode = "replay";
  byId("show-mode-label").textContent = "Replay \u00B7 recorded show";
  byId("show-title").textContent = "Loading show\u2026";
  byId("show-meta").textContent = "";
  show(byId("back-to-gallery"));
  show(byId("loading-state"));
  hide(byId("gallery-view"));
  hide(byId("show-view"));
  hide(byId("reconnecting"));

  var base = "../shows/" + encodeURIComponent(showId) + "/";
  var metaPromise = fetch(base + "show.json", { cache: "no-store" })
    .then(function (res) { return res.ok ? res.json() : null; })
    .catch(function () { return null; });

  metaPromise.then(function (meta) {
    var eventsPath = meta && typeof meta.events === "string" && meta.events
      ? meta.events : "events.jsonl";
    return fetch(base + eventsPath, { cache: "no-store" })
      .then(function (res) {
        if (!res.ok) throw new Error("HTTP " + res.status + " reading " + eventsPath);
        return res.text();
      })
      .then(function (text) {
        applyShowMeta(meta, showId);
        player.events = sortEvents(parseEventsJsonl(text));
        player.timelineBuiltFor = -1;
        recomputeDuration();
        player.timeMs = 0;
        renderShow();
        if (player.events.length && !reducedMotion.matches) playPlayback();
      });
  }).catch(function (err) {
    hide(byId("loading-state"));
    show(byId("show-view"));
    hide(byId("show-body"));
    hide(byId("show-empty"));
    byId("show-title").textContent = showId;
    byId("show-error-text").textContent =
      "The event log for \u201C" + showId + "\u201D could not be read (" + err.message + "). " +
      "The show may not have been recorded yet, or the link may be wrong.";
    show(byId("show-error"));
    byId("show-retry").onclick = function () { loadReplay(showId); };
  });
}

/* ------------------------------------------------------------------ */
/* Live loading: poll, dedupe by seq, follow tail                      */
/* ------------------------------------------------------------------ */

function isSafeRelativePath(path) {
  return typeof path === "string" && path.length > 0 &&
    path.indexOf("://") === -1 && path.indexOf("//") !== 0 &&
    path.charAt(0) !== "/" && path.indexOf("\\") === -1;
}

function loadLive(path) {
  player.mode = "live";
  player.livePath = path;
  player.following = true;
  byId("show-mode-label").textContent = "Live \u00B7 following the event log";
  byId("show-title").textContent = "Live run";
  byId("show-meta").textContent = "Polling " + path + " every " + POLL_MS + " ms. New events appear as agents act.";
  show(byId("back-to-gallery"));
  hide(byId("gallery-view"));
  hide(byId("loading-state"));
  show(byId("show-view"));
  hide(byId("show-error"));
  renderShow(); // designed waiting state until the first event lands

  function poll() {
    fetch(path, { cache: "no-store" })
      .then(function (res) {
        if (!res.ok) throw new Error("HTTP " + res.status);
        return res.text();
      })
      .then(function (text) {
        hide(byId("reconnecting"));
        var incoming = parseEventsJsonl(text);
        var added = 0;
        incoming.forEach(function (ev) {
          if (!player.seenSeq[ev.seq]) {   // dedupe by seq
            player.seenSeq[ev.seq] = true;
            player.events.push(ev);
            added++;
          }
        });
        if (added) {
          player.events = sortEvents(player.events);
          player.timelineBuiltFor = -1;
          recomputeDuration();
          if (player.following && !player.playing) {
            player.timeMs = player.durationMs;
          }
          renderShow({ scrollTimeline: player.following });
        }
      })
      .catch(function () {
        /* Never blank: keep the last known state, say we're reconnecting. */
        byId("reconnecting-text").textContent = player.events.length
          ? "Connection to the live event log was lost \u2014 reconnecting\u2026 Showing the last events received."
          : "Can't reach the live event log yet \u2014 reconnecting\u2026 The stage will fill in as soon as events arrive.";
        show(byId("reconnecting"));
        if (!player.events.length) renderShow();
      })
      .then(function () {
        player.pollTimer = setTimeout(poll, POLL_MS);
      });
  }
  poll();
}

/* ------------------------------------------------------------------ */
/* Boot                                                                */
/* ------------------------------------------------------------------ */

function boot() {
  wireControls();
  byId("gallery-retry").addEventListener("click", loadGallery);

  var params = new URLSearchParams(window.location.search);
  var showId = params.get("show");
  var livePath = params.get("live");

  if (livePath !== null) {
    if (isSafeRelativePath(livePath)) {
      loadLive(livePath);
    } else {
      hide(byId("loading-state"));
      show(byId("show-view"));
      show(byId("back-to-gallery"));
      byId("show-mode-label").textContent = "Live";
      byId("show-title").textContent = "Live run";
      hide(byId("show-body"));
      hide(byId("show-empty"));
      byId("show-error-text").textContent =
        "The live path must be a relative path to an events.jsonl file, " +
        "for example ?live=../runs/my-run/events.jsonl";
      show(byId("show-error"));
      byId("show-retry").onclick = function () { window.location.href = "./"; };
    }
  } else if (showId) {
    loadReplay(showId);
  } else {
    loadGallery();
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", boot);
} else {
  boot();
}
