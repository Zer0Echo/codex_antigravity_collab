# Scientific Research Playbooks (Gemini Orchestrator <-> Codex Specialist)

Use these 6 structured playbooks whenever applying `codex-collab` to academic research (problem formulation, theoretical analysis, baseline reproduction, anti-leakage auditing, statistical verification, manuscript red-teaming, or rebuttal preparation).

## Core Principle: Cross-Family Scientific Separation (`Builder != Referee`)

When Gemini designs an architecture, writes training/evaluation scripts, or drafts manuscript claims, relying solely on a same-family model for verification risks shared blind spots. Invoke **Codex (`gpt-6.2-astra`)** as an **independent, cross-family scientific referee**:
- For **iterative derivation / rebuttal co-design** (Playbooks R1, R2, R5b): use `ephemeral=false` so Gemini can challenge or refine steps via `codex_reply` (`<= 4` turns). When facing an open-ended modeling or objective-function design fork in R1/R2, apply **Dual-Engine Bakeoff & Graft** (`SKILL.md` Workflow D): draft Gemini's formulation unanchored alongside Codex's, score against theoretical/empirical criteria, and graft the strongest mechanism into the cleaner base.
- For **blind pre-evaluation / pre-submission referee audits** (Playbooks R3, R4, R5a, R6): use **`ephemeral=true`** so every audit runs in a clean, unconditioned context free of prior narrative bias, and enforce **`Proven-by-Run`** discipline (`[PROVEN]` via read-only probe/counterexample/receipt check vs. `[STATIC]`, dropping unverified speculation).

---

## Playbook R1: Bottleneck Hypothesis Falsification & Ablation Protocol Critique
**When to use**: Before investing GPU hours in a new method, module, or benchmark setup.  
**Recommended call**: `codex_run(sandbox="read-only", effort="max", ephemeral=false)`

```markdown
## Objective
Critique and attempt to falsify the proposed research hypothesis and experimental protocol before full implementation.

## Distilled Research Proposal
- Target Problem & Failure Mode: <exact bottleneck statement>
- Proposed Mechanism: <mathematical/architectural formulation in standard community terminology>
- Planned Baselines & Benchmarks: <list of datasets, splits, metrics, and competing methods>

## Audit Questions for Codex
1. ** Bottleneck Validity & Trivial Bounds**: What lightweight oracle upper-bound probe and non-learned trivial floors (e.g., identity, copy-last, simple heuristic, native unimodal baseline) could quickly falsify whether this bottleneck actually dominates error?
2. **Mechanism Novelty & Simplification**: Which existing literature operators are mathematically equivalent or special cases of the proposed module? What is the simplest parameter-/compute-matched baseline that must be beaten?
3. **Negative-Control & Parity Design**: Design structure-destroying negative controls (e.g., shuffled/random routing at identical parameter count, training recipe, and inference FLOPs/NFE) that prove the module acts through its claimed mechanism rather than extra capacity or regularization.
4. **Confounding Risks**: Identify potential dataset shortcuts, metric degeneracies, or evaluation confounds.
```

---

## Playbook R2: Mathematical Proof Verification & Paper-to-Code Drift Audit
**When to use**: Verifying theorems/lemmas/bounds OR checking whether `.tex` equations match actual PyTorch / JAX / NumPy code.  
**Recommended call**: `codex_run(sandbox="read-only", effort="max", ephemeral=false)`

```markdown
## Objective
Audit mathematical correctness of the stated claims/proofs AND check exact symbol-by-symbol equivalence against the code implementation.

## Distilled Context
- Manuscript File(s): `<path/to/method.tex#L...>` (exact definitions, assumptions, theorem, and proof)
- Implementation File(s): `<path/to/model_or_loss.py#L...>`
- Symbol Mapping: <table mapping LaTeX symbols to tensor shapes and variable names>

## Audit Tasks
1. **Proof Soundness**: Check every step for unstated assumptions (convexity, regularity, bounded variance/gradients, independence, boundary/measure-zero cases, step-size constraints). Construct an explicit minimal counterexample if any claim is false or overstated.
2. **Math-to-Code Drift (`LaTeX <-> Code`)**: Compare equations against tensor operations line by line—check signs, normalization constants, temperature/scaling factors, `mean` vs `sum` reductions, masking/padding behavior, stop-gradient (`.detach()` / `stop_gradient`) placement, and numerical stability (`logsumexp`, `eps` clamping).
3. **Verification Script**: Propose a 20-line numerical sanity check (finite-difference gradient check, synthetic edge case, or tight bound check) that Gemini can run locally.
```

---

## Playbook R3: Full-Lineage Anti-Leakage & Baseline Fairness Audit
**When to use**: Before running held-out test evaluations, or immediately whenever `"Ours"` shows an implausibly large gain or a baseline underperforms its published numbers.  
**Recommended call**: `codex_run(sandbox="read-only", effort="ultra", ephemeral=true)`

```markdown
## Objective
Perform a blind, zero-trust audit of the data pipeline, evaluation scripts, and baseline implementations for data leakage, test-truth contamination, or unfair baseline handicaps.

## Distilled Context
- Repo Root: `<abs/path>`
- Data Split / Loader Files: `<paths>`
- Pretrained Checkpoints / Statistics / Tokenizers Used: `<lineage details>`
- Baseline Wrappers & Hyperparameter Configs: `<paths>`
- Inference & Metric Scoring Scripts: `<paths>`

## Audit Checklist
1. **Full-Lineage Disjointness**: Check train/val/test index overlap, duplicate/near-duplicate leakage (e.g., same video/patient/document/scene split across train and test), global normalization/PCA/vocabulary fit on full dataset, or upstream checkpoint pretraining overlap.
2. **Test-Truth Isolation**: Confirm model forward/inference code has zero access to ground-truth labels, future frames/tokens, oracle masks, or per-test-split threshold/hyperparameter tuning.
3. **Steelmanned Baseline Parity**: Check whether every baseline uses its native preprocessing/resolution/normalization, fair hyperparameter search budget, matched capacity/context/inference budget, and bug-free metric post-processing.
4. **Verdict**: Classify as `PASS`, `FAIL` (with exact file:line smoking gun), or `UNRESOLVED` (missing evidence to verify).
```

---

## Playbook R4: Cross-Family Statistical & Receipt Verification (`Builder != Referee`)
**When to use**: Auditing raw disk experiment outputs before locking main comparison tables or claiming statistical improvements.  
**Recommended call**: `codex_run(sandbox="read-only", effort="max", ephemeral=true)`

```markdown
## Objective
Independently verify headline experimental claims directly from raw disk logs/receipts, checking statistical rigor, seed consistency, and metric balance.

## Distilled Context
- Raw Result Receipts on Disk: `<abs/paths to JSON/CSV/log files>`
- Claimed Table / Summary Numbers: <draft table or summary claims>
- Evaluation Protocol: <split size `N`, seed list, primary & secondary metrics>

## Audit Checklist
1. **Receipt Traceability**: Verify every number in the claimed table traces directly to raw evaluation artifacts on disk with matching split size `N`, checkpoint lineage, and evaluation flags (flag any cross-run splicing or missing seeds).
2. **Statistical Testing**: Check variance across seeds, paired bootstrap confidence intervals / permutation tests on per-sample scores, and multiple-comparison corrections where applicable. Flag any claim where `0` lies inside the 95% paired CI as a statistical tie.
3. **Metric-Polarity & Slice Completeness**: Check whether trade-off/cost metrics (latency, VRAM, intervention/rejection rate, perceptual vs distortion metrics) and complementary subgroup slices (`non-subgroup` alongside `subgroup`) are reported honestly without cherry-picking.
```

---

## Playbook R5: Top-Venue Reviewer #2 Red-Teaming & Rebuttal Stress-Test

### R5a: Pre-Submission Manuscript Red-Team (`ephemeral=true`)
**Recommended call**: `codex_run(sandbox="read-only", effort="max", ephemeral=true, images=[...optional key figures...])`

```markdown
## Objective
Act as a tough, technically rigorous Area Chair / Reviewer #2 for a top-tier ML/AI conference (ICML/NeurIPS/ICLR/CVPR/ACL). Identify every fatal or major weakness before submission.

## Distilled Context
- Manuscript `.tex` / Markdown Paths: `<paths>`
- Core Claims (Abstract & Introduction): <bulleted claims>
- Evidence Map: <which table/figure/theorem backs each claim>

## Critique Dimensions
1. **Claim–Evidence Overreach**: Pinpoint any sentence in Abstract/Intro/Conclusion whose scope exceeds what the experiments or theorems actually prove.
2. **Missing Controls & Alternative Explanations**: Identify simpler explanations for the empirical gains that a skeptical reviewer will raise.
3. **Technical & Presentation Clarity**: Flag undefined notation, ambiguous algorithmic steps, table/figure mismatches, or self-coined jargon obscuring standard concepts.
4. **Prioritized Fix List**: Rank issues into `Fatal (Reject-level)`, `Major (Borderline-deciding)`, and `Minor`.
```

### R5b: Peer-Review Rebuttal Stress-Test (`ephemeral=false`)
**Recommended call**: `codex_run(sandbox="read-only", effort="max", ephemeral=false)` (follow up via `codex_reply` to iterate wording)

```markdown
## Objective
Stress-test our draft rebuttal and new control experiments from the perspective of the original skeptical reviewers.

## Distilled Context
- Verbatim Reviewer Critiques: <R1, R2, R3 comments>
- New Empirical Receipts / Clarifications Available: <exact numbers & paths>
- Draft Rebuttal Text: <draft>

## Evaluation Tasks
1. Identify any point where the draft rebuttal sounds evasive, rhetorical, defensive, or fails to answer the reviewer's exact technical question.
2. Check internal consistency across responses to all reviewers (no contradictory framing or cherry-picked numbers).
3. Tighten each response so the direct empirical/mathematical answer appears in the first sentence, backed by exact numbers and scopes.
```

---

## Playbook R6: Reproducibility & Camera-Ready Code Audit
**When to use**: Before releasing code/data publicly or submitting supplementary code.  
**Recommended call**: `codex_run(sandbox="read-only", effort="ultra", ephemeral=true)`

```markdown
## Objective
Audit the repository for end-to-end reproducibility, secret/privacy hygiene, and exact alignment between README instructions and actual entry-point scripts.

## Checklist
1. Check for hardcoded user paths, machine-specific mounts, plaintext API keys/tokens, or private URLs.
2. Verify all CLI flags, config files, checkpoint paths, and dataset preparation steps in `README.md` actually exist and match the code in `train`/`eval` scripts.
3. Verify deterministic seed setup, pinned dependency versions, and clean environment setup instructions.
```
