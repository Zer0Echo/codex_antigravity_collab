---
name: codex-collab
description: >-
  Standard operating procedure for orchestrating OpenAI Codex CLI (GPT) from
  Antigravity (Gemini) via the hybrid sync/async `codex_collab` MCP bridge.
  Activate whenever delegating research derivations, proof/experiment critique,
  high-difficulty debugging or implementation, parallel specialist subtasks,
  or independent adversarial code review to Codex/GPT.
---

# Codex Collaboration SOP (Gemini Orchestrator -> GPT Specialist)

This plugin connects Antigravity (Gemini) to the local OpenAI Codex CLI (`codex`) through a zero-dependency **Hybrid Sync/Async MCP Bridge** (`codex_collab`).

## 1. Available MCP Tools

Locate the MCP server whose name ends with `codex_collab` (plugin-namespaced, e.g. `codex-collab_codex_collab`) and read the needed tool schema before calling:

| Tool | Purpose | Key Behavior |
| :--- | :--- | :--- |
| `codex_run` | Start a new Codex task (`codex exec`) | Hybrid: waits up to `wait_seconds` (default 90s); returns final answer + `thread_id` if done, or `status: "running"` + `job_id` without timing out. Set `wait_seconds=0` for immediate parallel fan-out. |
| `codex_reply` | Multi-turn follow-up (`codex exec resume`) | Preserves full Codex thread memory via `thread_id` (auto-inherits `cwd` if omitted). Same hybrid `wait_seconds` behavior. |
| `codex_review` | Independent read-only code review | Reviews `uncommitted`, `base` (vs `base_branch`), `commit` (`commit_sha`), or `custom` scope; supports custom focus `prompt` even alongside Git scopes. |
| `codex_wait` | Block up to `timeout_seconds` (max 180s) | Cleanly waits on a running `job_id` and returns final output or fresh progress events. |
| `codex_status` | Non-blocking peek or job listing | Pass `job_id` to inspect progress/artifacts; omit `job_id` to list recent jobs. |
| `codex_cancel` | Abort a runaway background job | Sends `SIGTERM` -> `SIGKILL` to the job's process group cleanly. |

All job logs, prompts, JSONL event streams, and full final outputs persist under `~/.gemini/codex-collab-jobs/<job_id>/`.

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

## 3. Model & Effort Routing Policy (`gpt-6.2-astra` + `max` / `ultra`)

The bridge defaults to **`CODEX_DEFAULT_MODEL=gpt-6.2-astra`** and **`CODEX_DEFAULT_EFFORT=max`** (configured in `mcp_config.json`, so upgrading to a newer flagship model later only requires editing one line there). Choose between **`max`** and **`ultra`** intentionally:

| Task Archetype | Tool & Sandbox | Model | Effort | `wait_seconds` |
| :--- | :--- | :--- | :--- | :--- |
| Deep math/theory derivation, proof checking, falsification critique | `codex_run`, `sandbox="read-only"` | `gpt-6.2-astra` (default) | **`max`** | `120` (then `codex_wait`) |
| Stubborn bug root-cause, numerical stability, subtle race/CUDA bug | `codex_run`, `sandbox="read-only"` | `gpt-6.2-astra` (default) | **`max`** | `120` (then `codex_wait`) |
| Independent adversarial code review (uncommitted / branch / commit) | `codex_review` (always read-only) | `gpt-6.2-astra` (default) | **`max`** | `120` (then `codex_wait`) |
| Multi-module architecture, cross-repo audit, multi-subtask research synthesis | `codex_run`, `sandbox="read-only"` | `gpt-6.2-astra` (default) | **`ultra`** | `120` (or `0` + `codex_wait`) |
| Large self-contained multi-file implementation by Codex | `codex_run`, `sandbox="workspace-write"`, `worktree=true` | `gpt-6.2-astra` (default) | **`ultra`** | `120` (then `codex_wait`) |
| Only when user explicitly asks for fast/lightweight check | `codex_run`, `sandbox="read-only"` | `gpt-6.2-sol` (optional) | `medium` / `high` | `60` |

> **Rule of thumb**: Always pass `model="gpt-6.2-astra"` explicitly (unless overridden by the user), and choose **`effort="max"`** for pure reasoning depth or **`effort="ultra"`** for Codex's built-in multi-subtask delegation & collaboration. Because `max`/`ultra` turns can run 2–10+ minutes, expect seamless handoff to `status: "running"` and continue cleanly with `codex_wait`.

---

## 4. Standard Collaboration Workflows

### Workflow A: Research Derivation & Falsification Loop
1. **Gemini** reads all papers, PDFs, experiment logs, and figures; extracts exact notation, assumptions, and claims.
2. Call `codex_run(prompt=<Context Brief>, cwd=<dir>, sandbox="read-only", effort="max")` asking Codex to derive/verify the theorem or try to **falsify** the hypothesis (find counterexamples, hidden assumptions, leakage, or tighter baselines).
3. **Gemini** audits Codex's response. If any step looks hand-wavy or a new constraint arises, call `codex_reply(thread_id=<returned thread_id>, prompt=<targeted pushback>)` instead of starting over.
4. **Gemini** runs a quick Python numerical sanity check on key equations/bounds before presenting the final synthesis to the user.

### Workflow B: Surgical Engineering & Bug Fixing
1. **Default (Single-Writer)**: Gemini locates candidate files and failure repro -> calls `codex_run(..., sandbox="read-only", effort="max")` for root-cause + minimal unified diff -> Gemini inspects the diff, applies edits with `edit_file`, and runs tests/linters.
2. **Delegated Heavy Write (Worktree-Isolated)**: For large self-contained implementations in a Git repo, call `codex_run(..., sandbox="workspace-write", worktree=true, effort="ultra")` and explicitly ask Codex in the prompt to report its worktree path/branch, changed files, and test output. Afterward, Gemini inspects `git diff`, verifies tests, and decides whether to merge into the main workspace.

### Workflow C: Independent Adversarial Code Review
1. Before finalizing a major feature or experiment pipeline, call:
   - `codex_review(cwd=<repo>, scope="uncommitted", effort="max")` (or `scope="base", base_branch="main"`).
   - Add `prompt="..."` whenever you want targeted scrutiny (e.g., "Check for train/test leakage, gradient detachment bugs, and race conditions").
2. Gemini evaluates every finding independently, discards false positives with evidence, fixes valid issues, and re-runs tests.

### Workflow D: Parallel Multi-Angle Fan-Out
When a complex problem benefits from simultaneous independent analyses (e.g., Angle 1: mathematical soundness; Angle 2: systems performance; Angle 3: edge-case unit tests):
1. Call `codex_run(..., wait_seconds=0)` for each angle in parallel (capturing `job_id`s).
2. Continue local Gemini work or call `codex_wait(job_id=..., timeout_seconds=90)` to collect results as they finish.
3. Synthesize and resolve contradictions in one unified answer.

---

## 5. Session Management & Lifecycle Hygiene

1. **Task-Scoped Threads (`<= 4` turns)**:
   - Use `codex_reply(thread_id=...)` **only** to probe, refine, or challenge the *same* mathematical derivation or bug investigation (`turn_index` is returned in every snapshot; once `turn_index >= 4`, a `session_notice` warns you that context size is snowballing).
   - Start a **fresh `codex_run`** with newly distilled context whenever: (a) switching to a new sub-problem, (b) significant code edits have landed locally since the thread started, or (c) starting in a new Antigravity chat window.
2. **Adversarial Review Isolation & Ephemeral Persistence**:
   - **Never** ask a Codex `thread_id` that authored or designed a solution to review its own work (confirmation bias). Always invoke `codex_review` (or a fresh `codex_run`).
   - `codex_review` defaults to `ephemeral=true` (`--ephemeral`) so routine reviews do not clutter the user's Codex Desktop sidebar, while full audit logs still save to `~/.gemini/codex-collab-jobs/`.
   - `codex_run` defaults to `ephemeral=false` so sessions remain resumable via `codex_reply` and inspectable in Codex Desktop; pass `ephemeral=true` only for disposable one-shot queries.
3. **Automatic Rolling Audit Log (`CODEX_MAX_JOBS=100`)**:
   - `~/.gemini/codex-collab-jobs/` automatically retains the 100 most recent finished jobs and prunes older finished directories (never touching active `running` jobs).

---

## 6. Handling Long-Running Jobs

If `codex_run` / `codex_reply` / `codex_review` returns `"status": "running"`:
1. Do **not** assume failure and do **not** re-launch a duplicate job.
2. Inspect `recent_activity` and `elapsed_seconds`.
3. Call `codex_wait(job_id=..., timeout_seconds=90)` (repeat as needed until `completed` or `failed`), or do useful local Gemini work first and check back with `codex_status(job_id=...)`.
4. If the job is clearly stuck or pursuing the wrong path, call `codex_cancel(job_id=...)` and refine the prompt.

---

## 7. Direct CLI Fallback (Only if MCP Is Unavailable)

If the `codex_collab` MCP server is unavailable, you may fall back to direct headless CLI invocation (note: calling OpenAI APIs from `run_command` requires network access outside the default terminal sandbox):

```bash
# Read-only analysis with structured JSONL events and saved final output
codex -a never exec -s read-only -C /path/to/repo \
  -m gpt-6.2-astra -c 'model_reasoning_effort="max"' \
  --json -o /tmp/codex_last.md - < /tmp/codex_prompt.txt

# Resume a previous thread
codex -a never exec -s read-only -C /path/to/repo \
  resume <thread_id> -m gpt-6.2-astra -c 'model_reasoning_effort="max"' \
  --json -o /tmp/codex_last.md - < /tmp/codex_followup.txt
```
