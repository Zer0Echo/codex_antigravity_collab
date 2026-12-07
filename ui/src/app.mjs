import {
  App,
  McpUiOpenLinkResultSchema,
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";
import { Marked } from "marked";

const APP_VERSION = "2.0.1";
const EFFORT_CHOICES = [
  "max",
  "ultra",
  "xhigh",
  "high",
  "medium",
  "low",
  "minimal",
  "none",
];

function formatSpeedLabel(sp) {
  if (sp === "ultrafast") return "Ultrafast";
  if (sp === "fast") return "Fast";
  if (sp === "standard") return "Standard";
  return "";
}

const SECRET_KV_SUBSTRINGS = [
  "authorization",
  "cookie",
  "api-key",
  "api_key",
  "apikey",
  "token",
  "secret",
  "password",
  "passwd",
  "private-key",
  "private_key",
];

function isForbiddenSecretKvKey(key) {
  const kl = String(key || "").trim().toLowerCase();
  if (["key", "auth", "sig", "signature", "credential", "credentials"].includes(kl)) {
    return true;
  }
  return SECRET_KV_SUBSTRINGS.some((sub) => kl.includes(sub));
}

function kvMapToLines(obj, sep = ": ") {
  if (!obj || typeof obj !== "object") return "";
  return Object.entries(obj)
    .filter(([k]) => !isForbiddenSecretKvKey(k))
    .map(([k, v]) => `${k}${sep}${v}`)
    .join("\n");
}

function parseLinesToKvMap(text, sepChar, { rejectSecrets = true } = {}) {
  const out = {};
  const lines = String(text || "")
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);
  for (const ln of lines) {
    const idx = ln.indexOf(sepChar);
    if (idx <= 0) {
      throw new Error(`Invalid format "${ln}" (expected key${sepChar}value)`);
    }
    const k = ln.slice(0, idx).trim();
    const v = ln.slice(idx + 1).trim();
    if (k) {
      if (rejectSecrets && isForbiddenSecretKvKey(k)) {
        throw new Error(`Do not place secret/credential field "${k}" here; use the private API Key field instead`);
      }
      out[k] = v;
    }
  }
  return out;
}

const state = {
  connected: false,
  hostCaps: {},
  activeView: "sessions", // "sessions" | "settings"
  engine: {
    codex_version: "",
    active_provider: "codex_login",
    active_provider_label: "Codex Login",
    supports_fast_tier: true,
    auth_ready: true,
    default_model: "gpt-6.2-astra",
    default_effort: "max",
    default_speed: "inherit",
    codex_config_speed: "standard",
    effective_speed: "standard",
    max_jobs: 100,
  },
  settings: {
    active_provider: "codex_login",
    provider_order: [
      "codex_login",
      "deepseek",
      "openrouter",
      "openai_api",
      "ollama",
      "lmstudio",
      "custom",
    ],
    providers: {},
    default_speed: "inherit",
    codex_config_speed: "standard",
    max_jobs: 100,
    custom_codex_bin: "",
  },
  editingProviderId: "codex_login",
  settingsLoaded: false,
  settingsDirty: false,
  settingsDraftSeq: 0,
  settingsDraft: null,
  settingsAdvancedOpen: false,
  settingsTomlOpen: false,
  testingConnection: false,
  savingSettings: false,
  testResult: null, // { ok, message, detail }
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
  // Handle /abs/path.py:123, /abs/Makefile:40, /abs/app.mjs:12:4, or /abs/path.py#L123
  const hashIdx = withoutScheme.indexOf("#");
  const preHash = hashIdx >= 0 ? withoutScheme.slice(0, hashIdx) : withoutScheme;
  const lineMatch = preHash.match(/^(\/[^:]+):(\d+(?:-\d+)?(?::\d+)?)$/);
  if (lineMatch) {
    return { cleanPath: lineMatch[1], lineSuffix: `:${lineMatch[2]}` };
  }
  const hashLine = hashIdx >= 0 ? withoutScheme.slice(hashIdx + 1) : "";
  return {
    cleanPath: preHash,
    lineSuffix: hashLine ? `#${hashLine}` : "",
  };
}

// ---------------------------------------------------------------------------
// Lightweight Zero-Dependency LaTeX Math & GFM <details> Extensions for Marked
// ---------------------------------------------------------------------------

const TEX_SYMBOLS = {
  alpha: "α", beta: "β", gamma: "γ", delta: "δ", epsilon: "ϵ", varepsilon: "ε",
  zeta: "ζ", eta: "η", theta: "θ", vartheta: "ϑ", iota: "ι", kappa: "κ",
  lambda: "λ", mu: "μ", nu: "ν", xi: "ξ", pi: "π", rho: "ρ", varrho: "ϱ",
  sigma: "σ", varsigma: "ς", tau: "τ", upsilon: "υ", phi: "ϕ", varphi: "φ",
  chi: "χ", psi: "ψ", omega: "ω",
  Gamma: "Γ", Delta: "Δ", Theta: "Θ", Lambda: "Λ", Xi: "Ξ", Pi: "Π",
  Sigma: "Σ", Upsilon: "Υ", Phi: "Φ", Psi: "Ψ", Omega: "Ω",
  le: "≤", leq: "≤", ge: "≥", geq: "≥", ne: "≠", neq: "≠",
  approx: "≈", equiv: "≡", sim: "∼", simeq: "≃", cong: "≅", propto: "∝",
  ll: "≪", gg: "≫", prec: "≺", preceq: "≼", succ: "≻", succeq: "≽",
  in: "∈", notin: "∉", ni: "∋",
  subset: "⊂", subseteq: "⊆", nsubseteq: "⊈", supset: "⊃", supseteq: "⊇",
  setminus: "∖", cup: "∪", cap: "∩", sqcup: "⊔", sqcap: "⊓",
  oplus: "⊕", ominus: "⊖", otimes: "⊗", odot: "⊙",
  emptyset: "∅", varnothing: "∅",
  forall: "∀", exists: "∃", nexists: "∄", neg: "¬", lnot: "¬",
  land: "∧", wedge: "∧", lor: "∨", vee: "∨", top: "⊤", bot: "⊥",
  models: "⊨", vdash: "⊢", dashv: "⊣",
  to: "→", rightarrow: "→", leftarrow: "←", gets: "←", leftrightarrow: "↔",
  Rightarrow: "⇒", implies: "⟹", Leftarrow: "⇐", impliedby: "⟸",
  Leftrightarrow: "⇔", iff: "⟺", mapsto: "↦", longmapsto: "⟼",
  uparrow: "↑", downarrow: "↓", nearrow: "↗", searrow: "↘",
  times: "×", cdot: "·", ast: "∗", star: "⋆", circ: "∘", bullet: "•",
  pm: "±", mp: "∓", div: "÷",
  sum: "∑", prod: "∏", coprod: "∐", int: "∫", oint: "∮",
  bigcup: "⋃", bigcap: "⋂", bigoplus: "⨁", bigotimes: "⊗",
  dots: "…", ldots: "…", cdots: "⋯", vdots: "⋮", ddots: "⋱",
  infty: "∞", partial: "∂", nabla: "∇", ell: "ℓ", hbar: "ℏ", aleph: "ℵ",
  mid: "∣", nmid: "∤", parallel: "∥", perp: "⊥", angle: "∠", triangle: "△",
  triangleq: "≜", coloneqq: "≔", eqqcolon: "≕",
  langle: "⟨", rangle: "⟩", lceil: "⌈", rceil: "⌉", lfloor: "⌊", rfloor: "⌋",
  checkmark: "✓", dagger: "†", ddagger: "‡",
};

const TEX_OPERATORS = new Set([
  "min", "max", "sup", "inf", "lim", "limsup", "liminf", "arg", "argmin", "argmax",
  "det", "dim", "ker", "hom", "deg", "Pr", "log", "ln", "lg", "exp",
  "sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan",
  "sinh", "cosh", "tanh", "rank", "tr", "diag", "Var", "Cov", "KL", "sign",
]);

const TEX_BB_MAP = {
  R: "ℝ", N: "ℕ", Z: "ℤ", Q: "ℚ", C: "ℂ", E: "𝔼", P: "ℙ", I: "𝕀", F: "𝔽", "1": "𝟙",
};

const TEX_SIZING_IGNORE = new Set([
  "left", "right", "middle", "big", "Big", "bigg", "Bigg",
  "bigl", "bigr", "Bigl", "Bigr", "biggl", "biggr", "Biggl", "Biggr",
  "limits", "nolimits", "displaystyle", "textstyle", "scriptstyle",
]);

function readTexBraceGroup(src, idx) {
  let i = idx;
  while (i < src.length && (src[i] === " " || src[i] === "\t")) i += 1;
  if (i >= src.length || src[i] !== "{") return null;
  let depth = 1;
  let cur = i + 1;
  while (cur < src.length && depth > 0) {
    if (src[cur] === "\\") {
      cur += 2;
      continue;
    }
    if (src[cur] === "{") depth += 1;
    else if (src[cur] === "}") depth -= 1;
    cur += 1;
  }
  return { content: src.slice(i + 1, Math.max(i + 1, cur - 1)), nextIdx: cur };
}

function readTexAtom(src, idx) {
  let i = idx;
  while (i < src.length && (src[i] === " " || src[i] === "\t")) i += 1;
  if (i >= src.length) return { content: "", nextIdx: i };
  if (src[i] === "{") {
    const grp = readTexBraceGroup(src, i);
    if (grp) return grp;
  }
  if (src[i] === "\\") {
    const m = src.slice(i + 1).match(/^([A-Za-z]+|.)/);
    if (m) {
      const end = i + 1 + m[1].length;
      return { content: src.slice(i, end), nextIdx: end };
    }
  }
  return { content: src[i], nextIdx: i + 1 };
}

function formatTexSegment(src, isBlock = false, depth = 0) {
  if (!src || depth > 8) return escapeHtml(src || "");
  let out = "";
  let i = 0;
  while (i < src.length) {
    const ch = src[i];
    if (ch === "\\") {
      const next = src[i + 1];
      if (next === undefined) {
        out += "\\";
        i += 1;
        continue;
      }
      if ("{}%_#$&".includes(next)) {
        out += escapeHtml(next);
        i += 2;
        continue;
      }
      if (next === "|") {
        out += "‖";
        i += 2;
        continue;
      }
      if (next === "\\") {
        out += isBlock ? "<br />" : " ";
        i += 2;
        continue;
      }
      if (next === " " || next === "\n" || next === "\t") {
        out += " ";
        i += 2;
        continue;
      }
      if (next === ",") {
        out += "&thinsp;";
        i += 2;
        continue;
      }
      if (next === ";" || next === ":") {
        out += "&ensp;";
        i += 2;
        continue;
      }
      if (next === "!") {
        i += 2;
        continue;
      }
      const cmdMatch = src.slice(i + 1).match(/^[A-Za-z]+/);
      if (cmdMatch) {
        const cmd = cmdMatch[0];
        let afterCmd = i + 1 + cmd.length;
        if (TEX_SIZING_IGNORE.has(cmd)) {
          if ((cmd === "left" || cmd === "right" || cmd === "middle") && src[afterCmd] === ".") {
            afterCmd += 1;
          }
          i = afterCmd;
          continue;
        }
        if (cmd === "quad") {
          out += "&emsp;";
          i = afterCmd;
          continue;
        }
        if (cmd === "qquad") {
          out += "&emsp;&emsp;";
          i = afterCmd;
          continue;
        }
        if (cmd === "text" || cmd === "textrm" || cmd === "textup" || cmd === "mtext") {
          const grp = readTexBraceGroup(src, afterCmd);
          if (grp) {
            out += `<span class="math-text">${escapeHtml(grp.content)}</span>`;
            i = grp.nextIdx;
            continue;
          }
        }
        if (cmd === "texttt" || cmd === "mathtt") {
          const grp = readTexBraceGroup(src, afterCmd);
          if (grp) {
            out += `<code>${escapeHtml(grp.content)}</code>`;
            i = grp.nextIdx;
            continue;
          }
        }
        if (cmd === "mathrm" || cmd === "operatorname") {
          const grp = readTexBraceGroup(src, afterCmd);
          if (grp) {
            out += `<span class="math-rm">${formatTexSegment(grp.content, false, depth + 1)}</span>`;
            i = grp.nextIdx;
            continue;
          }
        }
        if (cmd === "mathbf" || cmd === "boldsymbol" || cmd === "bm") {
          const grp = readTexBraceGroup(src, afterCmd);
          if (grp) {
            out += `<strong>${formatTexSegment(grp.content, false, depth + 1)}</strong>`;
            i = grp.nextIdx;
            continue;
          }
        }
        if (cmd === "mathit") {
          const grp = readTexBraceGroup(src, afterCmd);
          if (grp) {
            out += `<i>${formatTexSegment(grp.content, false, depth + 1)}</i>`;
            i = grp.nextIdx;
            continue;
          }
        }
        if (cmd === "mathcal") {
          const grp = readTexBraceGroup(src, afterCmd);
          if (grp) {
            out += `<span class="math-cal">${escapeHtml(grp.content)}</span>`;
            i = grp.nextIdx;
            continue;
          }
        }
        if (cmd === "mathbb") {
          const grp = readTexBraceGroup(src, afterCmd);
          if (grp) {
            const mapped = grp.content
              .trim()
              .split("")
              .map((c) => TEX_BB_MAP[c] || escapeHtml(c))
              .join("");
            out += `<span class="math-bb">${mapped}</span>`;
            i = grp.nextIdx;
            continue;
          }
        }
        if (cmd === "hat" || cmd === "tilde" || cmd === "bar" || cmd === "overline" || cmd === "vec" || cmd === "dot") {
          const grp = readTexAtom(src, afterCmd);
          const comb =
            cmd === "hat" ? "\u0302" : cmd === "tilde" ? "\u0303" : cmd === "vec" ? "\u20D7" : cmd === "dot" ? "\u0307" : "\u0304";
          const inner = formatTexSegment(grp.content, false, depth + 1);
          out += cmd === "overline" ? `<span class="math-overline">${inner}</span>` : `${inner}${comb}`;
          i = grp.nextIdx;
          continue;
        }
        if (cmd === "frac" || cmd === "dfrac" || cmd === "tfrac") {
          const num = readTexBraceGroup(src, afterCmd);
          if (num) {
            const den = readTexBraceGroup(src, num.nextIdx);
            if (den) {
              out += `<span class="math-frac"><span class="math-num">${formatTexSegment(
                num.content,
                false,
                depth + 1
              )}</span><span class="math-den">${formatTexSegment(den.content, false, depth + 1)}</span></span>`;
              i = den.nextIdx;
              continue;
            }
          }
        }
        if (cmd === "sqrt") {
          const rad = readTexAtom(src, afterCmd);
          out += `√<span class="math-rad">${formatTexSegment(rad.content, false, depth + 1)}</span>`;
          i = rad.nextIdx;
          continue;
        }
        if (TEX_SYMBOLS[cmd]) {
          out += TEX_SYMBOLS[cmd];
          if (src[afterCmd] === " " && /[A-Za-z]/.test(src[afterCmd + 1] || "")) {
            afterCmd += 1;
          }
          i = afterCmd;
          continue;
        }
        if (TEX_OPERATORS.has(cmd)) {
          out += `<span class="math-op">${escapeHtml(cmd)}</span>`;
          i = afterCmd;
          continue;
        }
        out += `<span class="math-rm">${escapeHtml("\\" + cmd)}</span>`;
        i = afterCmd;
        continue;
      }
      out += escapeHtml(next);
      i += 2;
      continue;
    }

    if (ch === "{") {
      const grp = readTexBraceGroup(src, i);
      if (grp) {
        out += formatTexSegment(grp.content, isBlock, depth + 1);
        i = grp.nextIdx;
        continue;
      }
    }

    if (ch === "_" || ch === "^") {
      const tag = ch === "_" ? "sub" : "sup";
      const atom = readTexAtom(src, i + 1);
      out += `<${tag}>${formatTexSegment(atom.content, false, depth + 1)}</${tag}>`;
      i = atom.nextIdx;
      continue;
    }

    if (ch === "'") {
      out += "′";
      i += 1;
      continue;
    }

    if (/[A-Za-z]/.test(ch)) {
      out += `<i>${ch}</i>`;
      i += 1;
      continue;
    }

    if (ch === "-") {
      out += "−";
      i += 1;
      continue;
    }

    out += escapeHtml(ch);
    i += 1;
  }
  return out;
}

function renderReadableTex(rawTex, isBlock = false) {
  const clean = String(rawTex || "").trim();
  if (!clean) return "";
  if (/\\begin\{/.test(clean)) {
    return isBlock
      ? `<div class="math-block math-env" title="LaTeX"><pre><code>${escapeHtml(clean)}</code></pre></div>`
      : `<code class="inline-code">${escapeHtml(clean)}</code>`;
  }
  const html = formatTexSegment(clean, isBlock, 0);
  return isBlock
    ? `<div class="math-block" title="${escapeHtml(clean)}">${html}</div>`
    : `<span class="math-inline" title="${escapeHtml(clean)}">${html}</span>`;
}

function scanDetailsBlock(src) {
  const openMatch = src.match(/^[ \t]{0,3}<details(\s+[^>\n]*)?>/i);
  if (!openMatch) return null;
  const attrStr = openMatch[1] || "";
  const isOpen = /(?:^|\s)open(?:\s|=|$)/i.test(attrStr);
  const openTagLen = openMatch[0].length;

  let depth = 1;
  let inFence = false;
  let fenceChar = "";
  let fenceLen = 0;
  let cursor = openTagLen;
  let isFullLine = false;

  while (cursor < src.length) {
    const nlIdx = src.indexOf("\n", cursor);
    const lineEnd = nlIdx >= 0 ? nlIdx : src.length;
    const lineText = src.slice(cursor, lineEnd);

    if (isFullLine) {
      const trimmed = lineText.replace(/^[ \t]{0,3}/, "");
      if (!inFence) {
        const fm = trimmed.match(/^(`{3,}|~{3,})/);
        if (fm && !(fm[1][0] === "`" && trimmed.slice(fm[1].length).includes("`"))) {
          inFence = true;
          fenceChar = fm[1][0];
          fenceLen = fm[1].length;
          cursor = nlIdx >= 0 ? nlIdx + 1 : src.length;
          continue;
        }
      } else {
        const closeRe = new RegExp(`^${fenceChar}{${fenceLen},}[ \\t]*\\r?$`);
        if (closeRe.test(trimmed)) {
          inFence = false;
          cursor = nlIdx >= 0 ? nlIdx + 1 : src.length;
          continue;
        }
      }
    }

    if (!inFence) {
      const masked = lineText.replace(/`+[^`]*`+/g, (m) => " ".repeat(m.length));
      const tagRe = /<\/?details(?:\s[^>]*)?>/gi;
      let m;
      while ((m = tagRe.exec(masked)) !== null) {
        if (m[0].startsWith("</")) depth -= 1;
        else depth += 1;
        if (depth === 0) {
          const innerEnd = cursor + m.index;
          let rawEnd = cursor + m.index + m[0].length;
          const eolMatch = src.slice(rawEnd).match(/^[ \t]*\r?\n/);
          if (eolMatch) rawEnd += eolMatch[0].length;
          return {
            raw: src.slice(0, rawEnd),
            inner: src.slice(openTagLen, innerEnd),
            isOpen,
          };
        }
      }
    }

    cursor = nlIdx >= 0 ? nlIdx + 1 : src.length;
    isFullLine = true;
  }

  // Unclosed <details> (e.g. live streaming or truncated output) -> auto-close cleanly
  return {
    raw: src,
    inner: src.slice(openTagLen),
    isOpen,
  };
}

let _mdDetailsRecursion = 0;

// Configure XSS-safe GFM Markdown parser with <details> & LaTeX math support
const mdParser = new Marked({
  gfm: true,
  breaks: false,
});

mdParser.use({
  extensions: [
    {
      name: "detailsBlock",
      level: "block",
      start(src) {
        const m = src.match(/(?:^|\n)[ \t]{0,3}<details(?:\s|>)/i);
        return m ? (m.index === 0 ? 0 : m.index + 1) : undefined;
      },
      tokenizer(src) {
        const scanned = scanDetailsBlock(src);
        if (!scanned) return undefined;
        const sumMatch = scanned.inner.match(/^\s*<summary(?:\s[^>]*)?>([\s\S]*?)<\/summary\s*>/i);
        const summaryText = sumMatch ? sumMatch[1].trim() : "Details";
        const bodyText = (sumMatch ? scanned.inner.slice(sumMatch[0].length) : scanned.inner).trim();
        return {
          type: "detailsBlock",
          raw: scanned.raw,
          isOpen: scanned.isOpen,
          summaryText,
          bodyText,
        };
      },
      renderer(token) {
        const sumHtml = token.summaryText ? mdParser.parseInline(token.summaryText) : "Details";
        let bodyHtml = "";
        if (token.bodyText) {
          if (_mdDetailsRecursion < 6) {
            _mdDetailsRecursion += 1;
            try {
              bodyHtml = mdParser.parse(token.bodyText);
            } finally {
              _mdDetailsRecursion -= 1;
            }
          } else {
            bodyHtml = `<pre>${escapeHtml(token.bodyText)}</pre>`;
          }
        }
        return `<details class="md-details"${
          token.isOpen ? " open" : ""
        }><summary class="md-summary">${sumHtml}</summary>${
          bodyHtml ? `<div class="md-details-body">${bodyHtml}</div>` : ""
        }</details>`;
      },
    },
    {
      name: "mathBlock",
      level: "block",
      start(src) {
        const m = src.match(/(?:^|\n)[ \t]{0,3}(?:\$\$|\\\[)/);
        return m ? (m.index === 0 ? 0 : m.index + 1) : undefined;
      },
      tokenizer(src) {
        const mBracket = src.match(/^[ \t]{0,3}\\\[([\s\S]+?)\\\][ \t]*(?:\r?\n|$)/);
        if (mBracket) {
          return { type: "mathBlock", raw: mBracket[0], tex: mBracket[1] };
        }
        const mDollar = src.match(/^[ \t]{0,3}\$\$\s*([\s\S]+?)\s*\$\$[ \t]*(?:\r?\n|$)/);
        if (mDollar) {
          return { type: "mathBlock", raw: mDollar[0], tex: mDollar[1] };
        }
        return undefined;
      },
      renderer(token) {
        return renderReadableTex(token.tex, true);
      },
    },
    {
      name: "mathInline",
      level: "inline",
      start(src) {
        const idxParen = src.indexOf("\\(");
        const idxDollar = src.indexOf("$");
        if (idxParen < 0) return idxDollar >= 0 ? idxDollar : undefined;
        if (idxDollar < 0) return idxParen;
        return Math.min(idxParen, idxDollar);
      },
      tokenizer(src) {
        const mParen = src.match(/^\\\(([\s\S]+?)\\\)/);
        if (mParen) {
          return { type: "mathInline", raw: mParen[0], tex: mParen[1] };
        }
        const mDouble = src.match(/^\$\$([^\n$]+?)\$\$/);
        if (mDouble) {
          return { type: "mathInline", raw: mDouble[0], tex: mDouble[1] };
        }
        const mSingle = src.match(/^\$(?![\s0-9$])([^\n$`]+?)(?<![\s\\])\$(?![0-9A-Za-z$])/);
        if (mSingle) {
          const inner = mSingle[1];
          if (/^[A-Za-z]$/.test(inner) || /[\\_^={}<>]/.test(inner)) {
            return { type: "mathInline", raw: mSingle[0], tex: inner };
          }
        }
        return undefined;
      },
      renderer(token) {
        return renderReadableTex(token.tex, false);
      },
    },
  ],
  renderer: {
    // Allow inert <br /> line breaks (common in GFM tables) and HTML comments; escape all untrusted HTML tags
    html(token) {
      const raw = typeof token === "string" ? token : token.text || "";
      const trimmed = raw.trim();
      if (/^<br\s*\/?>$/i.test(trimmed)) return "<br />";
      if (/^<!--[\s\S]*?-->$/.test(trimmed)) return "";
      return escapeHtml(raw);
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
  let refreshSettingsView = false;
  if (payload.settings && typeof payload.settings === "object") {
    const firstSettingsArrival = !state.settingsLoaded;
    state.settingsLoaded = true;
    state.settings = { ...state.settings, ...payload.settings };
    if (!state.settingsDraft || (firstSettingsArrival && !state.settingsDirty)) {
      loadDraftForProvider(state.settings.active_provider || "codex_login");
      refreshSettingsView = state.activeView === "settings";
    }
  }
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
  if (refreshSettingsView) renderSettings();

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
      if (data?.settings) {
        state.settings = { ...state.settings, ...data.settings };
        if (state.settingsDraft) {
          if (
            updates.default_effort &&
            state.settingsDraft.provider_id === state.settings.active_provider
          ) {
            state.settingsDraft.effort = updates.default_effort;
          }
          if (updates.default_speed) {
            state.settingsDraft.default_speed = updates.default_speed;
          }
        }
      }
      const speedNote = formatSpeedLabel(state.engine.effective_speed) || "Standard";
      showToast(
        `Defaults: ${state.engine.default_model} · ${state.engine.default_effort} · ${speedNote}`,
        "ok"
      );
      renderTopbar();
      if (state.activeView === "settings") renderSettings();
    }
  } catch (err) {
    showToast(`Save error: ${err.message || err}`, "err");
  }
}

function loadDraftForProvider(providerId) {
  const pid = providerId || state.settings.active_provider || "codex_login";
  const prof = (state.settings.providers && state.settings.providers[pid]) || {};
  state.editingProviderId = pid;
  state.settingsDirty = false;
  state.settingsDraftSeq += 1;
  state.testResult = null;
  state.settingsDraft = {
    provider_id: pid,
    name: prof.name || prof.label || pid,
    base_url: prof.base_url || "",
    model: prof.model || "",
    effort: prof.effort || "high",
    requires_auth: Boolean(prof.requires_auth),
    api_key: "",
    headers_text: kvMapToLines(prof.http_headers, ": "),
    qparams_text: kvMapToLines(prof.query_params, "="),
    default_speed: state.settings.default_speed || "inherit",
    max_jobs: state.settings.max_jobs || 100,
    codex_bin: state.settings.custom_codex_bin || "",
  };
  if (
    (prof.http_headers && Object.keys(prof.http_headers).length > 0) ||
    (prof.query_params && Object.keys(prof.query_params).length > 0)
  ) {
    state.settingsAdvancedOpen = true;
  }
}

function syncSettingsDraftFromDom() {
  const form = document.getElementById("form-provider-settings");
  if (!form || !state.settingsDraft) return;
  const val = (sel) => {
    const el = form.querySelector(sel);
    return el ? el.value : undefined;
  };
  const nameV = val('[name="name"]');
  if (nameV !== undefined) state.settingsDraft.name = nameV;
  const urlV = val('[name="base_url"]');
  if (urlV !== undefined) state.settingsDraft.base_url = urlV;
  const modV = val('[name="model"]');
  if (modV !== undefined) state.settingsDraft.model = modV;
  const effV = val('[name="effort"]');
  if (effV !== undefined) state.settingsDraft.effort = effV;
  const keyV = val('[name="api_key"]');
  if (keyV !== undefined) state.settingsDraft.api_key = keyV;
  const reqEl = form.querySelector('[name="requires_auth"]');
  if (reqEl) state.settingsDraft.requires_auth = Boolean(reqEl.checked);
  const hdrV = val('[name="headers_text"]');
  if (hdrV !== undefined) state.settingsDraft.headers_text = hdrV;
  const qpV = val('[name="qparams_text"]');
  if (qpV !== undefined) state.settingsDraft.qparams_text = qpV;
  const spV = val('[name="default_speed"]');
  if (spV !== undefined) state.settingsDraft.default_speed = spV;
  const mjV = val('[name="max_jobs"]');
  if (mjV !== undefined) state.settingsDraft.max_jobs = mjV;
  const cbV = val('[name="codex_bin"]');
  if (cbV !== undefined) state.settingsDraft.codex_bin = cbV;
}

async function handleSaveProviderSettings({ setActive = true } = {}) {
  if (!state.connected || state.savingSettings) return;
  syncSettingsDraftFromDom();
  const d = state.settingsDraft;
  if (!d) return;
  const reqPid = d.provider_id;
  const reqSeq = state.settingsDraftSeq;

  let httpHeaders = {};
  let queryParams = {};
  try {
    httpHeaders = parseLinesToKvMap(d.headers_text, ":");
    queryParams = parseLinesToKvMap(d.qparams_text, "=");
  } catch (parseErr) {
    showToast(parseErr.message || String(parseErr), "err");
    return;
  }

  state.savingSettings = true;
  renderSettings();
  try {
    const args = {
      provider_id: reqPid,
      set_active: Boolean(setActive),
      name: d.name.trim(),
      model: d.model.trim(),
      effort: d.effort,
      requires_auth: Boolean(d.requires_auth),
      http_headers: httpHeaders,
      query_params: queryParams,
      default_speed: d.default_speed,
      max_jobs: Math.max(1, Math.min(100000, Number(d.max_jobs) || 100)),
      codex_bin: d.codex_bin.trim(),
    };
    if (reqPid !== "codex_login") {
      args.base_url = d.base_url.trim();
    }
    if (reqPid !== "codex_login" && d.api_key && d.api_key.trim()) {
      args.api_key = d.api_key.trim();
    }

    const res = await app.callServerTool({
      name: "codex_save_provider",
      arguments: args,
    });
    const data = parseToolPayload(res);
    if (res?.isError || data?.error) {
      showToast(data?.error || "Could not save settings", "err");
    } else {
      if (data?.engine) state.engine = { ...state.engine, ...data.engine };
      if (data?.settings) state.settings = { ...state.settings, ...data.settings };
      if (state.editingProviderId === reqPid && state.settingsDraftSeq === reqSeq) {
        loadDraftForProvider(reqPid);
      }
      showToast(
        setActive
          ? `Active provider: ${state.engine.active_provider_label} · ${state.engine.default_model}`
          : "Saved provider settings",
        "ok"
      );
      renderTopbar();
    }
  } catch (err) {
    showToast(`Save error: ${err.message || err}`, "err");
  } finally {
    state.savingSettings = false;
    renderSettings();
  }
}

async function handleClearSavedApiKey() {
  if (!state.connected || state.savingSettings) return;
  syncSettingsDraftFromDom();
  const reqPid = state.editingProviderId;
  if (!reqPid || reqPid === "codex_login") return;

  state.savingSettings = true;
  renderSettings();
  try {
    const res = await app.callServerTool({
      name: "codex_save_provider",
      arguments: {
        provider_id: reqPid,
        set_active: false,
        clear_api_key: true,
      },
    });
    const data = parseToolPayload(res);
    if (res?.isError || data?.error) {
      showToast(data?.error || "Could not clear saved API key", "err");
    } else {
      if (data?.engine) state.engine = { ...state.engine, ...data.engine };
      if (data?.settings) state.settings = { ...state.settings, ...data.settings };
      state.testResult = null;
      showToast("Cleared saved API key", "ok");
      renderTopbar();
    }
  } catch (err) {
    showToast(`Clear error: ${err.message || err}`, "err");
  } finally {
    state.savingSettings = false;
    renderSettings();
  }
}

async function handleTestProviderConnection() {
  if (!state.connected || state.testingConnection) return;
  syncSettingsDraftFromDom();
  const d = state.settingsDraft;
  if (!d) return;
  const reqPid = d.provider_id;
  const reqSeq = state.settingsDraftSeq;

  let httpHeaders = {};
  let queryParams = {};
  try {
    httpHeaders = parseLinesToKvMap(d.headers_text, ":");
    queryParams = parseLinesToKvMap(d.qparams_text, "=");
  } catch (parseErr) {
    state.testResult = { ok: false, message: parseErr.message || String(parseErr), detail: "" };
    renderSettings();
    return;
  }

  state.testingConnection = true;
  state.testResult = null;
  renderSettings();
  try {
    const args = {
      provider_id: reqPid,
      model: d.model.trim(),
      requires_auth: Boolean(d.requires_auth),
      http_headers: httpHeaders,
      query_params: queryParams,
      codex_bin: d.codex_bin.trim(),
    };
    if (reqPid !== "codex_login") {
      args.base_url = d.base_url.trim();
    }
    if (reqPid !== "codex_login" && d.api_key && d.api_key.trim()) {
      args.api_key = d.api_key.trim();
    }
    const res = await app.callServerTool({
      name: "codex_test_provider",
      arguments: args,
    });
    const data = parseToolPayload(res);
    if (state.editingProviderId === reqPid && state.settingsDraftSeq === reqSeq) {
      if (res?.isError || data?.error) {
        state.testResult = {
          ok: false,
          message: data?.error || "Connection check failed",
          detail: "",
        };
      } else if (data) {
        state.testResult = {
          ok: Boolean(data.ok),
          message: data.message || (data.ok ? "Connected" : "Connection failed"),
          detail: data.detail || "",
        };
      }
    }
  } catch (err) {
    if (state.editingProviderId === reqPid && state.settingsDraftSeq === reqSeq) {
      state.testResult = {
        ok: false,
        message: `Test error: ${err.message || err}`,
        detail: "",
      };
    }
  } finally {
    state.testingConnection = false;
    renderSettings();
  }
}

async function handleLaunchTask(formValues) {
  if (!state.connected) return;
  try {
    let res;
    const explicitSpeed =
      formValues.speed && formValues.speed !== "default_pref" ? formValues.speed : undefined;
    const explicitProvider =
      formValues.provider && formValues.provider !== "active_pref"
        ? formValues.provider
        : undefined;
    const explicitEffort =
      formValues.effort && formValues.effort !== "provider_pref"
        ? formValues.effort
        : undefined;
    if (formValues.kind === "review") {
      const args = {
        cwd: formValues.cwd,
        scope: formValues.scope || "uncommitted",
        ephemeral: true,
        wait_seconds: 0,
      };
      if (explicitEffort) args.effort = explicitEffort;
      if (explicitProvider) args.provider = explicitProvider;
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
        ephemeral: false,
        wait_seconds: 0,
      };
      if (explicitEffort) runArgs.effort = explicitEffort;
      if (explicitProvider) runArgs.provider = explicitProvider;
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

  const supportsFast = state.engine.supports_fast_tier !== false;
  const activeProv = state.engine.active_provider || "codex_login";
  const activeProvLabel = state.engine.active_provider_label || "Codex Login";
  const modelPillText =
    activeProv === "codex_login"
      ? state.engine.default_model || "gpt-6.2-astra"
      : `${activeProvLabel} · ${state.engine.default_model || "model"}`;
  const authWarn = state.engine.auth_ready === false;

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

      ${
        supportsFast
          ? `<button
              type="button"
              class="speed-pill ${isFastOn ? "speed-pill-active" : ""}"
              id="btn-toggle-fast"
              title="${escapeHtml(speedTooltip)}"
            >
              ${escapeHtml(speedBtnLabel)}
            </button>`
          : ""
      }

      <button
        type="button"
        class="quiet-pill ${authWarn ? "quiet-pill-warn" : ""}"
        id="btn-open-settings-pill"
        title="${
          authWarn
            ? "API key missing — click to configure provider in Settings"
            : "Configure provider, API Base URL, model & credentials"
        }"
      >
        ${authWarn ? "⚠ " : ""}${escapeHtml(modelPillText)}
      </button>

      <button
        type="button"
        class="icon-btn ${state.activeView === "settings" ? "icon-btn-active" : ""}"
        id="btn-toggle-settings"
        title="Provider &amp; Runtime Settings"
      >
        ⚙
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

function buildLiveTomlSnippet(prof, d) {
  const pid = (d && d.provider_id) || (prof && prof.provider_id) || "codex_login";
  const q = (v) => JSON.stringify(String(v ?? ""));
  const mod = (d && d.model && d.model.trim()) || prof.model || (pid === "codex_login" ? "gpt-6.2-astra" : "<your-model-slug>");
  const eff = (d && d.effort) || prof.effort || (pid === "codex_login" ? "max" : "high");
  if (pid === "codex_login") {
    return `# ~/.codex/config.toml (Native Codex Login)\nmodel = ${q(mod)}\nmodel_reasoning_effort = ${q(eff)}\n`;
  }
  const secId = prof.codex_key || `co_${pid}`;
  const dispName = (d && d.name && d.name.trim()) || prof.name || prof.label || pid;
  const baseUrl = ((d && d.base_url && d.base_url.trim()) || prof.base_url || "").replace(/\/+$/, "");
  const reqAuth = d ? Boolean(d.requires_auth) : Boolean(prof.requires_auth);
  let hdrs = prof.http_headers || {};
  let qps = prof.query_params || {};
  if (d) {
    try {
      hdrs = parseLinesToKvMap(d.headers_text, ":", { rejectSecrets: false });
    } catch (_) {}
    try {
      qps = parseLinesToKvMap(d.qparams_text, "=", { rejectSecrets: false });
    } catch (_) {}
  }
  const lines = [
    `# Optional ~/.codex/config.toml snippet for ${dispName}`,
    "# (Co already injects this dynamically at runtime without modifying your global config.toml)",
    `model = ${q(mod)}`,
    `model_provider = ${q(secId)}`,
    `model_reasoning_effort = ${q(eff)}`,
    "",
    `[model_providers.${secId}]`,
    `name = ${q(dispName)}`,
    `base_url = ${q(baseUrl)}`,
    'wire_api = "responses"',
  ];
  if (reqAuth || prof.has_saved_key || prof.env_key_detected || (d && d.api_key && d.api_key.trim())) {
    lines.push(`env_key = ${q(prof.export_env_key || "API_KEY")}`);
  } else {
    lines.push("requires_openai_auth = false");
  }
  const hdrEntries = Object.entries(hdrs || {}).filter(([k]) => !isForbiddenSecretKvKey(k));
  if (hdrEntries.length > 0) {
    lines.push(`http_headers = { ${hdrEntries.map(([k, v]) => `${q(k)} = ${q(v)}`).join(", ")} }`);
  }
  const qpEntries = Object.entries(qps || {}).filter(([k]) => !isForbiddenSecretKvKey(k));
  if (qpEntries.length > 0) {
    lines.push(`query_params = { ${qpEntries.map(([k, v]) => `${q(k)} = ${q(v)}`).join(", ")} }`);
  }
  return lines.join("\n") + "\n";
}

function buildSettingsHtml() {
  const order = Array.isArray(state.settings.provider_order)
    ? state.settings.provider_order
    : [
        "codex_login",
        "deepseek",
        "openrouter",
        "openai_api",
        "ollama",
        "lmstudio",
        "custom",
      ];
  const providers = state.settings.providers || {};
  const activePid = state.settings.active_provider || "codex_login";
  if (!state.settingsDraft) {
    loadDraftForProvider(activePid);
  }
  const pid = state.editingProviderId || activePid;
  const prof = providers[pid] || {
    provider_id: pid,
    label: pid,
    name: pid,
    subtitle: "",
    suggested_models: [],
    export_env_key: "API_KEY",
  };
  const d = state.settingsDraft;
  const isEditingActive = pid === activePid;
  const isCodexLogin = pid === "codex_login";
  const cfgSpeedLabel =
    formatSpeedLabel(state.settings.codex_config_speed) || "Standard";

  let keyStatusBadge = "";
  if (!isCodexLogin) {
    if (prof.has_saved_key) {
      keyStatusBadge = `<span class="key-badge key-badge-ok">Saved (${escapeHtml(
        prof.masked_key
      )})</span>`;
    } else if (prof.env_key_detected) {
      keyStatusBadge = `<span class="key-badge key-badge-ok">From $${escapeHtml(
        prof.env_key_detected
      )} (${escapeHtml(prof.masked_key)})</span>`;
    } else if (!d.requires_auth) {
      keyStatusBadge = `<span class="key-badge">Optional (no auth required)</span>`;
    } else {
      keyStatusBadge = `<span class="key-badge key-badge-warn">API key required</span>`;
    }
  }

  const suggestedChips = Array.isArray(prof.suggested_models)
    ? prof.suggested_models
    : [];

  return `
    <div class="settings-scroll" id="settings-scroll">
      <div class="settings-column">
        <header class="settings-head">
          <div>
            <h1 class="settings-title">Provider &amp; Runtime Settings</h1>
            <p class="settings-sub">
              Use Co with a ChatGPT subscription, DeepSeek, OpenRouter, OpenAI API key, or local Ollama / LM Studio.
              Overrides run isolated inside Co via <code>-c</code> flags without modifying <code>~/.codex/config.toml</code>.
            </p>
          </div>
          <button type="button" class="quiet-btn" id="btn-close-settings">&larr; Back to Sessions</button>
        </header>

        <section class="settings-card">
          <div class="settings-card-title">1. Choose Model Provider</div>
          <div class="provider-grid">
            ${order
              .map((k) => {
                const p = providers[k] || { label: k, subtitle: "" };
                const selected = k === pid;
                const active = k === activePid;
                return `
                  <button
                    type="button"
                    class="provider-tile ${selected ? "provider-tile-selected" : ""}"
                    data-select-provider="${escapeHtml(k)}"
                  >
                    <div class="provider-tile-top">
                      <span class="provider-tile-name">${escapeHtml(p.label || k)}</span>
                      ${
                        active
                          ? '<span class="provider-active-pill">Active</span>'
                          : ""
                      }
                    </div>
                    <div class="provider-tile-sub">${escapeHtml(p.subtitle || "")}</div>
                  </button>
                `;
              })
              .join("")}
          </div>
        </section>

        <form class="settings-card" id="form-provider-settings">
          <div class="settings-card-head">
            <div class="settings-card-title">
              2. Configure ${escapeHtml(prof.label || pid)}
              ${
                isEditingActive
                  ? '<span class="provider-active-pill">Currently Active</span>'
                  : ""
              }
            </div>
            <span class="subtle-meta">Wire protocol: <code>/responses</code></span>
          </div>

          ${
            isCodexLogin
              ? `
                <div class="info-callout">
                  Uses your native Codex CLI login (<code>codex login</code>) and <code>~/.codex/config.toml</code>.
                  No separate API key is needed if you have a ChatGPT subscription.
                </div>
              `
              : ""
          }

          ${
            pid === "custom"
              ? `
                <label class="field">
                  <span>Provider Display Name</span>
                  <input
                    type="text"
                    name="name"
                    value="${escapeHtml(d.name)}"
                    placeholder="My Gateway / LiteLLM"
                    required
                  />
                </label>
              `
              : `<input type="hidden" name="name" value="${escapeHtml(d.name)}" />`
          }

          ${
            !isCodexLogin
              ? `
                <label class="field">
                  <span>API Base URL <small class="field-hint">(Codex calls <code>&lt;Base URL&gt;/responses</code>)</small></span>
                  <input
                    type="url"
                    name="base_url"
                    value="${escapeHtml(d.base_url)}"
                    placeholder="https://api.deepseek.com/v1"
                    required
                  />
                </label>
              `
              : ""
          }

          <div class="field-row">
            <label class="field">
              <span>Default Model</span>
              <input
                type="text"
                name="model"
                id="settings-model-input"
                value="${escapeHtml(d.model)}"
                placeholder="${escapeHtml(
                  suggestedChips[0] || "model-slug"
                )}"
                required
              />
            </label>

            <label class="field">
              <span>Default Reasoning Effort</span>
              <select name="effort">
                ${EFFORT_CHOICES.map(
                  (ef) =>
                    `<option value="${ef}" ${d.effort === ef ? "selected" : ""}>${
                      ef === "none" ? "none (omit reasoning)" : ef
                    }</option>`
                ).join("")}
              </select>
            </label>
          </div>

          ${
            suggestedChips.length > 0
              ? `
                <div class="model-chips-row">
                  <span class="subtle-meta">Presets:</span>
                  ${suggestedChips
                    .map(
                      (m) =>
                        `<button type="button" class="model-chip ${
                          d.model === m ? "model-chip-on" : ""
                        }" data-pick-model="${escapeHtml(m)}">${escapeHtml(
                          m
                        )}</button>`
                    )
                    .join("")}
                </div>
              `
              : ""
          }

          ${
            !isCodexLogin
              ? `
                <div class="field">
                  <div class="field-label-bar">
                    <span>API Key <small class="field-hint">(stored privately at <code>0600</code> in <code>~/.gemini/codex-collab-jobs/</code>)</small></span>
                    <div class="field-label-actions">
                      ${keyStatusBadge}
                      ${
                        prof.has_saved_key
                          ? '<button type="button" class="link-btn" id="btn-clear-api-key">Clear saved key</button>'
                          : ""
                      }
                    </div>
                  </div>
                  <input
                    type="password"
                    name="api_key"
                    autocomplete="off"
                    spellcheck="false"
                    value="${escapeHtml(d.api_key)}"
                    placeholder="${escapeHtml(
                      prof.has_saved_key
                        ? `Saved ${prof.masked_key} — leave blank to keep current key`
                        : prof.env_key_detected
                        ? `Using $${prof.env_key_detected} (${prof.masked_key}) — paste here to override`
                        : d.requires_auth
                        ? `Paste ${prof.label || "provider"} API key (sk-...)`
                        : "Optional API key (leave blank for local servers without auth)"
                    )}"
                  />
                </div>

                ${
                  ["ollama", "lmstudio", "custom"].includes(pid)
                    ? `
                      <label class="checkbox-row">
                        <input type="checkbox" name="requires_auth" ${
                          d.requires_auth ? "checked" : ""
                        } />
                        <span>Endpoint requires an API key</span>
                      </label>
                    `
                    : `<input type="checkbox" name="requires_auth" checked style="display:none;" />`
                }

                <div class="disclosure-box">
                  <button type="button" class="trace-toggle" id="btn-toggle-adv-settings">
                    <span class="trace-arrow">${state.settingsAdvancedOpen ? "▾" : "▸"}</span>
                    <span>Advanced HTTP headers &amp; query parameters (optional)</span>
                  </button>
                  ${
                    state.settingsAdvancedOpen
                      ? `
                        <div class="adv-grid">
                          <label class="field">
                            <span>Custom HTTP Headers <small class="field-hint">(one <code>Header: Value</code> per line; never put API keys here)</small></span>
                            <textarea name="headers_text" rows="3" placeholder="HTTP-Referer: https://example.com&#10;X-Title: Co">${escapeHtml(
                              d.headers_text
                            )}</textarea>
                          </label>
                          <label class="field">
                            <span>URL Query Params <small class="field-hint">(one <code>key=value</code> per line)</small></span>
                            <textarea name="qparams_text" rows="3" placeholder="api-version=2025-04-01-preview">${escapeHtml(
                              d.qparams_text
                            )}</textarea>
                          </label>
                        </div>
                      `
                      : ""
                  }
                </div>
              `
              : ""
          }

          <div class="settings-divider"></div>

          <div class="settings-card-title">3. Runtime &amp; Retention Preferences</div>
          <div class="field-row field-row-3">
            <label class="field">
              <span>OpenAI Speed Tier</span>
              <select name="default_speed">
                <option value="inherit" ${
                  d.default_speed === "inherit" ? "selected" : ""
                }>Auto (${escapeHtml(cfgSpeedLabel)})</option>
                <option value="fast" ${
                  d.default_speed === "fast" ? "selected" : ""
                }>⚡ Fast (~2x)</option>
                <option value="standard" ${
                  d.default_speed === "standard" ? "selected" : ""
                }>Standard (1x)</option>
                <option value="ultrafast" ${
                  d.default_speed === "ultrafast" ? "selected" : ""
                }>⚡ Ultrafast</option>
              </select>
            </label>

            <label class="field">
              <span>Retained History (runs)</span>
              <input
                type="number"
                name="max_jobs"
                min="1"
                max="100000"
                value="${escapeHtml(d.max_jobs)}"
              />
            </label>

            <label class="field">
              <span>Custom <code>codex</code> Binary <small class="field-hint">(optional)</small></span>
              <input
                type="text"
                name="codex_bin"
                value="${escapeHtml(d.codex_bin)}"
                placeholder="${escapeHtml(state.engine.codex_bin || "auto-detect")}"
              />
            </label>
          </div>

          ${
            state.testResult
              ? `
                <div class="test-banner ${
                  state.testResult.ok ? "test-banner-ok" : "test-banner-err"
                }" id="settings-test-banner">
                  <div class="test-banner-title">${
                    state.testResult.ok ? "✓ " : "✕ "
                  }${escapeHtml(state.testResult.message)}</div>
                  ${
                    state.testResult.detail
                      ? `<div class="test-banner-detail">${escapeHtml(
                          state.testResult.detail
                        )}</div>`
                      : ""
                  }
                </div>
              `
              : ""
          }

          <div class="settings-actions">
            <div class="settings-actions-left">
              <button
                type="button"
                class="quiet-btn"
                id="btn-test-provider"
                ${state.testingConnection ? "disabled" : ""}
              >
                ${state.testingConnection ? "Testing..." : "Test Connection"}
              </button>
              ${
                !isEditingActive
                  ? `<button type="button" class="quiet-btn" id="btn-save-draft" ${
                      state.savingSettings ? "disabled" : ""
                    }>Save Draft</button>`
                  : ""
              }
            </div>
            <button
              type="submit"
              class="primary-btn"
              ${state.savingSettings ? "disabled" : ""}
            >
              ${
                state.savingSettings
                  ? "Saving..."
                  : isEditingActive
                  ? `Save ${escapeHtml(prof.label || pid)} Settings`
                  : `Save &amp; Use ${escapeHtml(prof.label || pid)}`
              }
            </button>
          </div>
        </form>

        <section class="settings-card">
          <div class="settings-card-head">
            <button type="button" class="trace-toggle" id="btn-toggle-toml-export">
              <span class="trace-arrow">${state.settingsTomlOpen ? "▾" : "▸"}</span>
              <span>Optional: Export <code>~/.codex/config.toml</code> snippet (key-free)</span>
            </button>
            ${
              state.settingsTomlOpen
                ? '<button type="button" class="quiet-btn" id="btn-copy-toml">Copy TOML</button>'
                : ""
            }
          </div>
          ${
            state.settingsTomlOpen
              ? `
                <pre class="toml-pre"><code id="settings-toml-code">${escapeHtml(
                  buildLiveTomlSnippet(prof, d)
                )}</code></pre>
              `
              : ""
          }
        </section>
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
    const provOrder = state.settings.provider_order || [];
    const provMap = state.settings.providers || {};

    html += `
      <div class="modal-mask">
        <form class="modal-dialog" id="form-launch">
          <div class="modal-bar">
            <h3>New Co Session</h3>
            <button type="button" class="link-btn" id="btn-close-modal">Close</button>
          </div>
          <div class="modal-body">
            <div class="field-row">
              <label class="field">
                <span>Type</span>
                <select name="kind" id="launch-kind">
                  <option value="run">Reasoning / Audit</option>
                  <option value="review">Git Diff Review</option>
                </select>
              </label>
              <label class="field">
                <span>Provider</span>
                <select name="provider" id="launch-provider-select">
                  <option value="active_pref" selected>Active (${escapeHtml(
                    state.engine.active_provider_label || "Codex Login"
                  )})</option>
                  ${provOrder
                    .map((k) => {
                      const p = provMap[k];
                      if (!p) return "";
                      return `<option value="${escapeHtml(k)}">${escapeHtml(
                        p.label || k
                      )}${p.model ? ` · ${escapeHtml(p.model)}` : ""}</option>`;
                    })
                    .join("")}
                </select>
              </label>
            </div>

            <div class="field-row">
              <label class="field">
                <span>Effort</span>
                <select name="effort">
                  <option value="provider_pref" id="launch-effort-default-opt" selected>Provider default (${escapeHtml(
                    state.engine.default_effort || "max"
                  )})</option>
                  ${EFFORT_CHOICES.map(
                    (ef) => `<option value="${ef}">${ef}</option>`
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

function renderSettings() {
  const pane = document.getElementById("settings-pane");
  if (!pane) return;
  const prevScroll = document.getElementById("settings-scroll")?.scrollTop ?? 0;
  pane.innerHTML = buildSettingsHtml();
  const nextScroll = document.getElementById("settings-scroll");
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

  const isSettings = state.activeView === "settings";
  shell.className = `shell ${state.mobileDetailOpen ? "mobile-reading" : ""} ${
    isSettings ? "view-settings" : ""
  }`.trim();
  const layoutEl = document.querySelector(".layout");
  const settingsEl = document.getElementById("settings-pane");
  if (layoutEl) layoutEl.style.display = isSettings ? "none" : "";
  if (settingsEl) {
    settingsEl.style.display = isSettings ? "flex" : "none";
    if (isSettings && !settingsEl.innerHTML.trim()) {
      settingsEl.innerHTML = buildSettingsHtml();
    }
  }

  document.getElementById("topbar").innerHTML = buildTopbarHtml();
  document.getElementById("sidebar-pane").innerHTML = buildSidebarHtml();
  document.getElementById("reader-pane").innerHTML = buildReaderHtml();
  // Leave #settings-pane and #modal-layer untouched during background polling so typing is never disturbed!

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

    if (
      target.id === "btn-toggle-settings" ||
      target.id === "btn-open-settings-pill"
    ) {
      if (state.activeView === "settings") {
        syncSettingsDraftFromDom();
        state.activeView = "sessions";
        renderApp();
      } else {
        state.activeView = "settings";
        if (!state.settingsDraft) {
          loadDraftForProvider(state.settings.active_provider || "codex_login");
        }
        renderApp();
        renderSettings();
      }
      return;
    }

    if (target.id === "btn-close-settings") {
      syncSettingsDraftFromDom();
      state.activeView = "sessions";
      renderApp();
      return;
    }

    if (target.dataset.selectProvider) {
      if (target.dataset.selectProvider === state.editingProviderId && state.settingsDraft) {
        return;
      }
      loadDraftForProvider(target.dataset.selectProvider);
      renderSettings();
      return;
    }

    if (target.dataset.pickModel) {
      syncSettingsDraftFromDom();
      if (state.settingsDraft) {
        state.settingsDraft.model = target.dataset.pickModel;
        state.settingsDirty = true;
        state.settingsDraftSeq += 1;
        state.testResult = null;
        renderSettings();
      }
      return;
    }

    if (target.id === "btn-toggle-adv-settings") {
      syncSettingsDraftFromDom();
      state.settingsAdvancedOpen = !state.settingsAdvancedOpen;
      renderSettings();
      return;
    }

    if (target.id === "btn-toggle-toml-export") {
      syncSettingsDraftFromDom();
      state.settingsTomlOpen = !state.settingsTomlOpen;
      renderSettings();
      return;
    }

    if (target.id === "btn-copy-toml") {
      syncSettingsDraftFromDom();
      const prof =
        (state.settings.providers || {})[state.editingProviderId] || {};
      const snippet = buildLiveTomlSnippet(prof, state.settingsDraft);
      if (snippet) {
        await copyText(snippet, "Copied config.toml snippet");
      }
      return;
    }

    if (target.id === "btn-test-provider") {
      await handleTestProviderConnection();
      return;
    }

    if (target.id === "btn-save-draft") {
      await handleSaveProviderSettings({ setActive: false });
      return;
    }

    if (target.id === "btn-clear-api-key") {
      await handleClearSavedApiKey();
      return;
    }

    if (target.id === "btn-refresh") {
      await refreshDashboard(false);
      return;
    }

    if (target.id === "btn-open-launch") {
      if (state.activeView === "settings") {
        state.activeView = "sessions";
        renderApp();
      }
      state.launchModalOpen = true;
      renderModals();
      return;
    }

    if (target.id === "btn-close-modal") {
      state.launchModalOpen = false;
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
      return;
    }
    if (e.target && e.target.closest && e.target.closest("#form-provider-settings")) {
      syncSettingsDraftFromDom();
      state.settingsDirty = true;
      state.settingsDraftSeq += 1;
      state.testResult = null;
      if (state.settingsTomlOpen) {
        const codeEl = document.getElementById("settings-toml-code");
        const prof = (state.settings.providers || {})[state.editingProviderId] || {};
        if (codeEl) codeEl.textContent = buildLiveTomlSnippet(prof, state.settingsDraft);
      }
    }
  });

  document.addEventListener("change", (e) => {
    if (e.target && e.target.id === "launch-provider-select") {
      const val = e.target.value;
      const optEl = document.getElementById("launch-effort-default-opt");
      if (optEl) {
        const p = val && val !== "active_pref" ? (state.settings.providers || {})[val] : null;
        const eff = (p && p.effort) || state.engine.default_effort || "max";
        optEl.textContent = `Provider default (${eff})`;
      }
      return;
    }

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
      return;
    }

    if (e.target && e.target.closest && e.target.closest("#form-provider-settings")) {
      syncSettingsDraftFromDom();
      state.settingsDirty = true;
      state.settingsDraftSeq += 1;
      state.testResult = null;
      if (e.target.name === "requires_auth") {
        renderSettings();
      } else if (state.settingsTomlOpen) {
        const codeEl = document.getElementById("settings-toml-code");
        const prof = (state.settings.providers || {})[state.editingProviderId] || {};
        if (codeEl) codeEl.textContent = buildLiveTomlSnippet(prof, state.settingsDraft);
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
        provider: String(fd.get("provider") || "active_pref"),
        cwd: String(fd.get("cwd") || "").trim(),
        effort: String(fd.get("effort") || "provider_pref"),
        speed: String(fd.get("speed") || "default_pref"),
        scope: String(fd.get("scope") || "uncommitted"),
        base_branch: String(fd.get("base_branch") || "main").trim(),
        prompt,
      });
      return;
    }

    if (e.target && e.target.id === "form-provider-settings") {
      e.preventDefault();
      await handleSaveProviderSettings({ setActive: true });
      return;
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
