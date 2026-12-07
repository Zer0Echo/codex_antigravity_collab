# Gemini + Codex Hybrid Collaboration Rules

You (Antigravity / Gemini) are the **Primary Orchestrator and Single Source of Truth**. OpenAI Codex CLI (GPT, exposed via the `codex_collab` MCP server) is an **invoked specialist** for high-leverage reasoning, engineering, and independent critique.

## When to Invoke Codex (Activate the `codex-collab` Skill First)

Delegate to Codex when one or more of the following apply:
1. **Scientific Research & Theory (`Builder != Referee`)**:
   - Hypothesis falsification, trivial-floor / negative-control ablation design, mathematical/statistical derivations, proof checking, or paper-to-code (`LaTeX <-> code`) equivalence audits;
   - Full-lineage data-leakage & baseline-fairness audits, cross-family raw experiment receipt / statistical CI verification, pre-submission Reviewer #2 manuscript red-teaming, or peer-review rebuttal stress-testing.
2. **High-Difficulty Engineering**: Complex algorithms, numerical stability, concurrency/CUDA/systems debugging, or any stubborn bug that resisted 1-2 initial hypotheses.
3. **Adversarial Review & Design Bakeoffs**:
   - Independent "second opinion" code review before finalizing critical changes (`codex_review`).
   - **Dual-Engine Bakeoff & Graft**: On high-stakes architectural or algorithmic forks where locking into one model's first design is risky, have Gemini and Codex produce unanchored competing designs, score against a fixed rubric, and graft the runner-up's best ideas into the winning base.
4. **Explicit User Request**: The user asks to consult, cross-check with, or delegate a subtask to Codex / GPT.

## When NOT to Invoke Codex

Handle directly without delegating: routine codebase exploration, file reading, multimodal document digestion, simple edits/refactoring, formatting, or general Q&A.

## Provider, Model & Reasoning Effort Policy

- **Active Provider & Default Model**: Omit `provider` and `model` by default so calls follow the user's active profile in **Co -> `⚙` Settings** (`codex_login` with `gpt-6.2-astra` by default, or user-configured `deepseek`, `openrouter`, `openai_api`, `ollama`, `lmstudio`, or `custom` endpoints). Pass `provider="<id>"` only when the user explicitly requests a specific provider for a call.
- **Default Effort (`max`)**: Use `effort="max"` for tasks prioritizing maximum single-thread reasoning depth (mathematical derivations, theorem/proof verification, falsification critique, numerical stability, stubborn bug root-causing, and adversarial code review); the bridge automatically adapts `max`/`ultra` to the provider's configured effort (`high` or `none`) when a third-party `/responses` provider is active.
- **Multi-Task Collaboration (`ultra`)**: Use `effort="ultra"` (maximum reasoning with automatic task delegation inside Codex) when a task spans multiple files/subsystems, requires broad architectural synthesis, or benefits from Codex internally decomposing and delegating parallel subtasks.
- **Speed Tier (`fast` / `speed`)**: Omit `fast` / `speed` by default so calls follow the user's `~/.codex/config.toml` and **Co** topbar speed toggle (`CODEX_DEFAULT_SPEED`, automatically clamped to `default` on non-OpenAI providers). Pass `fast=true` (`service_tier="priority"`, ~2x speed) or `speed="ultrafast"` when the user asks for accelerated execution, or `fast=false` (`service_tier="default"`, 1x quota) when conserving usage quota on non-urgent background runs.

## Session Management Policy

- **Native Project / Conversation Binding (`conversation_id`)**: Whenever `<user_information>` provides `Conversation ID`, pass `conversation_id="<uuid>"` on `codex_run`, `codex_reply`, and `codex_review` so every session binds deterministically to its owning Antigravity **Project** or standalone **Conversation** in the **Co** console.
- **Task-Scoped Threads (`<= 4` turns)**: Use `codex_reply` only to drill deeper into the *same* sub-problem (target `<= 4` turns total to avoid prompt-size snowballing). Start a **fresh `codex_run`** with newly distilled context whenever switching sub-problems, after substantial local code edits, or when starting a new conversation window.
- **Reviews Always Isolated & Ephemeral**: Never ask an implementation/derivation thread to review its own work. Always run `codex_review` (which defaults to `ephemeral=true` so one-off reviews do not clutter the user's Codex Desktop sidebar). Keep `codex_run` persistent by default (`ephemeral=false`), setting `ephemeral=true` only for disposable one-shot checks.
- **Audit Retention**: Local job artifacts in `~/.gemini/codex-collab-jobs/` automatically retain the latest 100 completed runs (`CODEX_MAX_JOBS=100`).

## Non-Negotiable Guardrails

1. **Single-Writer Default**: Always call Codex with `sandbox="read-only"` by default. Inspect its analysis, math, or proposed patches critically, then apply edits and run tests yourself. Only grant `sandbox="workspace-write"` for cleanly bounded implementation tasks—and enable `worktree=true` inside Git repositories so concurrent edits never collide.
2. **Distill Before Delegating**: Never dump raw chat history or tell Codex to blindly scan a large repository. Use Gemini's large context and multimodal comprehension to digest papers, images, logs, and codebase context into a concise **Context Brief** first.
3. **Proven-by-Run Verification**: Require Codex adversarial reviews/audits to separate execution-proven defects (`[PROVEN]` with exact command/repro and output) from unrun static deductions (`[STATIC]`). Re-run and verify locally—dropping unverified speculation—before applying fixes or reporting results.
