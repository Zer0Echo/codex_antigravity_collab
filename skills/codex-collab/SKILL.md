---
name: codex-collab
description: >-
  Standard operating procedure for orchestrating OpenAI Codex CLI (GPT) from
  Antigravity (Gemini) via the hybrid sync/async `codex_collab` MCP bridge.
  Activate whenever delegating scientific research workflows (hypothesis
  falsification, ablation/negative-control design, theorem proof & LaTeX-to-code
  drift audits, anti-leakage & baseline-parity checks, cross-family statistical
  receipt verification, Reviewer #2 manuscript red-teaming, rebuttal stress-tests),
  high-difficulty debugging or implementation, or adversarial code review.
---

# Codex Collaboration SOP (Gemini Orchestrator -> GPT Specialist)

This plugin (**Co [27] — Codex Collab**) connects Antigravity (Gemini) to the local OpenAI Codex CLI (`codex`) through a zero-dependency **Hardened Hybrid Sync/Async MCP Bridge** (`codex_collab`, `v2.0.0`) with an interactive **Co** Session Timeline console & **Provider Settings (`⚙`)** page in the Left Sidebar and Side Pane—supporting both native ChatGPT subscriptions (`codex_login`) and custom `/responses` API / local endpoints (`deepseek`, `openrouter`, `openai_api`, `ollama`, `lmstudio`, `custom`) without touching `~/.codex/config.toml`.

## 1. Available MCP Tools

Locate the MCP server whose name ends with `codex_collab` (plugin-namespaced, e.g. `codex-collab_codex_collab`) and read the needed tool schema before calling:

| Tool | Purpose | Key Behavior |
| :--- | :--- | :--- |
| `codex_run` | Start a new Codex task (`codex exec`) | Hybrid: waits up to `wait_seconds` (default `110s`, max `150s`—safely below Antigravity's `180s` MCP deadline); returns final answer + `thread_id` + `git_context` if done, or `status: "running"` + `job_id` without timeout loss. Set `wait_seconds=0` for immediate async launch. Supports `request_id` idempotency. |
| `codex_reply` | Multi-turn follow-up (`codex exec resume`) | Preserves full Codex thread memory and managed worktree via `thread_id` (omit `cwd` unless intentionally overriding). Serializes per-thread turns and tracks `turn_index` in `threads.json`. |
| `codex_review` | Independent read-only code review | Reviews `uncommitted`, `base` (`git merge-base` parity vs `base_branch`), `commit` (`commit_sha`), or `custom` scope; supports custom focus `prompt` alongside Git scopes. Defaults to `ephemeral=true`. |
| `codex_wait` | Block up to `timeout_seconds` (max `150s`) | Cleanly waits on a running `job_id` and returns final output or fresh progress events. |
| `codex_status` | Non-blocking peek or job listing | Pass `job_id` to inspect live progress/artifacts; omit `job_id` to list recent jobs. |
| `codex_cancel` | Abort a running background job | Verified process-group termination (`SIGTERM` -> `SIGKILL`); safe no-op on already finished jobs. |
| `codex_console` | Open/refresh the **Co** UI console | Opens or updates the interactive **Co** Side Pane / Left Sidebar MCP App organized into native **Projects** and **Conversations** folders. |

All job logs, prompts, JSONL event streams, and final outputs persist privately (`0700`/`0600`) under `~/.gemini/codex-collab-jobs/<job_id>/`. Whenever `Conversation ID` is available in `<user_information>`, pass `conversation_id="<uuid>"` on `codex_run`, `codex_reply`, and `codex_review` so the **Co** console binds each session to its exact Antigravity Project or standalone Conversation at launch (`O(1)`).

---

## 2. Step 1: Distill a High-Density Context Brief

Gemini's primary comparative advantage is large-context & multimodal synthesis. **Always distill before calling Codex:**

```markdown
## Objective
<One crisp sentence stating the exact question, proof target, bug, or implementation goal.>

## Distilled Context
- Repo / Working Dir: `<absolute path>`
- Key Files & Symbols: `<path#L10-L80>` — <1-line role of each>
- Relevant Excerpts / Equations / Error Trace:
  <Only the essential snippets, symbol definitions, or stack trace>

## Constraints & Non-Goals
- Do NOT modify files (read-only analysis) / OR modify only `<exact paths>`.
- Numerical / performance / API invariants: <list>

## Output Contract
Return:
1. Direct verdict / answer first
2. Rigorous derivation, root cause, or concrete patch (unified diff or drop-in code)
3. Edge cases, failure modes, and how to verify
```

If relevant diagrams, plots, or screenshots exist on disk, attach them via `images: ["/abs/path/fig.png"]` alongside your distilled summary.

---

## 3. Provider, Model, Effort & Speed Routing Policy

The bridge hot-reads the active **`CODEX_PROVIDER`** (default `codex_login`, or configured in **Co -> `⚙` Settings**: `deepseek`, `openrouter`, `openai_api`, `ollama`, `lmstudio`, `custom`), **`CODEX_DEFAULT_MODEL`**, **`CODEX_DEFAULT_EFFORT`** (`none` | `minimal` | `low` | `medium` | `high` | `xhigh` | `max` | `ultra`), and **`CODEX_DEFAULT_SPEED`** (default `inherit`) from `.env` / `ui_prefs.json` / `mcp_config.json` on every invocation. **Omit `provider`, `model`, and `fast`/`speed` by default** so user configuration and **Co** Settings take effect immediately without restarting MCP:
- Pass **`provider="<id>"`** (`codex_login` | `deepseek` | `openrouter` | `openai_api` | `ollama` | `lmstudio` | `custom`) only when the user explicitly requests running a task against a specific provider (replies on `codex_reply` automatically inherit the thread's `provider`);
- On third-party `/responses` providers (`deepseek`, `openrouter`, `ollama`, `lmstudio`, `custom`), the bridge automatically maps `max` / `ultra` to supported reasoning tiers (`max` on DeepSeek, or the provider's configured effort such as `high` on OpenRouter and `none` on local/chat models) and clamps inherited `service_tier` to `default`;
- Pass **`fast=true`** (`-c 'service_tier="priority"'`, ~2x speed) or **`speed="ultrafast"`** (`-c 'service_tier="ultrafast"'`, on OpenAI Astra/Sol models) when the user explicitly requests Fast / Ultrafast execution;
- Pass **`fast=false`** (`-c 'service_tier="default"'`, 1x standard quota) when the user asks to conserve usage quota on non-urgent background runs.

| Task Archetype | Tool & Sandbox | `model` | `effort` | `wait_seconds` |
| :--- | :--- | :--- | :--- | :--- |
| Deep math/theory derivation, proof checking, falsification critique | `codex_run`, `sandbox="read-only"` | *(omit -> default)* | **`max`** | `110` (then `codex_wait`) |
| Stubborn bug root-cause, numerical stability, subtle race/CUDA bug | `codex_run`, `sandbox="read-only"` | *(omit -> default)* | **`max`** | `110` (then `codex_wait`) |
| Independent adversarial code review (uncommitted / branch / commit) | `codex_review` (always read-only) | *(omit -> default)* | **`max`** | `110` (then `codex_wait`) |
| Multi-module architecture, cross-repo audit, multi-subtask research synthesis | `codex_run`, `sandbox="read-only"` | *(omit -> default)* | **`ultra`** | `110` (or `0` + `codex_wait`) |
| Large self-contained multi-file implementation by Codex | `codex_run`, `sandbox="workspace-write"`, `worktree=true` | *(omit -> default)* | **`ultra`** | `110` (then `codex_wait`) |
| Only when user explicitly asks for fast/lightweight check | `codex_run`, `sandbox="read-only"` | `gpt-6.2-sol` (optional) | `medium` / `high` | `60` |

> **Note on flag constraints & probes**: Codex CLI forbids combining `worktree=true` with `ephemeral=true`, and `codex_reply` inherits an existing thread's worktree automatically (do not pass `worktree=true` or `cwd` on `codex_reply` unless overriding). On `max`/`ultra` mathematical or numerical tasks, allow Codex to run quick read-only `python3 -c` probes (`sandbox="read-only"` already prevents file writes)—forbidding shell probes forces slow mental-arithmetic stalls.

---

## 4. Standard Collaboration Workflows

### Workflow A: Scientific Research Lifecycle (Read [research-playbooks.md](./references/research-playbooks.md) First!)
Whenever the task involves academic research, papers, experiments, proofs, manuscripts, or rebuttals, **you MUST read [research-playbooks.md](./references/research-playbooks.md)** and select the matching playbook (`Builder != Referee` cross-family verification):

| Research Phase | Playbook | Recommended Call | Session Mode |
| :--- | :--- | :--- | :--- |
| Pre-method bottleneck falsification, trivial bounds & negative-control design | **R1** | `codex_run(..., effort="max", ephemeral=false)` | Iterative (`<= 4` turns) |
| Theorem proof verification & `LaTeX <-> PyTorch/JAX` math-code drift audit | **R2** | `codex_run(..., effort="max", ephemeral=false)` | Iterative (`<= 4` turns) + local numerical check |
| Full-lineage anti-leakage & steelmanned baseline fairness audit | **R3** | `codex_run(..., effort="ultra", ephemeral=true)` | Blind clean-room referee |
| Raw experiment receipt traceability & paired bootstrap CI verification | **R4** | `codex_run(..., effort="max", ephemeral=true)` | Blind clean-room referee |
| Pre-submission top-venue Reviewer #2 / AC manuscript red-team | **R5a** | `codex_run(..., effort="max", ephemeral=true, images=[...])` | Blind clean-room referee |
| Peer-review rebuttal stress-test & response tightening | **R5b** | `codex_run(..., effort="max", ephemeral=false)` | Iterative (`<= 4` turns) |
| Camera-ready code & README reproducibility / privacy audit | **R6** | `codex_run(..., effort="ultra", ephemeral=true)` | Blind clean-room referee |

### Workflow B: Surgical Engineering & Bug Fixing
1. **Default (Single-Writer)**: Gemini locates candidate files and failure repro -> calls `codex_run(..., sandbox="read-only", effort="max")` for root-cause + minimal unified diff -> Gemini checks the returned `git_context.head` against current `HEAD` before applying edits with `edit_file` and running tests/linters.
2. **Delegated Heavy Write (Worktree-Isolated)**: For large self-contained implementations in a Git repo, call `codex_run(..., sandbox="workspace-write", worktree=true, effort="ultra")` and ask Codex to report its worktree path/branch, changed files, and test output. Afterward, Gemini inspects `git diff` in `worktree_path`, verifies tests, and merges cleanly.

### Workflow C: Adversarial Interrogation (`Proven-by-Run` Review Standard)
1. Before finalizing a major feature, refactor, or experiment pipeline, call `codex_review(cwd=<repo>, scope="uncommitted", effort="max")` (or `scope="base", base_branch="main"`), adding `prompt="..."` to require execution-backed proof:
   - Instruct Codex to probe real code paths in read-only mode and label each finding **`[PROVEN]`** (exact command/counterexample + observed output vs. expected intent) or **`[STATIC]`** (unrun deduction, only when execution is impossible), omitting speculative style/future-change noise.
2. **Gemini Re-Verification**: Re-run every `[PROVEN]` repro command locally, check any `[STATIC]` claim against actual code/tests, discard unverified false positives, fix confirmed defects, and re-verify.

### Workflow D: Dual-Engine Bakeoff & Graft (`Gemini vs. Codex Arena`)
Use when a non-trivial algorithm, mathematical formulation, or system architecture has multiple viable shapes and locking in a single model's first attempt risks local optima:
1. **Frame & Rubric**: Define the exact target artifact and **3–5 concrete, testable evaluation criteria** (e.g., asymptotic complexity, invariants preserved, API simplicity, edge-case coverage) *before* generating solutions.
2. **Unanchored Parallel Proposals**:
   - Dispatch `codex_run(..., effort="max" or "ultra", wait_seconds=0)` with *only* the neutral problem Context Brief (never include Gemini's own draft, so Codex explores an independent basin; use `worktree=true` if prototyping runnable code).
   - While Codex runs in the background, **Gemini** independently designs/prototypes its own candidate solution, then collects Codex's candidate via `codex_wait`.
3. **Rubric Scoring & Base Selection**: Score both candidates criterion-by-criterion against the rubric. Pick the cleaner, more extensible candidate as the **Base** (preferring smaller surface area / simpler invariants on ties).
4. **First-Principles Graft & Verify**: Inspect the runner-up once more for its **1–2 strongest insights, proofs, or edge-case guards**, fold them into the Base coherently by hand (never mechanical copy-paste), and prove the merged artifact with tests or benchmarks.
   *(Note: `wait_seconds=0` can also be used to fan out multiple specialized Codex jobs across orthogonal sub-problems in parallel.)*

---

## 5. Session Management & Lifecycle Hygiene

1. **Task-Scoped Threads (`<= 4` turns)**:
   - Use `codex_reply(thread_id=...)` **only** to probe, refine, or challenge the *same* mathematical derivation or bug investigation (`turn_index` is tracked persistently in `threads.json`; once `turn_index >= 4`, a `session_notice` warns that context size is snowballing).
   - Start a **fresh `codex_run`** with newly distilled context whenever: (a) switching to a new sub-problem, (b) significant code edits have landed locally since the thread started, or (c) starting in a new Antigravity chat window.
2. **Adversarial Review Isolation & Ephemeral Persistence**:
   - **Never** ask a Codex `thread_id` that authored or designed a solution to review its own work. Always invoke `codex_review` (or a fresh `codex_run`).
   - `codex_review` defaults to `ephemeral=true` (`--ephemeral`) so routine reviews do not clutter the user's Codex Desktop sidebar, while full audit logs still save privately to `~/.gemini/codex-collab-jobs/`.
   - `codex_run` defaults to `ephemeral=false` so sessions remain resumable via `codex_reply` and inspectable in Codex Desktop; pass `ephemeral=true` only for disposable one-shot queries.
3. **Idempotent Retries (`request_id`) & Rolling Audit Log (`CODEX_MAX_JOBS=100`)**:
   - Pass a unique `request_id` if you may need to retry a launch after transport interruption; retrying the same `request_id` attaches to the existing job instead of spawning a duplicate.
   - `~/.gemini/codex-collab-jobs/` automatically retains the 100 most recent finished jobs and never prunes active or freshly awaited jobs.

---

## 6. Handling Long-Running Jobs

If `codex_run` / `codex_reply` / `codex_review` returns `"status": "running"`:
1. Do **not** assume failure and do **not** re-launch a duplicate job.
2. Inspect `recent_activity` and `elapsed_seconds`.
3. Call `codex_wait(job_id=..., timeout_seconds=120)` (repeat as needed until `completed` or `failed`), or do useful local Gemini work first and check back with `codex_status(job_id=...)`.
4. If the job is clearly stuck or pursuing the wrong path, call `codex_cancel(job_id=...)` and refine the prompt.

---

## 7. Direct CLI Fallback (Only if MCP Is Unavailable)

If the `codex_collab` MCP server is unavailable, you may fall back to direct headless CLI invocation using private temporary files (`umask 077`):

```bash
(
  umask 077
  TMP_DIR="$(mktemp -d -t codex_fallback.XXXXXX)"
  trap 'rm -rf "$TMP_DIR"' EXIT
  cat > "$TMP_DIR/prompt.txt" <<'EOF'
<Distilled Context Brief>
EOF
  codex -a never exec -s read-only -C /path/to/repo \
    -m gpt-6.2-astra -c 'model_reasoning_effort="max"' \
    --json -o "$TMP_DIR/last_message.md" - < "$TMP_DIR/prompt.txt"
  cat "$TMP_DIR/last_message.md"
)
```
