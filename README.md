# Co [27] — Codex Antigravity Collab (`codex-collab`)

<p align="left">
  <img src="./assets/logo.svg" width="76" height="76" alt="Co [27] Periodic Table Icon" />
</p>

> **Co [27]: Your independent second-opinion reasoning partner in Google Antigravity.**  
> **Gemini** acts as the Primary Orchestrator & Context Synthesizer; **OpenAI Codex (GPT)** acts as the Invoked Specialist for Scientific Research, Deep Engineering, and Adversarial Review—now complete with a minimalist **Left Sidebar** & **Side Pane** Session Timeline Reader organized natively by Antigravity **Projects** and **Conversations** (`v1.9.0`).

---

## Why This Plugin Exists

1. **Built for Modern Codex CLI (`>= 0.154.0`)**: OpenAI removed the legacy `codex mcp-server` subcommand in `0.154.0`. This plugin provides a pure Python 3.9+ standard-library MCP stdio server wrapping `codex exec`, `codex exec resume`, and `codex exec review` with **zero third-party Python dependencies and zero build steps**.
2. **Sync-First Execution + Monotonic Async Auto-Handoff**: Deep `max` / `ultra` reasoning turns routinely run 3–15 minutes. Standard synchronous MCP wrappers hit client timeouts (`180s`) and lose work. This bridge budgets wait time via a monotonic clock (default `110s`, hard cap `150s`): fast tasks return the complete answer + `thread_id` in one call, while heavy tasks seamlessly continue in the background and return `status: "running"` + `job_id` + live event summaries for `codex_wait` collection.
3. **Cross-Machine Portable**: Automatically discovers `codex` across macOS (Apple Silicon / Intel Homebrew) and Linux (`npm-global`, `nvm`, `fnm`, `volta`, `~/.local/bin`, `~/.cargo/bin`), prepending the resolved sibling `node` directory to child `PATH` with zero hardcoded personal paths.
4. **Session Timeline Reader (`Co` Left Sidebar & Side Pane MCP App)**:
   - Appears directly under **Plugins -> `Co`** in the Antigravity **Left Sidebar** (`global` entrypoint) and in the conversation **Side Pane** (`aux_pane` entrypoint), adhering to the open `io.modelcontextprotocol/ui` specification;
   - **Native Antigravity `Projects` vs `Conversations` Hierarchy**: Every Codex session binds deterministically to its owning Antigravity **Project** or standalone (`outside-of-project`) **Conversation** via `conversation_id` (`O(1)` at spawn, with read-only SQLite + earliest-appearance transcript resolution for legacy runs), organized into a two-section collapsible tree (**`PROJECTS`** and **`CONVERSATIONS`**) with origin chat subtitles and header breadcrumbs;
   - Automatically groups multi-turn `codex_run` + `codex_reply` chains (`Turn 1 -> Turn 2 -> Turn 3`) into continuous conversation timelines with clean human-extracted titles (zero raw UUIDs or boilerplate headers), GFM Markdown rendering (`marked`) with clickable local file chips and `PROVEN` / `STATIC` pills, collapsible prompt & tool-check disclosures, instant `max` / `ultra` and **`⚡ Fast` / `Standard`** (`service_tier`) topbar toggles, and `+ New` background session launcher with an Antigravity Project quick-picker.
5. **Production-Hardened State & Security**:
   - Strict `0700` directory / `0600` file permissions and confined `job_id` path resolution under `~/.gemini/codex-collab-jobs/`;
   - Cross-process `fcntl.flock` locking with a monotonic state machine (`starting` -> `running` -> terminal) and read-only status snapshots;
   - `(pid, lstart, command)` process-identity verification before cancellation (preventing PID-reuse kills);
   - Managed Git worktree preservation across `codex_reply` turns, `git merge-base` review parity, `HEAD` revision stamps (`git_context`), and caller `request_id` idempotency.

---

## Architecture

```text
User (Papers / Multimodal Figures / Large Codebase / Open Goal)
 │
 ▼
┌──────────────────────────────────────────────────────────────┐
│  Google Antigravity (Gemini: Primary Orchestrator & Owner)   │
│  - Digests full repositories, PDFs, plots, and logs          │
│  - Distills noise-free Context Briefs before delegating      │
│  - Re-verifies findings locally, runs tests, owns all edits  │
└─────────────────────────────┬────────────────────────────────┘
                              │  MCP Stdio (Sync-first + Async Handoff)
                              ▼
┌──────────────────────────────────────────────────────────────┐
│  OpenAI Codex CLI (GPT-6.2-Astra: Invoked Specialist)        │
│  - `effort="max"`  : Proofs, falsification, tough bugs       │
│  - `effort="ultra"`: Multi-module synthesis & task delegation│
│  - `codex_review`  : Isolated, ephemeral adversarial review  │
└──────────────────────────────────────────────────────────────┘
```

---

## Quick Install & Update

### Prerequisites
1. [Google Antigravity](https://antigravity.google) and Python `>= 3.9`.
2. OpenAI Codex CLI installed and authenticated:
   ```bash
   npm install -g @openai/codex
   codex login
   ```

### Install
Clone directly into Antigravity's global plugins directory:

```bash
git clone https://github.com/Zer0Echo/codex_antigravity_collab.git ~/.gemini/config/plugins/codex-collab
```

Verify in Antigravity via **Additional Options (`...`) > MCP Servers** that `codex_collab` is connected.

### Update
```bash
git -C ~/.gemini/config/plugins/codex-collab pull
```
*(Model and effort settings hot-reload on the next tool call; if `scripts/codex_mcp_bridge.py` changed, click Refresh in `... > MCP Servers` or restart Antigravity.)*

---

## Configuration & Secret Management

### 1. Live Defaults (`mcp_config.json`)

```json
{
  "mcpServers": {
    "codex_collab": {
      "command": "python3",
      "type": "stdio",
      "args": ["scripts/codex_mcp_bridge.py"],
      "env": {
        "CODEX_DEFAULT_MODEL": "gpt-6.2-astra",
        "CODEX_DEFAULT_EFFORT": "max",
        "CODEX_MAX_JOBS": "100"
      }
    }
  }
}
```

The bridge dynamically re-reads settings on every tool call (no MCP restart required), with precedence `.env` (`~/.gemini/codex-collab.env`) > `Co` UI Console preferences (`~/.gemini/codex-collab-jobs/ui_prefs.json`) > `mcp_config.json`:
- `CODEX_DEFAULT_MODEL`: Default Codex model slug (currently `gpt-6.2-astra`; update this single line when newer flagship models ship).
- `CODEX_DEFAULT_EFFORT`: Default reasoning depth (`low` | `medium` | `high` | `xhigh` | `max` | `ultra`; default `max`).
- `CODEX_DEFAULT_SPEED` *(optional)*: Default speed tier (`inherit` | `standard` | `fast` | `ultrafast`; default `inherit`, which automatically detects and follows `service_tier` in `~/.codex/config.toml` and can be toggled live in the **Co** topbar).
- `CODEX_MAX_JOBS`: Rolling number of **completed** job directories retained under `~/.gemini/codex-collab-jobs/` (default `100`).
- `CODEX_BIN` *(optional)*: Explicit path to `codex` if installed in a non-standard location.

### 2. API Key Security (Never Commit Secrets to Git)

> **Important**: Because the plugin directory is a Git repository, **never place `CODEX_API_KEY` or `OPENAI_API_KEY` inside `mcp_config.json`**.

For pay-per-token API billing (instead of interactive `codex login`), store credentials in the untracked private file `~/.gemini/codex-collab.env` (or gitignored `.env`):

```bash
install -m 600 /dev/null ~/.gemini/codex-collab.env
cat > ~/.gemini/codex-collab.env <<'EOF'
CODEX_API_KEY=sk-...
EOF
```

---

## Exposed MCP Tools

| Tool | Purpose | Key Behavior |
| :--- | :--- | :--- |
| `codex_run` | Start a new task (`codex exec`) | Defaults to `read-only` + hot-reloaded model/effort/speed; supports `fast=true/false` (`speed='standard'\|'fast'\|'ultrafast'`), `worktree=true`, multimodal `images`, `output_schema`, `request_id` idempotency, and `wait_seconds=0` async launch. |
| `codex_reply` | Multi-turn follow-up (`codex exec resume`) | Resumes `thread_id` while preserving its recorded directory / managed worktree / speed tier; serializes concurrent replies and tracks `turn_index` in `threads.json`. |
| `codex_review` | Adversarial read-only code review | Strict argument allowlist; supports `uncommitted`, `base` (`git merge-base` parity), `commit`, or `custom` scopes plus `fast`/`speed` and custom focus prompts; defaults to `ephemeral=true`. |
| `codex_wait` | Wait on a background job | Monotonic timeout budget (up to `150s` per call) with early wakeup on MCP `notifications/cancelled`. |
| `codex_status` | Inspect progress or list jobs | Read-only live JSONL event summary for a `job_id`, or fast metadata listing when `job_id` is omitted. |
| `codex_cancel` | Cancel a running job | Idempotent no-op on finished jobs; verified process-group `SIGTERM` -> `SIGKILL` termination on active jobs. |
| `codex_console` | Open/refresh the **Co** UI console | Serves the interactive **Co** Left Sidebar & Side Pane MCP App grouped into native Antigravity **Projects** and **Conversations** folders, while stripping cross-workspace titles/prompts from model-facing text. |

---

## Scientific Research Playbooks (`references/research-playbooks.md`)

Following the **`Builder != Referee`** principle (cross-model-family independent verification), the plugin ships 6 progressive-disclosure research playbooks (zero extra token overhead during pure engineering tasks, loaded on demand for scientific work):

| ID | Research Scenario | Default Mode | Core Focus |
| :--- | :--- | :--- | :--- |
| **R1** | Bottleneck Falsification & Ablation Critique | `max`, resumable | Design oracle probes, non-learned trivial floors, structure-destroying negative controls, and compute-parity baselines before spending GPU hours. |
| **R2** | Proof Verification & `LaTeX <-> Code` Drift | `max`, resumable | Catch hidden assumptions, build minimal counterexamples, and check symbol-by-symbol equivalence between `.tex` equations and PyTorch/JAX code. |
| **R3** | Full-Lineage Anti-Leakage & Baseline Parity | `ultra`, `ephemeral` | Blind clean-room audit for train/val/test contamination, pretraining/scaler leakage, test-label threshold tuning, and baseline handicaps. |
| **R4** | Raw Receipt & Statistical Rigor Referee | `max`, `ephemeral` | Trace headline table numbers directly to raw disk logs, checking multi-seed variance, paired bootstrap 95% CIs, and complementary slices/metrics. |
| **R5a/b** | Top-Venue Reviewer #2 Red-Team & Rebuttal | `max`, blind / iter | Pre-submission overclaim & alternative-explanation critique (`R5a`), and adversarial stress-testing of peer-review rebuttal drafts (`R5b`). |
| **R6** | Camera-Ready Reproducibility & Privacy Audit | `ultra`, `ephemeral` | Scan for personal paths/secrets, deterministic seed setup, and exact parity between `README` commands and training/evaluation entry points. |

---

## Collaboration & Session Hygiene

1. **`max` vs. `ultra` Routing**: Use **`max`** for maximum single-thread reasoning depth (proofs, falsification, subtle bugs, code reviews) and **`ultra`** for cross-module synthesis and Codex internal task delegation.
2. **Task-Scoped Threads (`<= 4` Turns)**: Use `codex_reply` only to drill into the *same* sub-problem (`turn_index >= 4` emits a `session_notice` warning against context snowballing). Start a fresh `codex_run` on topic switches, after major local edits, or for independent reviews.
3. **Ephemeral Clean-Room Reviews**: `codex_review` defaults to `--ephemeral` so one-off reviews stay unbiased and never clutter the Codex Desktop sidebar.
4. **Proven-by-Run Interrogation**: Reviews distinguish execution-proven defects (`[PROVEN]` with runnable probe + observed output) from unrun deductions (`[STATIC]`); Gemini re-verifies locally before acting.
5. **Dual-Engine Bakeoff & Graft**: On high-stakes algorithmic or architectural forks, Gemini and Codex generate unanchored competing candidates, score them against a pre-declared rubric, and graft the runner-up's strongest ideas into the cleaner base.

---

## Compliance & Fair-Use Note

- When authenticated via a personal ChatGPT subscription (`codex login`), keep usage **local, human-in-the-loop, and on-demand**. Do not use consumer OAuth sessions for unattended loops, high-concurrency scraping, or shared multi-user proxies.
- For CI/CD pipelines, unattended batch jobs, or team automation, authenticate with an OpenAI Platform API key (`CODEX_API_KEY` in `~/.gemini/codex-collab.env` or `codex login --with-api-key`).

---

## Repository Layout

```text
codex-collab/
├── plugin.json                                 # Antigravity plugin manifest ("Co (Codex Collab)", v1.9.0)
├── mcp_config.json                             # MCP server & live model/effort defaults
├── assets/
│   └── logo.svg                                # Periodic Table [27 Co] vector icon (light & dark themes)
├── scripts/
│   └── codex_mcp_bridge.py                     # Zero-dep Python 3 hybrid MCP stdio + MCP Apps UI server
├── ui/
│   ├── co_console.html                         # Pre-bundled single-file MCP App (zero runtime Node deps)
│   └── src/app.mjs                             # Readable frontend source (@modelcontextprotocol/ext-apps)
├── rules/
│   └── AGENTS.md                               # Always-on routing rules & guardrails
├── skills/
│   └── codex-collab/
│       ├── SKILL.md                            # On-demand collaboration SOP & workflows
│       └── references/
│           └── research-playbooks.md           # Progressive-disclosure R1-R6 playbooks
├── LICENSE                                     # MIT License
└── README.md
```

## Related Ecosystem ([AI Research Agent Kit](https://github.com/Zer0Echo/ai-research-agent-kit))

Part of the modular [**AI Research Agent Kit**](https://github.com/Zer0Echo/ai-research-agent-kit) collection:

- [**`ai-research-agent-kit`**](https://github.com/Zer0Echo/ai-research-agent-kit) — Collection hub & one-command installer across Antigravity, Claude Code, Codex CLI, and Cursor.
- [**`academic-research-skill`**](https://github.com/Zer0Echo/academic-research-skill) — End-to-end falsification stage-gates (`Gates 0-5`), steelmanned official baselines, 10k paired bootstrap CIs, plain deductive prose, and `#1F4E78` print-ink scientific figures.
- [**`google-colab-cli-skill`**](https://github.com/Zer0Echo/google-colab-cli-skill) — Headless `--auth=adc` authentication, `BUSY`-kernel GPU liveness, and compute-unit safety guardrails for remote Google Colab runtimes.

## License

[MIT](./LICENSE)
