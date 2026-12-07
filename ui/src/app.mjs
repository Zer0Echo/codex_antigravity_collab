import {
  App,
  McpUiOpenLinkResultSchema,
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";

const APP_VERSION = "1.6.0";
const EFFORT_LEVELS = ["max", "ultra", "xhigh", "high", "medium", "low"];

const state = {
  connected: false,
  hostCaps: {},
  engine: {
    codex_version: "...",
    codex_bin: "",
    default_model: "gpt-6.2-astra",
    default_effort: "max",
    max_jobs: 100,
    max_concurrent: 8,
    state_dir: "",
  },
  inventory: null,
  jobs: [],
  threads: [],
  selectedJobId: null,
  selectionEpoch: 0,
  detailCache: {},
  detailLoadingId: null,
  leftTab: "runs", // "runs" | "threads"
  detailTab: "output", // "output" | "prompt" | "activity" | "receipt"
  filterStatus: "all", // "all" | "active" | "completed" | "review" | "failed"
  searchQuery: "",
  autoRefresh: true,
  refreshInFlight: false,
  mobileInspectorOpen: false,
  launchModalOpen: false,
  modelModalOpen: false,
  lastUpdatedTs: null,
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

function formatDuration(sec) {
  const n = Number(sec || 0);
  if (!Number.isFinite(n) || n < 0) return "0s";
  if (n < 60) return `${n.toFixed(n < 10 ? 1 : 0)}s`;
  const mins = Math.floor(n / 60);
  const rem = Math.round(n % 60);
  if (mins < 60) return `${mins}m ${rem}s`;
  const hrs = Math.floor(mins / 60);
  return `${hrs}h ${mins % 60}m`;
}

function formatRelativeTime(epochSec) {
  if (!epochSec) return "";
  const diff = Math.max(0, Date.now() / 1000 - Number(epochSec));
  if (diff < 10) return "just now";
  if (diff < 60) return `${Math.floor(diff)}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  const d = new Date(Number(epochSec) * 1000);
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function basename(pathStr) {
  if (!pathStr) return "~";
  const cleaned = String(pathStr).replace(/\/+$/, "");
  const parts = cleaned.split("/");
  return parts[parts.length - 1] || cleaned;
}

function isActiveStatus(st) {
  return st === "starting" || st === "running";
}

function renderInlineMarkdown(escapedLine) {
  let out = escapedLine;
  // Proven-by-Run semantic badges
  out = out.replace(
    /\[PROVEN\]/g,
    '<span class="tag-proven">[PROVEN]</span>'
  );
  out = out.replace(
    /\[STATIC\]/g,
    '<span class="tag-static">[STATIC]</span>'
  );
  // Inline code
  out = out.replace(/`([^`]+)`/g, '<code class="md-inline-code">$1</code>');
  // Bold & italic
  out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/(^|\s)\*([^*]+)\*(?=\s|$|[.,;:!?])/g, "$1<em>$2</em>");
  return out;
}

function renderSafeMarkdown(rawText) {
  if (!rawText) return '<div class="empty-note">No output recorded yet.</div>';
  const normalized = String(rawText).replace(/\r\n/g, "\n");
  const lines = normalized.split("\n");
  const html = [];
  let inCode = false;
  let codeLang = "";
  let codeLines = [];
  let inList = false;
  let inTable = false;
  let tableRows = [];

  const flushList = () => {
    if (inList) {
      html.push("</ul>");
      inList = false;
    }
  };

  const flushTable = () => {
    if (!inTable) return;
    inTable = false;
    if (tableRows.length === 0) return;
    html.push('<div class="md-table-wrap"><table class="md-table">');
    tableRows.forEach((row, idx) => {
      const cells = row
        .replace(/^\||\|$/g, "")
        .split("|")
        .map((c) => c.trim());
      if (idx === 1 && cells.every((c) => /^:?-+:?$/.test(c))) {
        return;
      }
      const tag = idx === 0 ? "th" : "td";
      html.push(
        "<tr>" +
          cells
            .map((c) => `<${tag}>${renderInlineMarkdown(escapeHtml(c))}</${tag}>`)
            .join("") +
          "</tr>"
      );
    });
    html.push("</table></div>");
    tableRows = [];
  };

  for (let i = 0; i < lines.length; i++) {
    const rawLine = lines[i];
    if (rawLine.startsWith("```")) {
      flushList();
      flushTable();
      if (!inCode) {
        inCode = true;
        codeLang = rawLine.slice(3).trim();
        codeLines = [];
      } else {
        const escapedCode = escapeHtml(codeLines.join("\n"));
        const langBadge = codeLang
          ? `<span class="code-lang">${escapeHtml(codeLang)}</span>`
          : '<span class="code-lang">code</span>';
        html.push(
          `<div class="md-code-block"><div class="md-code-bar">${langBadge}<button class="btn-ghost btn-xs js-copy-code" type="button">Copy</button></div><pre><code>${escapedCode}</code></pre></div>`
        );
        inCode = false;
        codeLang = "";
        codeLines = [];
      }
      continue;
    }

    if (inCode) {
      codeLines.push(rawLine);
      continue;
    }

    const trimmed = rawLine.trim();
    if (trimmed.startsWith("|") && trimmed.endsWith("|") && trimmed.length > 2) {
      flushList();
      inTable = true;
      tableRows.push(trimmed);
      continue;
    } else if (inTable) {
      flushTable();
    }

    if (!trimmed) {
      flushList();
      continue;
    }

    if (/^---+$/.test(trimmed)) {
      flushList();
      html.push('<hr class="md-hr"/>');
      continue;
    }

    const hMatch = trimmed.match(/^(#{1,4})\s+(.*)$/);
    if (hMatch) {
      flushList();
      const lvl = Math.min(4, hMatch[1].length + 1);
      html.push(
        `<h${lvl} class="md-h">${renderInlineMarkdown(escapeHtml(hMatch[2]))}</h${lvl}>`
      );
      continue;
    }

    const liMatch = rawLine.match(/^\s*(?:[-*+]|\d+\.)\s+(.*)$/);
    if (liMatch) {
      if (!inList) {
        html.push('<ul class="md-list">');
        inList = true;
      }
      html.push(`<li>${renderInlineMarkdown(escapeHtml(liMatch[1]))}</li>`);
      continue;
    } else {
      flushList();
    }

    if (trimmed.startsWith(">")) {
      const q = trimmed.replace(/^>\s?/, "");
      html.push(
        `<blockquote class="md-quote">${renderInlineMarkdown(escapeHtml(q))}</blockquote>`
      );
      continue;
    }

    html.push(`<p class="md-p">${renderInlineMarkdown(escapeHtml(rawLine))}</p>`);
  }

  if (inCode) {
    html.push(
      `<div class="md-code-block"><pre><code>${escapeHtml(codeLines.join("\n"))}</code></pre></div>`
    );
  }
  flushList();
  flushTable();
  return html.join("");
}

function showToast(msg, kind = "info") {
  const box = document.getElementById("toast-box");
  if (!box) return;
  const el = document.createElement("div");
  el.className = `toast toast-${kind}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => {
    el.classList.add("toast-out");
    setTimeout(() => el.remove(), 220);
  }, 2600);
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
  const userChangedSelectionMidFlight = epochAtReq !== state.selectionEpoch;

  if (payload.engine) {
    state.engine = { ...state.engine, ...payload.engine };
  }
  if (payload.inventory && typeof payload.inventory === "object") {
    state.inventory = payload.inventory;
  }
  if (Array.isArray(payload.jobs)) {
    state.jobs = payload.jobs;
  }
  if (Array.isArray(payload.threads)) {
    state.threads = payload.threads;
  }
  state.lastUpdatedTs = Date.now();

  if (!userChangedSelectionMidFlight) {
    if (fromToolResult && payload.selected_job_id) {
      state.selectedJobId = payload.selected_job_id;
    } else if (!state.selectedJobId) {
      state.selectedJobId =
        payload.selected_job_id ||
        (state.jobs.length > 0 ? state.jobs[0].job_id : null);
    }
  }

  if (payload.selected_detail && payload.selected_detail.job_id) {
    const djid = payload.selected_detail.job_id;
    const existing = state.detailCache[djid];
    // Never overwrite an already-loaded full terminal report with a 24k dashboard preview
    if (
      !existing ||
      existing.is_preview ||
      isActiveStatus(payload.selected_detail.status) ||
      existing.status !== payload.selected_detail.status
    ) {
      state.detailCache[djid] = payload.selected_detail;
    }
  }

  renderApp();

  if (state.selectedJobId) {
    const selectedSummary = state.jobs.find((j) => j.job_id === state.selectedJobId);
    const cached = state.detailCache[state.selectedJobId];
    const needsFullLoad =
      !cached ||
      (cached.is_preview && cached.output_truncated) ||
      (selectedSummary &&
        (isActiveStatus(selectedSummary.status) ||
          cached.status !== selectedSummary.status));
    if (needsFullLoad) {
      fetchJobDetail(state.selectedJobId, false);
    }
  }
}

async function refreshDashboard(silent = true) {
  if (!state.connected || state.refreshInFlight) return;
  state.refreshInFlight = true;
  const epochAtReq = state.selectionEpoch;
  if (!silent) renderHeaderOnly();
  try {
    const res = await app.callServerTool({
      name: "codex_console",
      arguments: {
        limit: 80,
        ...(state.selectedJobId ? { job_id: state.selectedJobId } : {}),
      },
    });
    const data = parseToolPayload(res);
    if (res?.isError) {
      if (!silent) showToast(data?.error || "Failed to refresh Co console", "err");
    } else if (data) {
      ingestDashboardPayload(data, { fromToolResult: false, epochAtReq });
    }
  } catch (err) {
    if (!silent) showToast(`Refresh error: ${err.message || err}`, "err");
  } finally {
    state.refreshInFlight = false;
    if (!silent) renderHeaderOnly();
  }
}

async function fetchJobDetail(jobId, forceToast = false) {
  if (!state.connected || !jobId || state.detailLoadingId === jobId) return;
  state.detailLoadingId = jobId;
  renderInspectorOnly();
  try {
    const res = await app.callServerTool({
      name: "codex_job_detail",
      arguments: { job_id: jobId, tail_lines: 80 },
    });
    const data = parseToolPayload(res);
    if (res?.isError) {
      if (forceToast) showToast(data?.error || "Could not load job receipt", "err");
    } else if (data && data.job_id) {
      state.detailCache[data.job_id] = data;
    }
  } catch (err) {
    if (forceToast) showToast(`Detail load failed: ${err.message || err}`, "err");
  } finally {
    if (state.detailLoadingId === jobId) state.detailLoadingId = null;
    renderInspectorOnly();
  }
}

async function handleCancelJob(jobId) {
  if (!state.connected || !jobId) return;
  try {
    showToast(`Stopping ${jobId}...`, "info");
    const res = await app.callServerTool({
      name: "codex_cancel",
      arguments: { job_id: jobId },
    });
    const data = parseToolPayload(res);
    if (res?.isError) {
      showToast(data?.error || "Cancel failed", "err");
    } else {
      showToast(`Cancelled ${jobId}`, "ok");
      delete state.detailCache[jobId];
      await refreshDashboard(true);
    }
  } catch (err) {
    showToast(`Cancel error: ${err.message || err}`, "err");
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
      showToast(data?.error || "Failed to update defaults", "err");
    } else {
      if (data?.engine) {
        state.engine = { ...state.engine, ...data.engine };
      }
      showToast(
        `Defaults updated: ${state.engine.default_model} (${state.engine.default_effort})`,
        "ok"
      );
      renderApp();
    }
  } catch (err) {
    showToast(`Update failed: ${err.message || err}`, "err");
  }
}

async function handleLaunchTask(formValues) {
  if (!state.connected) return;
  try {
    let res;
    if (formValues.kind === "review") {
      const args = {
        cwd: formValues.cwd,
        scope: formValues.scope || "uncommitted",
        effort: formValues.effort,
        ephemeral: true,
        wait_seconds: 0,
      };
      if (formValues.scope === "base" && formValues.base_branch) {
        args.base_branch = formValues.base_branch;
      }
      if (formValues.prompt) {
        args.prompt = formValues.prompt;
      }
      res = await app.callServerTool({ name: "codex_review", arguments: args });
    } else {
      res = await app.callServerTool({
        name: "codex_run",
        arguments: {
          cwd: formValues.cwd || undefined,
          prompt: formValues.prompt,
          sandbox: "read-only",
          effort: formValues.effort,
          ephemeral: Boolean(formValues.ephemeral),
          wait_seconds: 0,
        },
      });
    }
    const data = parseToolPayload(res);
    if (res?.isError || data?.error) {
      showToast(data?.error || "Failed to launch Co task", "err");
      return;
    }
    state.launchModalOpen = false;
    renderModals();
    if (data?.job_id) {
      state.selectionEpoch += 1;
      state.selectedJobId = data.job_id;
      state.mobileInspectorOpen = true;
      showToast(`Launched ${data.job_id}`, "ok");
    }
    await refreshDashboard(true);
  } catch (err) {
    showToast(`Launch error: ${err.message || err}`, "err");
  }
}

async function handleAttachToPrompt(detail) {
  if (!detail || !state.hostCaps?.updateModelContext) return;
  const reportText = detail.output || "(Still running or no output yet)";
  const ctxMd = [
    `### Co [27] Audit / Reasoning Receipt`,
    `- **Job ID**: \`${detail.job_id}\``,
    `- **Mode / Status**: \`${detail.mode}\` (\`${detail.status}\`)`,
    `- **Model / Effort**: \`${detail.model || state.engine.default_model}\` (\`${detail.effort}\`)`,
    detail.thread_id ? `- **Thread ID**: \`${detail.thread_id}\` (Turn ${detail.turn_index})` : "",
    detail.cwd ? `- **Workspace**: \`${detail.cwd}\`` : "",
    "",
    reportText,
  ]
    .filter(Boolean)
    .join("\n");

  try {
    await app.updateModelContext({
      content: [{ type: "text", text: ctxMd }],
    });
    showToast("Attached Co report to your next chat prompt", "ok");
  } catch (err) {
    showToast(`Attach failed: ${err.message || err}`, "err");
  }
}

async function handleSendToGemini(detail) {
  if (!detail || !state.hostCaps?.message) return;
  try {
    if (state.hostCaps?.updateModelContext && detail.output) {
      await app.updateModelContext({
        content: [
          {
            type: "text",
            text: `Co Job ${detail.job_id} (${detail.mode}, ${detail.model}, effort=${detail.effort}):\n\n${detail.output}`,
          },
        ],
      });
    }
    const res = await app.sendMessage({
      role: "user",
      content: [
        {
          type: "text",
          text: `Verify the findings from Co job \`${detail.job_id}\` locally following the Proven-by-Run standard, drop any unverified speculation, and summarize actionable next steps.`,
        },
      ],
    });
    if (res?.isError) {
      showToast("Host declined message send", "err");
    } else {
      showToast("Sent verification request to Gemini", "ok");
    }
  } catch (err) {
    showToast(`Message error: ${err.message || err}`, "err");
  }
}

async function copyText(text, label = "Copied to clipboard") {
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

function getFilteredJobs() {
  const q = state.searchQuery.trim().toLowerCase();
  return state.jobs.filter((j) => {
    if (state.filterStatus === "active" && !isActiveStatus(j.status)) return false;
    if (state.filterStatus === "completed" && j.status !== "completed") return false;
    if (state.filterStatus === "review" && j.mode !== "review") return false;
    if (
      state.filterStatus === "failed" &&
      !["failed", "cancelled", "exited_unknown"].includes(j.status)
    ) {
      return false;
    }
    if (!q) return true;
    const hay = [
      j.job_id,
      j.mode,
      j.status,
      j.prompt_preview,
      j.cwd,
      j.model,
      j.effort,
      j.thread_id,
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return hay.includes(q);
  });
}

function buildHeaderHtml() {
  const activeCount = state.jobs.filter((j) => isActiveStatus(j.status)).length;
  const statusPill =
    activeCount > 0
      ? `<span class="live-pill live-pill-active"><span class="pulse-dot"></span>${activeCount} active</span>`
      : `<span class="live-pill"><span class="idle-dot"></span>Idle</span>`;

  const effortOptions = EFFORT_LEVELS.map(
    (ef) =>
      `<button type="button" class="seg-btn ${
        state.engine.default_effort === ef ? "seg-active" : ""
      }" data-set-effort="${ef}" title="Set default reasoning effort to ${ef}">${ef}</button>`
  ).join("");

  return `
    <div class="masthead-left">
      <div class="co-tile" aria-hidden="true">
        <span class="co-num">27</span>
        <span class="co-sym">Co</span>
        <span class="co-bar"></span>
      </div>
      <div class="brand-copy">
        <div class="brand-row">
          <h1 class="brand-title">Co</h1>
          ${statusPill}
          <span class="cli-ver">${escapeHtml(state.engine.codex_version || "codex-cli")}</span>
        </div>
        <p class="brand-sub">Independent Reasoning &amp; Proven-by-Run Audit Console</p>
      </div>
    </div>

    <div class="masthead-right">
      <div class="control-group" title="Live default reasoning effort (persisted in ui_prefs.json)">
        <span class="ctrl-label">Effort</span>
        <div class="seg-row">${effortOptions}</div>
      </div>

      <button type="button" class="model-chip" id="btn-edit-model" title="Click to change default Codex model">
        <span class="ctrl-label">Model</span>
        <code>${escapeHtml(state.engine.default_model || "default")}</code>
      </button>

      <button type="button" class="btn-ghost ${state.autoRefresh ? "btn-toggled" : ""}" id="btn-toggle-auto" title="Toggle automatic live polling">
        Auto
      </button>

      <button type="button" class="btn-ghost" id="btn-refresh" title="Refresh jobs &amp; threads">
        ${state.refreshInFlight ? "Syncing..." : "Refresh"}
      </button>

      <button type="button" class="btn-primary" id="btn-open-launch">
        + Dispatch Co
      </button>
    </div>
  `;
}

function buildKpiHtml() {
  const inv = state.inventory;
  const activeCount =
    inv && typeof inv.active_count === "number"
      ? inv.active_count
      : state.jobs.filter((j) => isActiveStatus(j.status)).length;
  const totalRetained =
    inv && typeof inv.total_retained_jobs === "number"
      ? inv.total_retained_jobs
      : state.jobs.length;
  const completedCount =
    inv && typeof inv.completed_count === "number"
      ? inv.completed_count
      : state.jobs.filter((j) => j.status === "completed").length;
  const reviewCount =
    inv && typeof inv.review_count === "number"
      ? inv.review_count
      : state.jobs.filter((j) => j.mode === "review").length;
  const highTurnThreads = state.threads.filter((t) => Number(t.turn_index || 1) >= 4).length;

  return `
    <div class="kpi-card">
      <div class="kpi-label">Active Processes</div>
      <div class="kpi-val">${activeCount} <span class="kpi-muted">/ ${state.engine.max_concurrent || 8} slots</span></div>
      <div class="kpi-foot">${activeCount > 0 ? "Streaming JSONL telemetry" : "Zero background CPU load"}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Retained Receipts</div>
      <div class="kpi-val">${totalRetained} <span class="kpi-muted">/ ${state.engine.max_jobs || 100} cap</span></div>
      <div class="kpi-foot">${completedCount} completed · ${reviewCount} isolated reviews</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Tracked Threads</div>
      <div class="kpi-val">${state.threads.length}</div>
      <div class="kpi-foot">${
        highTurnThreads > 0
          ? `<span class="warn-txt">${highTurnThreads} at &gt;=4 turns (start fresh run)</span>`
          : "All threads within &lt;=4 turn cap"
      }</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Guardrail Posture</div>
      <div class="kpi-val kpi-val-sm">read-only · ${escapeHtml(state.engine.default_effort)}</div>
      <div class="kpi-foot">Single-Writer Default · Builder != Referee</div>
    </div>
  `;
}

function buildLedgerHtml() {
  const filtered = getFilteredJobs();
  const filterButtons = [
    ["all", "All"],
    ["active", "Active"],
    ["completed", "Completed"],
    ["review", "Reviews"],
    ["failed", "Failed/Stopped"],
  ]
    .map(
      ([key, label]) =>
        `<button type="button" class="chip ${
          state.filterStatus === key ? "chip-active" : ""
        }" data-filter="${key}">${label}</button>`
    )
    .join("");

  let bodyHtml = "";
  if (state.leftTab === "runs") {
    if (filtered.length === 0) {
      bodyHtml = `
        <div class="empty-panel">
          <div class="empty-title">No matching Co runs</div>
          <div class="empty-desc">Dispatch a read-only code review or reasoning task via <strong>+ Dispatch Co</strong> or from your Gemini conversation.</div>
        </div>
      `;
    } else {
      bodyHtml = `<div class="run-list">${filtered
        .map((j) => {
          const selected = j.job_id === state.selectedJobId;
          const active = isActiveStatus(j.status);
          const modeLabel =
            j.mode === "reply"
              ? `REPLY #${j.turn_index || 2}`
              : String(j.mode || "run").toUpperCase();
          return `
            <div class="run-item ${selected ? "run-selected" : ""}" data-select-job="${escapeHtml(
            j.job_id
          )}">
              <div class="run-item-top">
                <div class="run-badges">
                  <span class="status-dot status-${escapeHtml(j.status || "unknown")}"></span>
                  <span class="badge badge-mode">${escapeHtml(modeLabel)}</span>
                  <span class="badge badge-effort">${escapeHtml(j.effort || "max")}</span>
                  ${j.ephemeral ? '<span class="badge badge-muted">ephemeral</span>' : ""}
                  ${j.worktree ? '<span class="badge badge-wt">worktree</span>' : ""}
                </div>
                <div class="run-time">
                  <span>${formatDuration(j.elapsed_seconds)}</span>
                  <span class="sep">·</span>
                  <span>${formatRelativeTime(j.started_at)}</span>
                </div>
              </div>
              <div class="run-preview">${escapeHtml(
                j.prompt_preview || j.job_id
              )}</div>
              <div class="run-item-foot">
                <span class="run-cwd" title="${escapeHtml(j.cwd || "")}">${escapeHtml(
            basename(j.cwd)
          )}</span>
                <code class="run-jid">${escapeHtml(j.job_id)}</code>
                ${
                  active
                    ? `<button type="button" class="btn-danger-xs" data-cancel-job="${escapeHtml(
                        j.job_id
                      )}">Stop</button>`
                    : ""
                }
              </div>
            </div>
          `;
        })
        .join("")}</div>`;
    }
  } else {
    if (state.threads.length === 0) {
      bodyHtml = `
        <div class="empty-panel">
          <div class="empty-title">No persistent threads yet</div>
          <div class="empty-desc">Non-ephemeral <code>codex_run</code> calls record their <code>thread_id</code> here for task-scoped follow-ups (&lt;= 4 turns).</div>
        </div>
      `;
    } else {
      bodyHtml = `<div class="run-list">${state.threads
        .map((t) => {
          const turns = Number(t.turn_index || 1);
          const overCap = turns >= 4;
          return `
            <div class="thread-card">
              <div class="run-item-top">
                <div class="run-badges">
                  <span class="badge ${overCap ? "badge-warn" : "badge-mode"}">Turn ${turns} / 4</span>
                  <span class="badge badge-effort">${escapeHtml(t.effort || "max")}</span>
                  ${t.active_job_id ? '<span class="badge badge-active">running</span>' : ""}
                </div>
                <span class="run-time">${formatRelativeTime(t.updated_at)}</span>
              </div>
              <div class="thread-id-row">
                <code>${escapeHtml(t.thread_id)}</code>
                <button type="button" class="btn-ghost btn-xs" data-copy-text="${escapeHtml(
                  t.thread_id
                )}">Copy ID</button>
              </div>
              <div class="run-item-foot">
                <span class="run-cwd" title="${escapeHtml(t.origin_cwd || "")}">${escapeHtml(
            basename(t.origin_cwd)
          )}</span>
                <span class="kpi-muted">${escapeHtml(t.model || state.engine.default_model)}</span>
                ${
                  t.last_job_id
                    ? `<button type="button" class="btn-ghost btn-xs" data-jump-job="${escapeHtml(
                        t.last_job_id
                      )}">Inspect Last Run</button>`
                    : ""
                }
              </div>
            </div>
          `;
        })
        .join("")}</div>`;
    }
  }

  return `
    <div class="panel-head">
      <div class="tab-bar">
        <button type="button" class="tab-btn ${
          state.leftTab === "runs" ? "tab-active" : ""
        }" data-left-tab="runs">Runs &amp; Audits <span class="tab-count">${
    state.jobs.length
  }</span></button>
        <button type="button" class="tab-btn ${
          state.leftTab === "threads" ? "tab-active" : ""
        }" data-left-tab="threads">Threads <span class="tab-count">${
    state.threads.length
  }</span></button>
      </div>
    </div>
    ${
      state.leftTab === "runs"
        ? `
      <div class="filter-bar">
        <input type="search" id="search-input" class="search-box" placeholder="Filter by prompt, repo, job_id, model..." value="${escapeHtml(
          state.searchQuery
        )}" />
        <div class="chip-row">${filterButtons}</div>
      </div>
    `
        : ""
    }
    <div class="ledger-scroll" id="ledger-scroll">${bodyHtml}</div>
  `;
}

function buildInspectorHtml() {
  if (!state.selectedJobId) {
    return `
      <div class="empty-panel empty-inspector">
        <div class="co-tile co-tile-lg" aria-hidden="true">
          <span class="co-num">27</span>
          <span class="co-sym">Co</span>
          <span class="co-bar"></span>
        </div>
        <div class="empty-title">Select or dispatch a Co run</div>
        <div class="empty-desc">Inspect full Markdown derivations, theorem audits, Proven-by-Run review receipts, live JSONL events, and token telemetry.</div>
      </div>
    `;
  }

  const summary = state.jobs.find((j) => j.job_id === state.selectedJobId) || {
    job_id: state.selectedJobId,
  };
  const detail = state.detailCache[state.selectedJobId] || summary;
  const active = isActiveStatus(detail.status);
  const loading = state.detailLoadingId === state.selectedJobId && !state.detailCache[state.selectedJobId];

  const canAttach = Boolean(state.hostCaps?.updateModelContext);
  const canMessage = Boolean(state.hostCaps?.message);

  let tabContent = "";
  if (loading) {
    tabContent = `<div class="empty-panel"><div class="empty-desc">Loading receipt ${escapeHtml(
      state.selectedJobId
    )}...</div></div>`;
  } else if (state.detailTab === "output") {
    if (active && !detail.output) {
      const recent = Array.isArray(detail.recent_activity) ? detail.recent_activity : [];
      tabContent = `
        <div class="running-banner">
          <span class="pulse-dot"></span>
          <div>
            <strong>Co is actively reasoning (${escapeHtml(
              detail.model || state.engine.default_model
            )} · ${escapeHtml(detail.effort || "max")})</strong>
            <div class="running-sub">${detail.event_count || 0} stream events · elapsed ${formatDuration(
        detail.elapsed_seconds
      )}</div>
          </div>
        </div>
        <div class="stream-box">
          <div class="stream-title">Live Reasoning &amp; Tool Stream</div>
          <pre class="mono-pre">${escapeHtml(
            recent.length ? recent.join("\n") : "Waiting for initial stream event..."
          )}</pre>
        </div>
      `;
    } else {
      tabContent = `
        ${
          detail.error_message
            ? `<div class="err-banner"><strong>Error:</strong> ${escapeHtml(
                detail.error_message
              )}</div>`
            : ""
        }
        ${
          detail.session_notice
            ? `<div class="notice-banner">${escapeHtml(detail.session_notice)}</div>`
            : ""
        }
        <div class="markdown-body">${renderSafeMarkdown(
          detail.output || detail.stderr_tail || ""
        )}</div>
      `;
    }
  } else if (state.detailTab === "prompt") {
    tabContent = `
      <div class="subbar">
        <span class="kpi-muted">Exact Context Brief delivered to Codex</span>
        <button type="button" class="btn-ghost btn-xs" id="btn-copy-prompt">Copy Prompt</button>
      </div>
      <pre class="mono-pre">${escapeHtml(
        detail.prompt || "(No prompt text recorded for native diff scope)"
      )}</pre>
    `;
  } else if (state.detailTab === "activity") {
    const recent = Array.isArray(detail.recent_activity) ? detail.recent_activity : [];
    tabContent = `
      <div class="subbar">
        <span class="kpi-muted">${detail.event_count || 0} JSONL events parsed</span>
        <button type="button" class="btn-ghost btn-xs" id="btn-refresh-detail">Reload Stream</button>
      </div>
      <pre class="mono-pre">${escapeHtml(
        recent.length ? recent.join("\n") : "(No events recorded)"
      )}</pre>
      ${
        detail.stderr_tail
          ? `<div class="stream-title" style="margin-top:14px;">stderr.log (tail)</div><pre class="mono-pre">${escapeHtml(
              detail.stderr_tail
            )}</pre>`
          : ""
      }
    `;
  } else if (state.detailTab === "receipt") {
    const usage = detail.usage || {};
    const gitCtx = detail.git_context || {};
    const artifacts = detail.artifacts || {};
    const rows = [
      ["Job ID", detail.job_id],
      ["Mode / Turn", `${detail.mode || "run"} (turn ${detail.turn_index || 1})`],
      ["Status / Exit Code", `${detail.status} (exit=${detail.exit_code ?? "n/a"})`],
      ["Model", detail.model || state.engine.default_model],
      ["Reasoning Effort", detail.effort || "max"],
      ["Sandbox", `${detail.sandbox || "read-only"}${detail.worktree ? " + worktree" : ""}`],
      ["Ephemeral", String(Boolean(detail.ephemeral))],
      ["Thread ID", detail.thread_id || "(none / ephemeral)"],
      ["Workspace (cwd)", detail.cwd || ""],
      ["Worktree Path", detail.worktree_path || ""],
      ["Git Repo / HEAD", gitCtx.repo_root ? `${gitCtx.repo_root} @ ${(gitCtx.head || "").slice(0, 10)}` : ""],
      ["Elapsed", formatDuration(detail.elapsed_seconds)],
      [
        "Token Usage",
        Object.keys(usage).length ? JSON.stringify(usage) : "(reported on completion)",
      ],
      ["Receipt Directory", artifacts.job_dir || ""],
      ["Output Markdown", artifacts.last_message || ""],
    ].filter(([, v]) => v !== "");

    tabContent = `
      <div class="kv-table">
        ${rows
          .map(
            ([k, v]) => `
            <div class="kv-row">
              <div class="kv-key">${escapeHtml(k)}</div>
              <div class="kv-val"><code>${escapeHtml(v)}</code></div>
            </div>`
          )
          .join("")}
      </div>
      ${
        artifacts.last_message
          ? `<div style="margin-top:12px;">
               <button type="button" class="btn-ghost btn-xs" data-open-file="${escapeHtml(
                 artifacts.last_message
               )}">Open Output File in Side Pane</button>
             </div>`
          : ""
      }
    `;
  }

  return `
    <div class="inspector-head">
      <div class="inspector-title-row">
        <button type="button" class="btn-ghost btn-xs mobile-back" id="btn-mobile-back">&larr; Runs</button>
        <span class="status-dot status-${escapeHtml(detail.status || "unknown")}"></span>
        <code class="inspector-jid">${escapeHtml(detail.job_id)}</code>
        <span class="badge badge-mode">${escapeHtml(
          String(detail.mode || "run").toUpperCase()
        )}</span>
        <span class="badge badge-effort">${escapeHtml(detail.effort || "max")}</span>
        <span class="kpi-muted">${escapeHtml(
          detail.model || state.engine.default_model
        )}</span>
      </div>

      <div class="inspector-actions">
        ${
          canAttach && detail.output
            ? '<button type="button" class="btn-ghost btn-xs" id="btn-attach-ctx" title="Attach report as a context pill to your next chat message">Attach to Prompt</button>'
            : ""
        }
        ${
          canMessage && detail.output
            ? '<button type="button" class="btn-ghost btn-xs" id="btn-verify-gemini" title="Ask Gemini in chat to verify findings locally">Verify in Chat</button>'
            : ""
        }
        ${
          detail.output
            ? '<button type="button" class="btn-ghost btn-xs" id="btn-copy-output">Copy Report</button>'
            : ""
        }
        ${
          active
            ? `<button type="button" class="btn-danger-sm" data-cancel-job="${escapeHtml(
                detail.job_id
              )}">Cancel Job</button>`
            : ""
        }
      </div>
    </div>

    <div class="tab-bar inspector-tabs">
      <button type="button" class="tab-btn ${
        state.detailTab === "output" ? "tab-active" : ""
      }" data-detail-tab="output">Report / Output</button>
      <button type="button" class="tab-btn ${
        state.detailTab === "prompt" ? "tab-active" : ""
      }" data-detail-tab="prompt">Prompt Brief</button>
      <button type="button" class="tab-btn ${
        state.detailTab === "activity" ? "tab-active" : ""
      }" data-detail-tab="activity">Live Stream</button>
      <button type="button" class="tab-btn ${
        state.detailTab === "receipt" ? "tab-active" : ""
      }" data-detail-tab="receipt">Receipt &amp; Tokens</button>
    </div>

    <div class="inspector-scroll" id="inspector-scroll">${tabContent}</div>
  `;
}

function buildModalsHtml() {
  let modals = "";
  if (state.launchModalOpen) {
    const defaultCwd =
      (state.jobs[0] && state.jobs[0].cwd) || "";
    modals += `
      <div class="modal-backdrop" id="modal-backdrop">
        <form class="modal-card" id="form-launch">
          <div class="modal-head">
            <h3>Dispatch Asynchronous Co Task</h3>
            <button type="button" class="btn-ghost btn-xs" id="btn-close-modal">Close</button>
          </div>
          <div class="form-grid">
            <label class="form-field">
              <span>Task Mode (Single-Writer Read-Only)</span>
              <select name="kind" id="launch-kind">
                <option value="review">Adversarial Code Review (codex_review · ephemeral)</option>
                <option value="run">Deep Reasoning / Falsification Audit (codex_run)</option>
              </select>
            </label>
            <label class="form-field">
              <span>Workspace Directory (Absolute Path)</span>
              <input type="text" name="cwd" placeholder="/path/to/git/repo" value="${escapeHtml(
                defaultCwd
              )}" required />
            </label>
            <div class="form-row-2">
              <label class="form-field">
                <span>Reasoning Effort</span>
                <select name="effort">
                  ${EFFORT_LEVELS.map(
                    (ef) =>
                      `<option value="${ef}" ${
                        ef === state.engine.default_effort ? "selected" : ""
                      }>${ef}${
                        ef === "max"
                          ? " (single-thread depth)"
                          : ef === "ultra"
                          ? " (multi-task delegation)"
                          : ""
                      }</option>`
                  ).join("")}
                </select>
              </label>
              <label class="form-field" id="field-review-scope">
                <span>Review Diff Scope</span>
                <select name="scope" id="launch-scope">
                  <option value="uncommitted">Uncommitted Git Changes</option>
                  <option value="base">Branch Diff vs main</option>
                  <option value="custom">Custom Prompt Scope</option>
                </select>
              </label>
            </div>
            <label class="form-field" id="field-base-branch" style="display:none;">
              <span>Base Branch</span>
              <input type="text" name="base_branch" value="main" />
            </label>
            <label class="form-field">
              <span>Context Brief / Review Focus (Optional for uncommitted diff, required for Run)</span>
              <textarea name="prompt" rows="5" placeholder="Distill the exact theorem, hypothesis, or Proven-by-Run focus for Co..."></textarea>
            </label>
          </div>
          <div class="modal-foot">
            <span class="kpi-muted">Launches in background (wait_seconds=0, sandbox=read-only)</span>
            <button type="submit" class="btn-primary">Launch in Background</button>
          </div>
        </form>
      </div>
    `;
  }

  if (state.modelModalOpen) {
    modals += `
      <div class="modal-backdrop" id="modal-backdrop">
        <form class="modal-card modal-sm" id="form-model">
          <div class="modal-head">
            <h3>Default Co Model</h3>
            <button type="button" class="btn-ghost btn-xs" id="btn-close-modal">Close</button>
          </div>
          <div class="form-grid">
            <label class="form-field">
              <span>Default Codex Model (persisted in ui_prefs.json; .env overrides if set)</span>
              <input type="text" name="default_model" value="${escapeHtml(
                state.engine.default_model || ""
              )}" placeholder="gpt-6.2-astra" required />
            </label>
          </div>
          <div class="modal-foot">
            <span class="kpi-muted">Applies to subsequent runs immediately</span>
            <button type="submit" class="btn-primary">Save Model</button>
          </div>
        </form>
      </div>
    `;
  }
  return modals;
}

function renderHeaderOnly() {
  const el = document.getElementById("masthead");
  if (el) el.innerHTML = buildHeaderHtml();
}

function renderInspectorOnly() {
  const el = document.getElementById("inspector-pane");
  if (el) el.innerHTML = buildInspectorHtml();
}

function renderModals() {
  const el = document.getElementById("modal-layer");
  if (el) el.innerHTML = buildModalsHtml();
}

function renderApp() {
  const root = document.getElementById("app-shell");
  if (!root) return;

  // Preserve active search focus & cursor when background polling updates
  const activeEl = document.activeElement;
  const wasSearching = activeEl && activeEl.id === "search-input";
  const selStart = wasSearching ? activeEl.selectionStart : null;
  const selEnd = wasSearching ? activeEl.selectionEnd : null;
  const ledgerScrollTop = document.getElementById("ledger-scroll")?.scrollTop ?? 0;
  const inspectorScrollTop = document.getElementById("inspector-scroll")?.scrollTop ?? 0;

  root.className = `shell ${state.mobileInspectorOpen ? "mobile-detail-open" : ""}`;
  document.getElementById("masthead").innerHTML = buildHeaderHtml();
  document.getElementById("kpi-strip").innerHTML = buildKpiHtml();
  document.getElementById("ledger-pane").innerHTML = buildLedgerHtml();
  document.getElementById("inspector-pane").innerHTML = buildInspectorHtml();
  // Never replace #modal-layer during background polling so open form drafts stay intact!

  const newLedger = document.getElementById("ledger-scroll");
  if (newLedger) newLedger.scrollTop = ledgerScrollTop;
  const newInsp = document.getElementById("inspector-scroll");
  if (newInsp) newInsp.scrollTop = inspectorScrollTop;

  if (wasSearching) {
    const input = document.getElementById("search-input");
    if (input) {
      input.focus();
      if (selStart !== null && selEnd !== null) {
        input.setSelectionRange(selStart, selEnd);
      }
    }
  }
}

function wireDelegatedEvents() {
  document.addEventListener("click", async (e) => {
    const target = e.target.closest("button, [data-select-job]");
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

    if (target.id === "btn-edit-model") {
      state.modelModalOpen = true;
      renderModals();
      return;
    }

    if (target.id === "btn-toggle-auto") {
      state.autoRefresh = !state.autoRefresh;
      renderHeaderOnly();
      showToast(`Auto-refresh ${state.autoRefresh ? "enabled" : "paused"}`, "info");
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
      state.mobileInspectorOpen = false;
      renderApp();
      return;
    }

    if (target.dataset.leftTab) {
      state.leftTab = target.dataset.leftTab;
      renderApp();
      return;
    }

    if (target.dataset.detailTab) {
      state.detailTab = target.dataset.detailTab;
      renderInspectorOnly();
      return;
    }

    if (target.dataset.filter) {
      state.filterStatus = target.dataset.filter;
      renderApp();
      return;
    }

    if (target.dataset.copyText) {
      await copyText(target.dataset.copyText, "Copied Thread ID");
      return;
    }

    if (target.dataset.jumpJob) {
      state.leftTab = "runs";
      state.selectionEpoch += 1;
      state.selectedJobId = target.dataset.jumpJob;
      state.mobileInspectorOpen = true;
      renderApp();
      await fetchJobDetail(state.selectedJobId, true);
      return;
    }

    if (target.id === "btn-copy-output") {
      const d = state.detailCache[state.selectedJobId];
      if (d?.output) await copyText(d.output, "Copied Markdown report");
      return;
    }

    if (target.id === "btn-copy-prompt") {
      const d = state.detailCache[state.selectedJobId];
      if (d?.prompt) await copyText(d.prompt, "Copied prompt brief");
      return;
    }

    if (target.id === "btn-refresh-detail") {
      if (state.selectedJobId) await fetchJobDetail(state.selectedJobId, true);
      return;
    }

    if (target.id === "btn-attach-ctx") {
      await handleAttachToPrompt(state.detailCache[state.selectedJobId]);
      return;
    }

    if (target.id === "btn-verify-gemini") {
      await handleSendToGemini(state.detailCache[state.selectedJobId]);
      return;
    }

    if (target.classList.contains("js-copy-code")) {
      const pre = target.closest(".md-code-block")?.querySelector("code");
      if (pre) await copyText(pre.textContent, "Copied code snippet");
      return;
    }

    if (target.dataset.openFile) {
      const uri = `file://${target.dataset.openFile}`;
      try {
        const res = await app.request(
          {
            method: "com.google.antigravity/toggle-aux-pane",
            params: { tabType: "fileView", uri },
          },
          McpUiOpenLinkResultSchema
        );
        if (res?.isError) {
          await copyText(target.dataset.openFile, "Copied file path (no side pane in global view)");
        }
      } catch (_) {
        await copyText(target.dataset.openFile, "Copied file path");
      }
      return;
    }

    if (target.dataset.selectJob) {
      const jid = target.dataset.selectJob;
      state.selectionEpoch += 1;
      state.selectedJobId = jid;
      state.mobileInspectorOpen = true;
      renderApp();
      await fetchJobDetail(jid, false);
    }
  });

  document.addEventListener("input", (e) => {
    if (e.target && e.target.id === "search-input") {
      state.searchQuery = e.target.value;
      renderApp();
    }
  });

  document.addEventListener("change", (e) => {
    if (e.target && (e.target.id === "launch-kind" || e.target.id === "launch-scope")) {
      const kindEl = document.getElementById("launch-kind");
      const scopeWrap = document.getElementById("field-review-scope");
      const scopeEl = document.getElementById("launch-scope");
      const baseWrap = document.getElementById("field-base-branch");
      if (kindEl && scopeWrap) {
        const isRev = kindEl.value === "review";
        scopeWrap.style.display = isRev ? "" : "none";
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
      const kind = String(fd.get("kind") || "review");
      const prompt = String(fd.get("prompt") || "").trim();
      if (kind === "run" && !prompt) {
        showToast("Prompt brief is required for a reasoning run", "err");
        return;
      }
      await handleLaunchTask({
        kind,
        cwd: String(fd.get("cwd") || "").trim(),
        effort: String(fd.get("effort") || state.engine.default_effort),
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
      state.modelModalOpen = false;
      renderModals();
      await handleSetDefaults({ default_model: model });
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

// Register handlers BEFORE connect() so initial notifications are never missed
let initialResultReceived = false;

app.ontoolinput = ({ arguments: args }) => {
  if (args && typeof args.job_id === "string" && args.job_id) {
    state.selectionEpoch += 1;
    state.selectedJobId = args.job_id;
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
  wireDelegatedEvents();
  renderApp();

  try {
    await app.connect();
    state.connected = true;
    state.hostCaps = app.getHostCapabilities() || {};
    applyThemeContext(app.getHostContext());
    renderApp();

    setTimeout(() => {
      if (!initialResultReceived) {
        refreshDashboard(true);
      }
    }, 350);

    // Adaptive non-overlapping polling loop
    let lastTick = Date.now();
    setInterval(() => {
      if (!state.autoRefresh || !state.connected || document.hidden) return;
      const hasActive = state.jobs.some((j) => isActiveStatus(j.status));
      const intervalMs = hasActive ? 2500 : 12000;
      if (Date.now() - lastTick >= intervalMs) {
        lastTick = Date.now();
        refreshDashboard(true);
      }
    }, 1000);
  } catch (err) {
    showToast(`Bridge handshake pending: ${err.message || err}`, "err");
  }
}

boot();
