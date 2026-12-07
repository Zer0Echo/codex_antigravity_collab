import {
  App,
  McpUiOpenLinkResultSchema,
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";
import { Marked } from "marked";

const APP_VERSION = "1.9.0";
const EFFORT_CHOICES = ["max", "ultra", "xhigh", "high", "medium", "low"];

function formatSpeedLabel(sp) {
  if (sp === "ultrafast") return "Ultrafast";
  if (sp === "fast") return "Fast";
  if (sp === "standard") return "Standard";
  return "";
}

const state = {
  connected: false,
  hostCaps: {},
  engine: {
    codex_version: "",
    default_model: "gpt-6.2-astra",
    default_effort: "max",
    default_speed: "inherit",
    codex_config_speed: "standard",
    effective_speed: "standard",
  },
  inventory: {
    total_sessions: 0,
    total_retained_jobs: 0,
    active_count: 0,
  },
  knownProjects: [],
  sessions: [],
  selectedSessionId: null,
  selectionEpoch: 0,
  sessionCache: {}, // session_id -> { turns: [...], is_preview, ... }
  loadingSessionId: null,
  filterMode: "all", // "all" | "active" | "threads" | "reviews"
  searchQuery: "",
  collapsedGroups: {}, // group_key -> boolean (user-controlled collapse map)
  groupsInitialized: false,
  expandedPrompts: {}, // job_id -> true
  expandedSteps: {}, // job_id -> true
  showTechInfo: false,
  refreshInFlight: false,
  mobileDetailOpen: false,
  launchModalOpen: false,
  modelModalOpen: false,
};

const app = new App({ name: "Co", version: APP_VERSION }, {});

function escapeHtml(raw) {
  if (raw === null || raw === undefined) return "";
  return String(raw)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function isActiveStatus(st) {
  return st === "starting" || st === "running";
}

function formatDuration(sec) {
  const n = Number(sec || 0);
  if (!Number.isFinite(n) || n <= 0) return "0s";
  if (n < 60) return `${Math.round(n)}s`;
  const mins = Math.floor(n / 60);
  const rem = Math.round(n % 60);
  if (mins < 60) return rem > 0 ? `${mins}m ${rem}s` : `${mins}m`;
  const hrs = Math.floor(mins / 60);
  return `${hrs}h ${mins % 60}m`;
}

function formatRelativeShort(epochSec) {
  if (!epochSec) return "";
  const diff = Math.max(0, Date.now() / 1000 - Number(epochSec));
  if (diff < 45) return "now";
  if (diff < 3600) return `${Math.floor(diff / 60)}m`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h`;
  const d = new Date(Number(epochSec) * 1000);
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function formatTimestamp(epochSec) {
  if (!epochSec) return "";
  const d = new Date(Number(epochSec) * 1000);
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatTokens(n) {
  const v = Number(n || 0);
  if (!Number.isFinite(v) || v <= 0) return "0";
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`;
  if (v >= 1_000) return `${(v / 1_000).toFixed(1)}k`;
  return String(v);
}

function summarizeUsage(usage) {
  if (!usage || typeof usage !== "object") return "";
  const out = Number(usage.output_tokens || 0);
  const reason = Number(usage.reasoning_output_tokens || 0);
  const inp = Number(usage.input_tokens || 0);
  const parts = [];
  if (reason > 0) parts.push(`${formatTokens(reason)} reasoning`);
  if (out > 0) parts.push(`${formatTokens(out)} output`);
  if (inp > 0 && parts.length === 0) parts.push(`${formatTokens(inp)} input`);
  return parts.join(" · ");
}

function shortenFileLabel(label, hrefPath) {
  const cleanLabel = String(label || "").trim();
  // If label is already short and doesn't start with /Users/ or file://, use its basename+line
  if (cleanLabel && !cleanLabel.startsWith("/") && !cleanLabel.startsWith("file://")) {
    const parts = cleanLabel.split("/");
    return parts.length > 2 ? parts.slice(-2).join("/") : cleanLabel;
  }
  const target = String(hrefPath || cleanLabel).replace(/^file:\/\//, "");
  const segs = target.split("/").filter(Boolean);
  return segs.slice(-2).join("/") || target;
}

function splitFileAndLine(rawHref) {
  const withoutScheme = String(rawHref || "").replace(/^file:\/\//, "");
  // Handle /abs/path.py:123 or /abs/path.py#L123
  const hashIdx = withoutScheme.indexOf("#");
  const preHash = hashIdx >= 0 ? withoutScheme.slice(0, hashIdx) : withoutScheme;
  const lineMatch = preHash.match(/^(.*\.[A-Za-z0-9_-]+):(\d+(?:-\d+)?)$/);
  if (lineMatch) {
    return { cleanPath: lineMatch[1], lineSuffix: `:${lineMatch[2]}` };
  }
  const hashLine = hashIdx >= 0 ? withoutScheme.slice(hashIdx + 1) : "";
  return {
    cleanPath: preHash,
    lineSuffix: hashLine ? `#${hashLine}` : "",
  };
}

// Configure XSS-safe GFM Markdown parser
const mdParser = new Marked({
  gfm: true,
  breaks: false,
});

mdParser.use({
  renderer: {
    // Escape raw HTML blocks & inline HTML so untrusted tags never create DOM elements
    html(token) {
      return escapeHtml(typeof token === "string" ? token : token.text || "");
    },
    text(token) {
      if (token.tokens) {
        return this.parser.parseInline(token.tokens);
      }
      const base = token.escaped
        ? String(token.text || "")
        : escapeHtml(token.text || "");
      return base
        .replace(/\[PROVEN\]/g, '<span class="pill-proven">PROVEN</span>')
        .replace(/\[STATIC\]/g, '<span class="pill-static">STATIC</span>');
    },
    code(token) {
      const lang = escapeHtml((token.lang || "").trim() || "code");
      const escaped = escapeHtml(token.text || "");
      return `<div class="code-card"><div class="code-head"><span>${lang}</span><button type="button" class="link-btn js-copy-code">Copy</button></div><pre><code>${escaped}</code></pre></div>`;
    },
    codespan(token) {
      return `<code class="inline-code">${escapeHtml(token.text || "")}</code>`;
    },
    link(token) {
      const href = String(token.href || "").trim();
      const rawText = this.parser.parseInline(token.tokens || []);

      // Local filesystem link -> render sleek clickable File Chip
      if (href.startsWith("/") || href.startsWith("file://")) {
        const { cleanPath, lineSuffix } = splitFileAndLine(href);
        const shortLabel = shortenFileLabel(token.text || "", cleanPath + lineSuffix);
        return `<button type="button" class="file-chip" data-open-file="${escapeHtml(
          cleanPath
        )}" title="${escapeHtml(cleanPath + lineSuffix)}">${escapeHtml(shortLabel)}</button>`;
      }

      // Safe external HTTP(S) link
      if (/^https?:\/\//i.test(href)) {
        return `<a href="${escapeHtml(
          href
        )}" class="ext-link" data-ext-url="${escapeHtml(
          href
        )}" rel="noopener noreferrer">${rawText || escapeHtml(href)}</a>`;
      }

      // Any other scheme (javascript:, data:, etc.) -> render inert text
      return `<span>${rawText || escapeHtml(token.text || "")}</span>`;
    },
    image(token) {
      return `<span class="inline-code">[Image: ${escapeHtml(token.text || "attachment")}]</span>`;
    },
  },
});

function renderMarkdown(mdText) {
  if (!mdText || !String(mdText).trim()) {
    return '<p class="muted-italic">No content recorded.</p>';
  }
  return mdParser.parse(String(mdText));
}

function showToast(msg, kind = "info") {
  const box = document.getElementById("toast-layer");
  if (!box) return;
  const el = document.createElement("div");
  el.className = `toast toast-${kind}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => {
    el.classList.add("toast-hide");
    setTimeout(() => el.remove(), 200);
  }, 2400);
}

async function copyText(text, label = "Copied") {
  try {
    await navigator.clipboard.writeText(text || "");
    showToast(label, "ok");
  } catch (_) {
    const ta = document.createElement("textarea");
    ta.value = text || "";
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
    showToast(label, "ok");
  }
}

function parseToolPayload(result) {
  if (!result) return null;
  if (result.structuredContent && typeof result.structuredContent === "object") {
    return result.structuredContent;
  }
  const blocks = Array.isArray(result.content) ? result.content : [];
  for (const b of blocks) {
    if (b && b.type === "text" && typeof b.text === "string") {
      try {
        return JSON.parse(b.text);
      } catch (_) {
        return null;
      }
    }
  }
  return null;
}

function ingestDashboardPayload(payload, opts = {}) {
  if (!payload || typeof payload !== "object") return;
  const fromToolResult = Boolean(opts.fromToolResult);
  const epochAtReq =
    typeof opts.epochAtReq === "number" ? opts.epochAtReq : state.selectionEpoch;
  const userSwitchedMidFlight = epochAtReq !== state.selectionEpoch;

  if (payload.engine) state.engine = { ...state.engine, ...payload.engine };
  if (payload.inventory) state.inventory = { ...state.inventory, ...payload.inventory };
  if (Array.isArray(payload.known_projects)) {
    state.knownProjects = payload.known_projects;
  }
  if (Array.isArray(payload.sessions)) {
    state.sessions = payload.sessions;
    // Propagate fresh ownership/title metadata into already-cached session details
    for (const s of state.sessions) {
      const cachedDet = state.sessionCache[s.session_id];
      if (cachedDet) {
        for (const field of [
          "scope_kind",
          "group_key",
          "group_label",
          "group_subpath",
          "conversation_id",
          "conversation_title",
          "title",
          "project",
          "pretty_cwd",
          "cwd",
          "speed",
        ]) {
          if (s[field] !== undefined) cachedDet[field] = s[field];
        }
      }
    }
  }

  if (!userSwitchedMidFlight) {
    if (fromToolResult && payload.selected_session_id) {
      state.selectedSessionId = payload.selected_session_id;
    } else if (!state.selectedSessionId) {
      state.selectedSessionId =
        payload.selected_session_id ||
        (state.sessions.length > 0 ? state.sessions[0].session_id : null);
    }
  }

  // Initialize sensible collapse defaults once if there are many groups
  if (!state.groupsInitialized && state.sessions.length > 0) {
    state.groupsInitialized = true;
    const seenOrder = [];
    for (const s of state.sessions) {
      const gk = s.group_key || `conv:${s.project || "direct"}`;
      if (!seenOrder.includes(gk)) seenOrder.push(gk);
    }
    if (seenOrder.length > 7) {
      seenOrder.slice(4).forEach((gk) => {
        state.collapsedGroups[gk] = true;
      });
    }
  }
  if (fromToolResult && state.selectedSessionId) {
    const sel = state.sessions.find((s) => s.session_id === state.selectedSessionId);
    if (sel?.group_key) delete state.collapsedGroups[sel.group_key];
  }

  if (payload.selected_session && payload.selected_session.session_id) {
    const sid = payload.selected_session.session_id;
    const existing = state.sessionCache[sid];
    const incomingActive = (payload.selected_session.turns || []).some((t) =>
      isActiveStatus(t.status)
    );
    const turnCountChanged =
      existing &&
      (existing.turns || []).length !== (payload.selected_session.turns || []).length;
    const statusChanged =
      existing &&
      (existing.turns || []).some(
        (t, idx) => t.status !== payload.selected_session.turns?.[idx]?.status
      );

    if (!existing || existing.is_preview || incomingActive || turnCountChanged || statusChanged) {
      state.sessionCache[sid] = payload.selected_session;
    }
  }

  renderApp();

  if (state.selectedSessionId) {
    const summary = state.sessions.find((s) => s.session_id === state.selectedSessionId);
    const cached = state.sessionCache[state.selectedSessionId];
    const hasTruncatedPreview =
      cached &&
      cached.is_preview &&
      (cached.turns || []).some((t) => t.output_truncated);
    const needsFetch =
      !cached ||
      hasTruncatedPreview ||
      (summary &&
        (isActiveStatus(summary.status) ||
          (cached.turns || []).length !== summary.turn_count));
    if (needsFetch) {
      fetchSessionDetail(state.selectedSessionId, false);
    }
  }
}

async function refreshDashboard(silent = true) {
  if (!state.connected || state.refreshInFlight) return;
  state.refreshInFlight = true;
  const epochAtReq = state.selectionEpoch;
  if (!silent) renderTopbar();
  try {
    const args = { limit: 80 };
    if (
      state.selectedSessionId &&
      state.sessions.some((s) => s.session_id === state.selectedSessionId)
    ) {
      args.session_id = state.selectedSessionId;
    }
    const res = await app.callServerTool({
      name: "codex_console",
      arguments: args,
    });
    const data = parseToolPayload(res);
    if (res?.isError) {
      if (!silent) showToast(data?.error || "Refresh failed", "err");
    } else if (data) {
      ingestDashboardPayload(data, { fromToolResult: false, epochAtReq });
    }
  } catch (err) {
    if (!silent) showToast(`Refresh failed: ${err.message || err}`, "err");
  } finally {
    state.refreshInFlight = false;
    if (!silent) renderTopbar();
  }
}

async function fetchSessionDetail(sessionId, showErr = false) {
  if (!state.connected || !sessionId || state.loadingSessionId === sessionId) return;
  state.loadingSessionId = sessionId;
  renderReader();
  try {
    const res = await app.callServerTool({
      name: "codex_session_detail",
      arguments: { session_id: sessionId, tail_lines: 80 },
    });
    const data = parseToolPayload(res);
    if (res?.isError) {
      if (showErr) showToast(data?.error || "Failed to load session", "err");
    } else if (data && data.session_id) {
      state.sessionCache[data.session_id] = data;
    }
  } catch (err) {
    if (showErr) showToast(`Load error: ${err.message || err}`, "err");
  } finally {
    if (state.loadingSessionId === sessionId) state.loadingSessionId = null;
    renderReader();
  }
}

async function handleCancelJob(jobId) {
  if (!state.connected || !jobId) return;
  try {
    showToast("Stopping task...", "info");
    const res = await app.callServerTool({
      name: "codex_cancel",
      arguments: { job_id: jobId },
    });
    if (res?.isError) {
      const d = parseToolPayload(res);
      showToast(d?.error || "Could not stop task", "err");
    } else {
      showToast("Task stopped", "ok");
      if (state.selectedSessionId) delete state.sessionCache[state.selectedSessionId];
      await refreshDashboard(true);
    }
  } catch (err) {
    showToast(`Stop error: ${err.message || err}`, "err");
  }
}

async function handleSetDefaults(updates) {
  if (!state.connected) return;
  try {
    const res = await app.callServerTool({
      name: "codex_set_defaults",
      arguments: updates,
    });
    const data = parseToolPayload(res);
    if (res?.isError) {
      showToast(data?.error || "Could not save setting", "err");
    } else {
      if (data?.engine) state.engine = { ...state.engine, ...data.engine };
      const speedNote = formatSpeedLabel(state.engine.effective_speed) || "Standard";
      showToast(
        `Defaults: ${state.engine.default_model} · ${state.engine.default_effort} · ${speedNote}`,
        "ok"
      );
      renderTopbar();
    }
  } catch (err) {
    showToast(`Save error: ${err.message || err}`, "err");
  }
}

async function handleLaunchTask(formValues) {
  if (!state.connected) return;
  try {
    let res;
    const explicitSpeed =
      formValues.speed && formValues.speed !== "default_pref" ? formValues.speed : undefined;
    if (formValues.kind === "review") {
      const args = {
        cwd: formValues.cwd,
        scope: formValues.scope || "uncommitted",
        effort: formValues.effort,
        ephemeral: true,
        wait_seconds: 0,
      };
      if (explicitSpeed) args.speed = explicitSpeed;
      if (formValues.scope === "base" && formValues.base_branch) {
        args.base_branch = formValues.base_branch;
      }
      if (formValues.prompt) args.prompt = formValues.prompt;
      res = await app.callServerTool({ name: "codex_review", arguments: args });
    } else {
      const runArgs = {
        cwd: formValues.cwd || undefined,
        prompt: formValues.prompt,
        sandbox: "read-only",
        effort: formValues.effort,
        ephemeral: false,
        wait_seconds: 0,
      };
      if (explicitSpeed) runArgs.speed = explicitSpeed;
      res = await app.callServerTool({
        name: "codex_run",
        arguments: runArgs,
      });
    }
    const data = parseToolPayload(res);
    if (res?.isError || data?.error) {
      showToast(data?.error || "Launch failed", "err");
      return;
    }
    state.launchModalOpen = false;
    renderModals();
    if (data?.job_id) {
      state.selectionEpoch += 1;
      state.selectedSessionId = data.thread_id
        ? `thread:${data.thread_id}`
        : `job:${data.job_id}`;
      state.mobileDetailOpen = true;
      showToast("Started in background", "ok");
    }
    await refreshDashboard(true);
  } catch (err) {
    showToast(`Launch error: ${err.message || err}`, "err");
  }
}

function formatSessionAsMarkdown(sessionDetail) {
  if (!sessionDetail || !Array.isArray(sessionDetail.turns)) return "";
  const prettyDir = sessionDetail.pretty_cwd || sessionDetail.project || "~";
  const scopeLine =
    sessionDetail.scope_kind === "project"
      ? `Project: \`${
          sessionDetail.group_label || sessionDetail.project || "Workspace"
        }\` (\`${prettyDir}\`)${
          sessionDetail.conversation_title
            ? ` · Conversation: ${sessionDetail.conversation_title}`
            : ""
        }`
      : `Conversation: ${
          sessionDetail.conversation_title || sessionDetail.group_label || "Standalone"
        } (\`${prettyDir}\`)`;
  const lines = [`# ${sessionDetail.title || "Co Session"}`, scopeLine, ""];
  sessionDetail.turns.forEach((t, idx) => {
    const label =
      sessionDetail.turns.length > 1
        ? `## Turn ${t.turn_index || idx + 1}`
        : t.mode === "review"
        ? "## Code Review"
        : "## Analysis";
    lines.push(label);
    if (t.clean_brief) {
      lines.push(`> ${t.clean_brief.split("\n").join("\n> ")}`, "");
    }
    if (t.output) {
      lines.push(t.output, "");
    }
  });
  return lines.join("\n");
}

async function handleAttachSession(sessionDetail) {
  if (!sessionDetail || !state.hostCaps?.updateModelContext) return;
  try {
    await app.updateModelContext({
      content: [{ type: "text", text: formatSessionAsMarkdown(sessionDetail) }],
    });
    showToast("Attached to your next chat message", "ok");
  } catch (err) {
    showToast(`Attach failed: ${err.message || err}`, "err");
  }
}

async function handleVerifyInChat(sessionDetail) {
  if (!sessionDetail || !state.hostCaps?.message) return;
  try {
    if (state.hostCaps?.updateModelContext) {
      await app.updateModelContext({
        content: [{ type: "text", text: formatSessionAsMarkdown(sessionDetail) }],
      });
    }
    const latest = sessionDetail.turns?.[sessionDetail.turns.length - 1];
    const res = await app.sendMessage({
      role: "user",
      content: [
        {
          type: "text",
          text: `Verify the attached Co analysis (${sessionDetail.project || "session"}${
            latest ? `, ${latest.job_id}` : ""
          }) locally under Proven-by-Run and summarize confirmed findings.`,
        },
      ],
    });
    if (res?.isError) showToast("Chat declined message", "err");
    else showToast("Sent to chat", "ok");
  } catch (err) {
    showToast(`Chat error: ${err.message || err}`, "err");
  }
}

function getFilteredSessions() {
  const q = state.searchQuery.trim().toLowerCase();
  return state.sessions.filter((s) => {
    if (state.filterMode === "active" && !isActiveStatus(s.status)) return false;
    if (state.filterMode === "threads" && Number(s.turn_count || 1) < 2) return false;
    if (state.filterMode === "reviews" && s.kind !== "review") return false;
    if (!q) return true;
    const hay = [
      s.title,
      s.latest_title,
      s.group_label,
      s.conversation_title,
      s.project,
      s.pretty_cwd,
      s.model,
      s.thread_id,
      ...(s.job_ids || []),
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return hay.includes(q);
  });
}

function partitionSessionGroups(sessions) {
  const projectMap = new Map();
  const convMap = new Map();

  for (const s of sessions) {
    const isProj = s.scope_kind === "project";
    const gk =
      s.group_key ||
      (isProj ? `project:${s.project || "workspace"}` : `conv:${s.conversation_id || "direct"}`);
    const label =
      s.group_label ||
      (isProj ? s.project || "Project" : s.conversation_title || "Standalone Conversation");
    const targetMap = isProj ? projectMap : convMap;
    if (!targetMap.has(gk)) {
      targetMap.set(gk, {
        key: gk,
        scopeKind: isProj ? "project" : "conversation",
        label,
        subpath: s.group_subpath || null,
        updatedAt: Number(s.updated_at || 0),
        runningCount: 0,
        items: [],
      });
    }
    const g = targetMap.get(gk);
    g.items.push(s);
    const ts = Number(s.updated_at || 0);
    if (ts > g.updatedAt) g.updatedAt = ts;
    if (isActiveStatus(s.status)) g.runningCount += 1;
  }

  const sortGroups = (arr) => arr.sort((a, b) => b.updatedAt - a.updatedAt);
  return {
    projectGroups: sortGroups(Array.from(projectMap.values())),
    conversationGroups: sortGroups(Array.from(convMap.values())),
  };
}

function buildTopbarHtml() {
  const activeCount = Number(state.inventory?.active_count || 0);
  const totalSessions = Number(
    state.inventory?.total_sessions || state.sessions.length || 0
  );
  const curEffort = state.engine.default_effort || "max";
  const primaryEfforts = ["max", "ultra"];
  if (!primaryEfforts.includes(curEffort)) primaryEfforts.push(curEffort);

  const effSpeed = state.engine.effective_speed || "standard";
  const defSpeed = state.engine.default_speed || "inherit";
  const cfgSpeed = state.engine.codex_config_speed || "standard";
  const isFastOn = effSpeed === "fast" || effSpeed === "ultrafast";
  const speedBtnLabel =
    effSpeed === "ultrafast" ? "⚡ Ultrafast" : effSpeed === "fast" ? "⚡ Fast" : "Standard";
  const speedTooltip =
    defSpeed === "inherit"
      ? `Speed: Auto (~/.codex/config.toml: ${formatSpeedLabel(cfgSpeed) || "Standard"}) — click to toggle`
      : `Speed: ${formatSpeedLabel(effSpeed)} — click to toggle Fast / Standard`;

  return `
    <div class="top-left">
      <div class="co-badge" aria-hidden="true">
        <span class="co-badge-num">27</span>
        <span class="co-badge-sym">Co</span>
      </div>
      <span class="top-brand">Co</span>
      ${
        activeCount > 0
          ? `<span class="status-chip status-chip-live"><span class="live-dot"></span>${activeCount} running</span>`
          : `<span class="top-meta">${totalSessions} sessions</span>`
      }
    </div>

    <div class="top-right">
      <div class="effort-pill" title="Default reasoning depth">
        ${primaryEfforts
          .map(
            (ef) =>
              `<button type="button" class="effort-opt ${
                curEffort === ef ? "effort-active" : ""
              }" data-set-effort="${escapeHtml(ef)}">${escapeHtml(ef)}</button>`
          )
          .join("")}
      </div>

      <button
        type="button"
        class="speed-pill ${isFastOn ? "speed-pill-active" : ""}"
        id="btn-toggle-fast"
        title="${escapeHtml(speedTooltip)}"
      >
        ${escapeHtml(speedBtnLabel)}
      </button>

      <button type="button" class="quiet-pill" id="btn-edit-model" title="Change default model & speed tier">
        ${escapeHtml(state.engine.default_model || "gpt-6.2-astra")}
      </button>

      <button type="button" class="icon-btn" id="btn-refresh" title="Refresh">
        ${state.refreshInFlight ? "···" : "↻"}
      </button>

      <button type="button" class="primary-btn" id="btn-open-launch">
        + New
      </button>
    </div>
  `;
}

function buildSessionItemHtml(s, groupScopeKind, groupLabel) {
  const selected = s.session_id === state.selectedSessionId;
  const running = isActiveStatus(s.status);
  const failed = ["failed", "exited_unknown"].includes(s.status);
  const turns = Number(s.turn_count || 1);

  let kindTag = "";
  if (running) {
    kindTag = `<span class="mini-tag mini-tag-live"><span class="live-dot"></span>Running</span>`;
  } else if (failed) {
    kindTag = `<span class="mini-tag mini-tag-err">Failed</span>`;
  } else if (turns > 1) {
    kindTag = `<span class="mini-tag mini-tag-turns">${turns} turns</span>`;
  } else if (s.kind === "review") {
    kindTag = `<span class="mini-tag">Review</span>`;
  }

  // Inside a Project folder, show which Antigravity chat spawned it (plus subfolder if nested);
  // inside a standalone Conversation folder, show the working directory name.
  let contextLabel = "";
  if (groupScopeKind === "project") {
    const subFolder =
      s.project && s.project !== groupLabel && s.project !== "Home" ? s.project : "";
    if (s.conversation_title && subFolder) {
      contextLabel = `${s.conversation_title} · ${subFolder}`;
    } else {
      contextLabel = s.conversation_title || subFolder || "Direct run";
    }
  } else {
    contextLabel = s.project || "Workspace";
  }

  return `
    <div class="session-item ${selected ? "session-active" : ""}" data-select-session="${escapeHtml(
    s.session_id
  )}">
      <div class="session-meta">
        <div class="session-tags">
          <span class="proj-label" title="${escapeHtml(contextLabel)}">${escapeHtml(
    contextLabel
  )}</span>
          ${kindTag}
        </div>
        <span class="session-age">${formatRelativeShort(s.updated_at)}</span>
      </div>
      <div class="session-title">${escapeHtml(s.title)}</div>
      ${
        s.latest_title && turns > 1
          ? `<div class="session-sub">↳ ${escapeHtml(s.latest_title)}</div>`
          : ""
      }
    </div>
  `;
}

function buildGroupFolderHtml(group, forceExpand) {
  const isCollapsed = !forceExpand && Boolean(state.collapsedGroups[group.key]);
  const hasSelected = group.items.some((s) => s.session_id === state.selectedSessionId);
  const iconSvg =
    group.scopeKind === "project"
      ? `<svg class="group-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M2 4.5A1.5 1.5 0 0 1 3.5 3h2.8l1.4 1.5h4.8A1.5 1.5 0 0 1 14 6v5.5a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 2 11.5v-7Z"/></svg>`
      : `<svg class="group-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M3 3.5h10A1.5 1.5 0 0 1 14.5 5v5a1.5 1.5 0 0 1-1.5 1.5H6l-3.2 2.3V11.5H3A1.5 1.5 0 0 1 1.5 10V5A1.5 1.5 0 0 1 3 3.5Z"/></svg>`;

  return `
    <div class="tree-group ${isCollapsed ? "tree-group-collapsed" : ""}">
      <button
        type="button"
        class="group-header ${hasSelected && isCollapsed ? "group-header-selected" : ""}"
        ${forceExpand ? "" : `data-toggle-group="${escapeHtml(group.key)}"`}
        title="${escapeHtml(group.subpath || group.label)}"
      >
        <span class="group-chevron">${isCollapsed ? "▸" : "▾"}</span>
        ${iconSvg}
        <span class="group-name">${escapeHtml(group.label)}</span>
        <span class="group-right">
          ${group.runningCount > 0 ? '<span class="live-dot"></span>' : ""}
          <span class="group-count">${group.items.length}</span>
        </span>
      </button>
      ${
        isCollapsed
          ? ""
          : `<div class="group-children">
               ${group.items
                 .map((s) => buildSessionItemHtml(s, group.scopeKind, group.label))
                 .join("")}
             </div>`
      }
    </div>
  `;
}

function buildSidebarHtml() {
  const filtered = getFilteredSessions();
  const activeCount = state.sessions.filter((s) => isActiveStatus(s.status)).length;
  const filters = [
    ["all", "All"],
    ...(activeCount > 0 ? [["active", `Running (${activeCount})`]] : []),
    ["threads", "Multi-turn"],
    ["reviews", "Reviews"],
  ];

  const forceExpand = Boolean(state.searchQuery.trim()) || state.filterMode === "active";
  const { projectGroups, conversationGroups } = partitionSessionGroups(filtered);

  let listHtml = "";
  if (filtered.length === 0) {
    listHtml = `
      <div class="sidebar-empty">
        <p>No sessions match.</p>
      </div>
    `;
  } else {
    if (projectGroups.length > 0) {
      listHtml += `
        <section class="tree-section">
          <div class="section-heading">
            <span>Projects</span>
            <span class="section-heading-count">${projectGroups.length}</span>
          </div>
          ${projectGroups.map((g) => buildGroupFolderHtml(g, forceExpand)).join("")}
        </section>
      `;
    }
    if (conversationGroups.length > 0) {
      listHtml += `
        <section class="tree-section">
          <div class="section-heading">
            <span>Conversations</span>
            <span class="section-heading-count">${conversationGroups.length}</span>
          </div>
          ${conversationGroups.map((g) => buildGroupFolderHtml(g, forceExpand)).join("")}
        </section>
      `;
    }
  }

  return `
    <div class="sidebar-controls">
      <input
        type="search"
        id="search-input"
        class="search-input"
        placeholder="Search projects, chats, or sessions..."
        value="${escapeHtml(state.searchQuery)}"
      />
      <div class="filter-tabs">
        ${filters
          .map(
            ([k, label]) =>
              `<button type="button" class="filter-tab ${
                state.filterMode === k ? "filter-tab-active" : ""
              }" data-filter="${k}">${escapeHtml(label)}</button>`
          )
          .join("")}
      </div>
    </div>
    <div class="session-list" id="session-list">${listHtml}</div>
  `;
}

function buildTurnHtml(turn, idx, totalTurns) {
  const jid = turn.job_id;
  const active = isActiveStatus(turn.status);
  const promptExpanded = Boolean(state.expandedPrompts[jid]);
  const stepsExpanded = Boolean(state.expandedSteps[jid]) || active;
  const cleanBrief = String(turn.clean_brief || turn.prompt || "").trim();
  const isLongBrief = cleanBrief.length > 360 || cleanBrief.split("\n").length > 6;
  const steps = Array.isArray(turn.clean_steps) ? turn.clean_steps : [];
  const usageText = summarizeUsage(turn.usage);

  const turnHeading =
    totalTurns > 1
      ? `Turn ${turn.turn_index || idx + 1}${idx > 0 ? " · Follow-up" : ""}`
      : turn.mode === "review"
      ? "Code Review"
      : "Prompt";

  // Build steps disclosure line
  let stepsSection = "";
  if (active) {
    const tailSteps = steps.slice(-6);
    stepsSection = `
      <div class="live-box">
        <div class="live-box-head">
          <div class="live-box-title">
            <span class="live-dot"></span>
            <span>Thinking (${escapeHtml(turn.effort || "max")}${
      turn.speed === "fast" || turn.speed === "ultrafast"
        ? ` · ⚡ ${escapeHtml(formatSpeedLabel(turn.speed))}`
        : ""
    }) · ${formatDuration(turn.elapsed_seconds)}</span>
          </div>
          <button type="button" class="stop-btn" data-cancel-job="${escapeHtml(jid)}">Stop</button>
        </div>
        ${
          tailSteps.length > 0
            ? `<div class="step-list">${tailSteps
                .map(
                  (st) => `
                  <div class="step-row">
                    <span class="step-icon">${
                      st.status === "running" ? "⋯" : st.status === "err" ? "!" : "✓"
                    }</span>
                    <code class="step-text">${escapeHtml(st.text)}</code>
                  </div>`
                )
                .join("")}</div>`
            : `<div class="step-placeholder">Starting reasoning session...</div>`
        }
      </div>
    `;
  } else if (steps.length > 0 || usageText || turn.elapsed_seconds) {
    const summaryBits = [];
    if (steps.length > 0) {
      summaryBits.push(`${steps.length} ${steps.length === 1 ? "check" : "checks"}`);
    }
    if (turn.elapsed_seconds) summaryBits.push(formatDuration(turn.elapsed_seconds));
    if (usageText) summaryBits.push(usageText);

    stepsSection = `
      <div class="trace-block">
        <button type="button" class="trace-toggle" data-toggle-steps="${escapeHtml(jid)}">
          <span class="trace-arrow">${stepsExpanded ? "▾" : "▸"}</span>
          <span>${escapeHtml(summaryBits.join(" · "))}</span>
        </button>
        ${
          stepsExpanded
            ? `<div class="trace-drawer">
                ${
                  steps.length > 0
                    ? `<div class="step-list">${steps
                        .map(
                          (st) => `
                          <div class="step-row step-kind-${escapeHtml(st.kind)}">
                            <span class="step-icon">${
                              st.kind === "note"
                                ? "•"
                                : st.kind === "search"
                                ? "⌕"
                                : st.status === "err"
                                ? "!"
                                : "✓"
                            }</span>
                            <span class="${
                              st.kind === "cmd" ? "step-cmd" : "step-note"
                            }">${escapeHtml(st.text)}</span>
                          </div>`
                        )
                        .join("")}</div>`
                    : ""
                }
                ${
                  turn.artifacts?.last_message
                    ? `<div class="trace-foot">
                         <button type="button" class="link-btn" data-open-file="${escapeHtml(
                           turn.artifacts.last_message
                         )}">Open saved Markdown file</button>
                       </div>`
                    : ""
                }
               </div>`
            : ""
        }
      </div>
    `;
  }

  return `
    <article class="turn-section" id="turn-card-${idx + 1}">
      ${
        cleanBrief
          ? `
        <div class="question-card">
          <div class="question-head">
            <div class="question-meta">
              <span class="turn-pill">${escapeHtml(turnHeading)}</span>
              <span class="subtle-meta">${escapeHtml(turn.effort || "max")}</span>
              ${
                turn.speed
                  ? `<span class="subtle-meta">· ${
                      turn.speed === "fast" || turn.speed === "ultrafast" ? "⚡ " : ""
                    }${escapeHtml(formatSpeedLabel(turn.speed))}</span>`
                  : ""
              }
              ${
                turn.started_at
                  ? `<span class="subtle-meta">· ${escapeHtml(
                      formatTimestamp(turn.started_at)
                    )}</span>`
                  : ""
              }
            </div>
            <button type="button" class="link-btn" data-copy-prompt="${escapeHtml(
              jid
            )}">Copy prompt</button>
          </div>
          <div class="question-body ${
            isLongBrief && !promptExpanded ? "question-clamped" : ""
          }">
            <div class="prose prose-compact">${renderMarkdown(cleanBrief)}</div>
          </div>
          ${
            isLongBrief
              ? `<button type="button" class="expand-btn" data-toggle-prompt="${escapeHtml(
                  jid
                )}">${promptExpanded ? "Show less" : "Show full prompt"}</button>`
              : ""
          }
        </div>
      `
          : ""
      }

      ${stepsSection}

      ${
        turn.error_message
          ? `<div class="alert-err">${escapeHtml(turn.error_message)}</div>`
          : ""
      }

      ${
        turn.output
          ? `
        <div class="answer-block">
          <div class="answer-toolbar">
            <span class="answer-author">Co</span>
            <button type="button" class="link-btn" data-copy-output="${escapeHtml(
              jid
            )}">Copy response</button>
          </div>
          <div class="prose">${renderMarkdown(turn.output)}</div>
        </div>
      `
          : !active && turn.stderr_tail
          ? `<pre class="err-pre">${escapeHtml(turn.stderr_tail)}</pre>`
          : ""
      }
    </article>
  `;
}

function buildReaderHtml() {
  if (!state.selectedSessionId) {
    return `
      <div class="reader-empty">
        <div class="co-badge co-badge-lg" aria-hidden="true">
          <span class="co-badge-num">27</span>
          <span class="co-badge-sym">Co</span>
        </div>
        <h2>Select a session</h2>
        <p>Read multi-turn derivations, mathematical audits, and code reviews in one continuous timeline.</p>
      </div>
    `;
  }

  const summary =
    state.sessions.find((s) => s.session_id === state.selectedSessionId) || {};
  const detail = state.sessionCache[state.selectedSessionId];
  const loading =
    state.loadingSessionId === state.selectedSessionId && !detail;

  if (loading || !detail) {
    return `
      <div class="reader-empty">
        <p>Loading conversation...</p>
      </div>
    `;
  }

  const turns = Array.isArray(detail.turns) ? detail.turns : [];
  const canAttach = Boolean(state.hostCaps?.updateModelContext);
  const canMessage = Boolean(state.hostCaps?.message);
  const totalElapsed =
    summary.total_elapsed_seconds ||
    turns.reduce((acc, t) => acc + Number(t.elapsed_seconds || 0), 0);

  const scopeKind = summary.scope_kind || detail.scope_kind || "conversation";
  const groupLabel =
    summary.group_label ||
    detail.group_label ||
    summary.project ||
    detail.project ||
    "Workspace";
  const convTitle =
    summary.conversation_title || detail.conversation_title || "";
  const prettyCwd = summary.pretty_cwd || detail.pretty_cwd || "~";

  const scopeCrumbHtml =
    scopeKind === "project"
      ? `
          <span class="scope-pill scope-pill-project" title="${escapeHtml(
            detail.group_subpath || summary.group_subpath || prettyCwd
          )}">Project · ${escapeHtml(groupLabel)}</span>
          ${
            convTitle
              ? `<span class="subtle-meta">›</span><span class="crumb-chat" title="Origin Antigravity conversation">${escapeHtml(
                  convTitle
                )}</span>`
              : ""
          }
          <span class="subtle-meta">·</span>
          <span class="crumb-proj" title="${escapeHtml(
            detail.cwd || summary.cwd || ""
          )}">${escapeHtml(prettyCwd)}</span>
        `
      : `
          <span class="scope-pill scope-pill-conv" title="Standalone Antigravity conversation (outside Projects)">Conversation · ${escapeHtml(
            convTitle || groupLabel
          )}</span>
          <span class="subtle-meta">·</span>
          <span class="crumb-proj" title="${escapeHtml(
            detail.cwd || summary.cwd || ""
          )}">${escapeHtml(prettyCwd)}</span>
        `;

  return `
    <div class="reader-scroll" id="reader-scroll">
      <div class="reader-column">
        <header class="session-header">
          <div class="session-header-top">
            <div class="breadcrumb-row">
              <button type="button" class="link-btn mobile-only" id="btn-mobile-back">&larr; Sessions</button>
              ${scopeCrumbHtml}
              <span class="subtle-meta">·</span>
              <span class="subtle-meta">${escapeHtml(
                summary.model || turns[turns.length - 1]?.model || state.engine.default_model
              )}</span>
              ${
                summary.speed || turns[turns.length - 1]?.speed
                  ? `<span class="subtle-meta">·</span><span class="subtle-meta">${
                      ["fast", "ultrafast"].includes(
                        summary.speed || turns[turns.length - 1]?.speed
                      )
                        ? "⚡ "
                        : ""
                    }${escapeHtml(
                      formatSpeedLabel(summary.speed || turns[turns.length - 1]?.speed)
                    )}</span>`
                  : ""
              }
              <span class="subtle-meta">·</span>
              <span class="subtle-meta">${formatDuration(totalElapsed)}</span>
            </div>

            <div class="header-actions">
              ${
                canAttach
                  ? '<button type="button" class="quiet-btn" id="btn-attach">Attach</button>'
                  : ""
              }
              ${
                canMessage
                  ? '<button type="button" class="quiet-btn" id="btn-verify-chat">Verify in Chat</button>'
                  : ""
              }
              <button type="button" class="quiet-btn" id="btn-copy-all">Copy All</button>
              <button type="button" class="quiet-btn ${
                state.showTechInfo ? "quiet-btn-on" : ""
              }" id="btn-toggle-info" title="Show technical IDs">Info</button>
            </div>
          </div>

          <h1 class="reader-title">${escapeHtml(
            summary.title || detail.title || "Session"
          )}</h1>

          ${
            state.showTechInfo
              ? `
            <div class="tech-drawer">
              ${
                detail.thread_id
                  ? `<div><span>Thread ID:</span> <code>${escapeHtml(
                      detail.thread_id
                    )}</code> <button type="button" class="link-btn" data-copy-raw="${escapeHtml(
                      detail.thread_id
                    )}">Copy</button></div>`
                  : ""
              }
              <div><span>Runs:</span> <code>${escapeHtml(
                turns.map((t) => t.job_id).join(", ")
              )}</code></div>
              <div><span>CLI:</span> <code>${escapeHtml(
                state.engine.codex_version || "codex"
              )}</code></div>
            </div>
          `
              : ""
          }

          ${
            turns.length > 1
              ? `
            <nav class="turn-jump-bar" aria-label="Conversation turns">
              ${turns
                .map(
                  (t, i) =>
                    `<button type="button" class="jump-pill" data-jump-turn="${
                      i + 1
                    }">Turn ${t.turn_index || i + 1}</button>`
                )
                .join('<span class="jump-arrow">&rarr;</span>')}
            </nav>
          `
              : ""
          }
        </header>

        <div class="turns-stream">
          ${turns.map((t, i) => buildTurnHtml(t, i, turns.length)).join("")}
        </div>
      </div>
    </div>
  `;
}

function buildModalsHtml() {
  let html = "";
  if (state.launchModalOpen) {
    const selectedSummary = state.sessions.find(
      (s) => s.session_id === state.selectedSessionId
    );
    const defaultCwd =
      selectedSummary?.cwd ||
      (state.knownProjects[0] && state.knownProjects[0].root) ||
      (state.sessions[0] && state.sessions[0].cwd) ||
      "";
    const matchedProj = state.knownProjects.find((p) => p.root === defaultCwd);

    html += `
      <div class="modal-mask">
        <form class="modal-dialog" id="form-launch">
          <div class="modal-bar">
            <h3>New Co Session</h3>
            <button type="button" class="link-btn" id="btn-close-modal">Close</button>
          </div>
          <div class="modal-body">
            <div class="field-row field-row-3">
              <label class="field">
                <span>Type</span>
                <select name="kind" id="launch-kind">
                  <option value="run">Reasoning / Audit</option>
                  <option value="review">Git Diff Review</option>
                </select>
              </label>
              <label class="field">
                <span>Effort</span>
                <select name="effort">
                  ${EFFORT_CHOICES.map(
                    (ef) =>
                      `<option value="${ef}" ${
                        ef === state.engine.default_effort ? "selected" : ""
                      }>${ef}</option>`
                  ).join("")}
                </select>
              </label>
              <label class="field">
                <span>Speed</span>
                <select name="speed">
                  <option value="default_pref" selected>Default (${escapeHtml(
                    formatSpeedLabel(state.engine.effective_speed) || "Standard"
                  )})</option>
                  <option value="fast">⚡ Fast (~2x)</option>
                  <option value="standard">Standard (1x)</option>
                  <option value="ultrafast">⚡ Ultrafast</option>
                </select>
              </label>
            </div>

            ${
              state.knownProjects.length > 0
                ? `
              <label class="field">
                <span>Antigravity Project</span>
                <select id="launch-project-select">
                  ${state.knownProjects
                    .map(
                      (p) =>
                        `<option value="${escapeHtml(p.root)}" ${
                          matchedProj && matchedProj.root === p.root ? "selected" : ""
                        }>${escapeHtml(p.name)} (${escapeHtml(p.pretty_root)})</option>`
                    )
                    .join("")}
                  <option value="__custom__" ${!matchedProj ? "selected" : ""}>Custom directory...</option>
                </select>
              </label>
            `
                : ""
            }

            <label class="field">
              <span>Working Directory</span>
              <input type="text" name="cwd" id="launch-cwd-input" value="${escapeHtml(
                defaultCwd
              )}" placeholder="/path/to/project" required />
            </label>

            <div id="review-extra-fields" style="display:none;" class="field-row">
              <label class="field">
                <span>Diff Scope</span>
                <select name="scope" id="launch-scope">
                  <option value="uncommitted">Uncommitted changes</option>
                  <option value="base">Branch diff vs base</option>
                  <option value="custom">Custom prompt only</option>
                </select>
              </label>
              <label class="field" id="field-base-branch" style="display:none;">
                <span>Base Branch</span>
                <input type="text" name="base_branch" value="main" />
              </label>
            </div>

            <label class="field">
              <span>Question or Review Focus</span>
              <textarea name="prompt" rows="5" placeholder="Describe the theorem, design trade-off, bug, or review focus..."></textarea>
            </label>
          </div>
          <div class="modal-foot">
            <span class="subtle-meta">Runs read-only in background</span>
            <button type="submit" class="primary-btn">Start</button>
          </div>
        </form>
      </div>
    `;
  }

  if (state.modelModalOpen) {
    const curDefSpeed = state.engine.default_speed || "inherit";
    const cfgLabel = formatSpeedLabel(state.engine.codex_config_speed) || "Standard";
    html += `
      <div class="modal-mask">
        <form class="modal-dialog modal-narrow" id="form-model">
          <div class="modal-bar">
            <h3>Model &amp; Speed Defaults</h3>
            <button type="button" class="link-btn" id="btn-close-modal">Close</button>
          </div>
          <div class="modal-body">
            <label class="field">
              <span>Default Model</span>
              <input type="text" name="default_model" value="${escapeHtml(
                state.engine.default_model || ""
              )}" placeholder="gpt-6.2-astra" required />
            </label>
            <label class="field">
              <span>Default Speed Tier</span>
              <select name="default_speed">
                <option value="inherit" ${
                  curDefSpeed === "inherit" ? "selected" : ""
                }>Auto — follow config.toml (${escapeHtml(cfgLabel)})</option>
                <option value="fast" ${
                  curDefSpeed === "fast" ? "selected" : ""
                }>⚡ Fast (~2x speed)</option>
                <option value="standard" ${
                  curDefSpeed === "standard" ? "selected" : ""
                }>Standard (1x quota)</option>
                <option value="ultrafast" ${
                  curDefSpeed === "ultrafast" ? "selected" : ""
                }>⚡ Ultrafast (Astra / Sol)</option>
              </select>
            </label>
          </div>
          <div class="modal-foot">
            <span class="subtle-meta">Applies to new runs</span>
            <button type="submit" class="primary-btn">Save</button>
          </div>
        </form>
      </div>
    `;
  }
  return html;
}

function renderTopbar() {
  const el = document.getElementById("topbar");
  if (el) el.innerHTML = buildTopbarHtml();
}

function renderReader() {
  const pane = document.getElementById("reader-pane");
  if (!pane) return;
  const prevScroll = document.getElementById("reader-scroll")?.scrollTop ?? 0;
  pane.innerHTML = buildReaderHtml();
  const nextScroll = document.getElementById("reader-scroll");
  if (nextScroll) nextScroll.scrollTop = prevScroll;
}

function renderModals() {
  const el = document.getElementById("modal-layer");
  if (el) el.innerHTML = buildModalsHtml();
}

function renderApp() {
  const shell = document.getElementById("app-shell");
  if (!shell) return;

  const activeEl = document.activeElement;
  const wasSearching = activeEl && activeEl.id === "search-input";
  const selStart = wasSearching ? activeEl.selectionStart : null;
  const selEnd = wasSearching ? activeEl.selectionEnd : null;
  const listScroll = document.getElementById("session-list")?.scrollTop ?? 0;
  const readScroll = document.getElementById("reader-scroll")?.scrollTop ?? 0;

  shell.className = `shell ${state.mobileDetailOpen ? "mobile-reading" : ""}`;
  document.getElementById("topbar").innerHTML = buildTopbarHtml();
  document.getElementById("sidebar-pane").innerHTML = buildSidebarHtml();
  document.getElementById("reader-pane").innerHTML = buildReaderHtml();
  // Leave #modal-layer untouched so background polling never disturbs typing

  const newList = document.getElementById("session-list");
  if (newList) newList.scrollTop = listScroll;
  const newRead = document.getElementById("reader-scroll");
  if (newRead) newRead.scrollTop = readScroll;

  if (wasSearching) {
    const inp = document.getElementById("search-input");
    if (inp) {
      inp.focus();
      if (selStart !== null && selEnd !== null) inp.setSelectionRange(selStart, selEnd);
    }
  }
}

function findTurnByJobId(jobId) {
  const cur = state.sessionCache[state.selectedSessionId];
  if (!cur || !Array.isArray(cur.turns)) return null;
  return cur.turns.find((t) => t.job_id === jobId) || null;
}

function wireEvents() {
  document.addEventListener("click", async (e) => {
    const extLink = e.target.closest("a[data-ext-url]");
    if (extLink) {
      e.preventDefault();
      const url = extLink.dataset.extUrl;
      try {
        if (state.hostCaps?.openLinks) {
          await app.openLink({ url });
        } else {
          await copyText(url, "Copied link");
        }
      } catch (_) {
        await copyText(url, "Copied link");
      }
      return;
    }

    const target = e.target.closest("button, [data-select-session]");
    if (!target) return;

    if (target.dataset.cancelJob) {
      e.stopPropagation();
      await handleCancelJob(target.dataset.cancelJob);
      return;
    }

    if (target.dataset.setEffort) {
      await handleSetDefaults({ default_effort: target.dataset.setEffort });
      return;
    }

    if (target.id === "btn-toggle-fast") {
      const effSpeed = state.engine.effective_speed || "standard";
      const cfgSpeed = state.engine.codex_config_speed || "standard";
      const nextSpeed =
        effSpeed === "fast" || effSpeed === "ultrafast"
          ? "standard"
          : cfgSpeed === "fast"
          ? "inherit"
          : "fast";
      await handleSetDefaults({ default_speed: nextSpeed });
      return;
    }

    if (target.id === "btn-edit-model") {
      state.modelModalOpen = true;
      renderModals();
      return;
    }

    if (target.id === "btn-refresh") {
      await refreshDashboard(false);
      return;
    }

    if (target.id === "btn-open-launch") {
      state.launchModalOpen = true;
      renderModals();
      return;
    }

    if (target.id === "btn-close-modal") {
      state.launchModalOpen = false;
      state.modelModalOpen = false;
      renderModals();
      return;
    }

    if (target.id === "btn-mobile-back") {
      state.mobileDetailOpen = false;
      renderApp();
      return;
    }

    if (target.dataset.toggleGroup) {
      if (Boolean(state.searchQuery.trim()) || state.filterMode === "active") {
        return;
      }
      const gk = target.dataset.toggleGroup;
      state.collapsedGroups[gk] = !state.collapsedGroups[gk];
      const sidebar = document.getElementById("sidebar-pane");
      if (sidebar) {
        const listScroll = document.getElementById("session-list")?.scrollTop ?? 0;
        sidebar.innerHTML = buildSidebarHtml();
        const nextList = document.getElementById("session-list");
        if (nextList) nextList.scrollTop = listScroll;
      }
      return;
    }

    if (target.dataset.filter) {
      state.filterMode = target.dataset.filter;
      renderApp();
      return;
    }

    if (target.dataset.togglePrompt) {
      const jid = target.dataset.togglePrompt;
      state.expandedPrompts[jid] = !state.expandedPrompts[jid];
      renderReader();
      return;
    }

    if (target.dataset.toggleSteps) {
      const jid = target.dataset.toggleSteps;
      state.expandedSteps[jid] = !state.expandedSteps[jid];
      renderReader();
      return;
    }

    if (target.id === "btn-toggle-info") {
      state.showTechInfo = !state.showTechInfo;
      renderReader();
      return;
    }

    if (target.dataset.jumpTurn) {
      const el = document.getElementById(`turn-card-${target.dataset.jumpTurn}`);
      if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      return;
    }

    if (target.dataset.copyPrompt) {
      const t = findTurnByJobId(target.dataset.copyPrompt);
      if (t) await copyText(t.clean_brief || t.prompt || "", "Copied prompt");
      return;
    }

    if (target.dataset.copyOutput) {
      const t = findTurnByJobId(target.dataset.copyOutput);
      if (t?.output) await copyText(t.output, "Copied response");
      return;
    }

    if (target.dataset.copyRaw) {
      await copyText(target.dataset.copyRaw, "Copied ID");
      return;
    }

    if (target.id === "btn-copy-all") {
      const det = state.sessionCache[state.selectedSessionId];
      if (det) await copyText(formatSessionAsMarkdown(det), "Copied full session");
      return;
    }

    if (target.id === "btn-attach") {
      await handleAttachSession(state.sessionCache[state.selectedSessionId]);
      return;
    }

    if (target.id === "btn-verify-chat") {
      await handleVerifyInChat(state.sessionCache[state.selectedSessionId]);
      return;
    }

    if (target.classList.contains("js-copy-code")) {
      const code = target.closest(".code-card")?.querySelector("code");
      if (code) await copyText(code.textContent, "Copied code");
      return;
    }

    if (target.dataset.openFile) {
      const cleanPath = target.dataset.openFile;
      try {
        const res = await app.request(
          {
            method: "com.google.antigravity/toggle-aux-pane",
            params: { tabType: "fileView", uri: `file://${cleanPath}` },
          },
          McpUiOpenLinkResultSchema
        );
        if (res?.isError) {
          await copyText(cleanPath, "Copied path (open in side pane from a conversation)");
        }
      } catch (_) {
        await copyText(cleanPath, "Copied file path");
      }
      return;
    }

    if (target.dataset.selectSession) {
      const sid = target.dataset.selectSession;
      const changed = state.selectedSessionId !== sid;
      state.selectionEpoch += 1;
      state.selectedSessionId = sid;
      state.mobileDetailOpen = true;
      renderApp();
      if (changed) {
        const scroller = document.getElementById("reader-scroll");
        if (scroller) scroller.scrollTop = 0;
      }
      await fetchSessionDetail(sid, false);
    }
  });

  document.addEventListener("input", (e) => {
    if (e.target && e.target.id === "search-input") {
      state.searchQuery = e.target.value;
      renderApp();
    }
  });

  document.addEventListener("change", (e) => {
    if (e.target && e.target.id === "launch-project-select") {
      const val = e.target.value;
      const cwdInp = document.getElementById("launch-cwd-input");
      if (cwdInp && val && val !== "__custom__") {
        cwdInp.value = val;
      } else if (cwdInp && val === "__custom__") {
        cwdInp.focus();
      }
      return;
    }

    if (e.target && (e.target.id === "launch-kind" || e.target.id === "launch-scope")) {
      const kindEl = document.getElementById("launch-kind");
      const revWrap = document.getElementById("review-extra-fields");
      const scopeEl = document.getElementById("launch-scope");
      const baseWrap = document.getElementById("field-base-branch");
      if (kindEl && revWrap) {
        const isRev = kindEl.value === "review";
        revWrap.style.display = isRev ? "" : "none";
        if (baseWrap && scopeEl) {
          baseWrap.style.display = isRev && scopeEl.value === "base" ? "" : "none";
        }
      }
    }
  });

  document.addEventListener("submit", async (e) => {
    if (e.target && e.target.id === "form-launch") {
      e.preventDefault();
      const fd = new FormData(e.target);
      const kind = String(fd.get("kind") || "run");
      const prompt = String(fd.get("prompt") || "").trim();
      if (kind === "run" && !prompt) {
        showToast("Please enter a question or brief", "err");
        return;
      }
      await handleLaunchTask({
        kind,
        cwd: String(fd.get("cwd") || "").trim(),
        effort: String(fd.get("effort") || state.engine.default_effort),
        speed: String(fd.get("speed") || "default_pref"),
        scope: String(fd.get("scope") || "uncommitted"),
        base_branch: String(fd.get("base_branch") || "main").trim(),
        prompt,
      });
      return;
    }

    if (e.target && e.target.id === "form-model") {
      e.preventDefault();
      const fd = new FormData(e.target);
      const model = String(fd.get("default_model") || "").trim();
      const speed = String(fd.get("default_speed") || "inherit").trim();
      state.modelModalOpen = false;
      renderModals();
      const updates = { default_speed: speed };
      if (model) updates.default_model = model;
      await handleSetDefaults(updates);
    }
  });
}

function applyThemeContext(ctx) {
  if (!ctx) return;
  if (ctx.theme) {
    applyDocumentTheme(ctx.theme);
    document.documentElement.dataset.theme = ctx.theme;
  }
  if (ctx.styles?.variables) {
    applyHostStyleVariables(ctx.styles.variables);
  }
}

let initialResultReceived = false;

app.ontoolinput = ({ arguments: args }) => {
  if (args?.session_id) {
    state.selectionEpoch += 1;
    state.selectedSessionId = String(args.session_id);
  } else if (args?.job_id) {
    state.selectionEpoch += 1;
    state.selectedSessionId = `job:${args.job_id}`;
  }
};

app.ontoolresult = (result) => {
  initialResultReceived = true;
  const payload = parseToolPayload(result);
  if (payload) {
    ingestDashboardPayload(payload, { fromToolResult: true });
  }
};

app.onhostcontextchanged = (ctx) => {
  applyThemeContext(ctx);
};

async function boot() {
  wireEvents();
  renderApp();

  try {
    await app.connect();
    state.connected = true;
    state.hostCaps = app.getHostCapabilities() || {};
    applyThemeContext(app.getHostContext());
    renderApp();

    setTimeout(() => {
      if (!initialResultReceived) refreshDashboard(true);
    }, 320);

    let lastPoll = Date.now();
    setInterval(() => {
      if (!state.connected || document.hidden) return;
      const hasActive = state.sessions.some((s) => isActiveStatus(s.status));
      const waitMs = hasActive ? 2500 : 15000;
      if (Date.now() - lastPoll >= waitMs) {
        lastPoll = Date.now();
        refreshDashboard(true);
      }
    }, 1000);
  } catch (err) {
    showToast(`Connecting: ${err.message || err}`, "err");
  }
}

boot();
