---
name: eval-driven-qa
description: Iron-law fresh verification, strict Red-Green-Refactor TDD, regression-first replay, negative-control falsification, blast-radius proofs, benchmark vetting and hillclimb loops, runtime/trace forensics, visual parity with capture PII checks, post-deploy canary checks, feature-map verification skills, and formal proofs (TLA+/Lean 4). Use for QA, bugs, perf, forensics, or evals.
---

# Eval-Driven QA, TDD, Perf, Forensics & Formal Proof

Prove behavior with falsifiable evidence after the final edit. Never treat compilation, mocked passes, prose writeups, stale runs, or bounding-box checks alone as ship readiness.

## 0. Validation Loop First (Real-Surface Oracle)
- **Plan validation alongside every implementation step:** Before writing code or deploying, name the **real consumer/target surface** (e.g., real browser DOM/pixels, real OS/service consumer, or—if applicable—live HomeKit `HMHomeManager`/hardware)—never stop at synthetic unit tests or wire-emitter logs alone.
- **Emitted != Ingested:** Synthetic suites prove what your code *emitted*; a live read-only parity probe proves what the real consumer *ingested* (catching client caches, daemon metadata freezes, UI drops, and protocol drift).
- **Close blind spots before tinkering:** If no automated probe exists for the real target surface, build or wire a read-only parity check into the repo's validation loop (`AGENTS.md` + `check-invariants.py --self-test` + project skill) **as Step 1**—or explicitly flag the blind spot before editing. Never rely on the user as a manual QA loop.

## 1. Iron-Law Fresh Verification Gate
**No completion claim without fresh verification output observed in the current turn:**
1. `IDENTIFY` the exact command proving the claim.
2. `RUN` the full command cleanly after the *last* edit.
3. `READ` full output, exit code, and failure/skip counts.
4. `VERIFY` output directly confirms the claim (otherwise report actual status with evidence).
5. `ONLY THEN` claim pass/fixed/done.

## 2. Strict Red-Green-Refactor TDD, Regression Replay & "Proof != Permanent Test" Keep Bar
- **Bug fixes:** Reproduce on the failing revision first (record inputs, trace, failing assertion), then prove the identical replay flips from fail to pass without relaxing checks.
- **Strict TDD (`Red → Green → Refactor`):** Write the failing test first and watch it fail for the expected reason before writing implementation code. If production code was written before a failing test, **delete it and reimplement fresh from the test** (do not keep or adapt it as reference). Exceptions require explicit opt-in (throwaway prototypes, generated/config files).
- **Test behavior, not implementation:** Assert observable user/caller behavior so tests fail loudly when behavior breaks and survive internal refactors.
- **"Proof != Permanent Test" Keep Bar:** Verification proof and permanent repository tests are distinct. Use throwaway repro scripts, one-shot replays, and live probes freely to prove a fix or change—then **delete throwaway scripts before committing**. Commit a permanent test **only** when it guards a real, recurring regression class through a stable interface (not brittle implementation mocks, one-off migration assertions, or duplicate coverage of an existing test).

## 3. Negative-Control Falsification & Unified `--json` Eval Contract
- Never trust an all-green suite until proven able to fail via a mandatory `--negative-control` / `--self-test` injecting a deliberate opposite action, corrupted payload, or unauthorized caller and asserting loud rejection.
- Emit structured scorecards (`--scope <target> --json`) with `id`, `status` (`pass` | `skip` | `fail`), `duration_ms`, `details`, `repro_cmd`, `artifacts`. Every `skip` needs an explicit reason and `repro_cmd`; fail release/PR gates if any required scope is skipped or unknown.

## 4. Two-Layer Verification, `0 dB` Silence & Post-Deploy Canary
- Run fast headless unit/simulator/staging gates before live hardware or production targets.
- If applicable (hardware, voice, or media suites), default to digital audio zeroing + silent audio-tap capture (`0 dB` physical speaker output); allow physical sound only with explicit human opt-in outside quiet hours.
- **Post-deploy canary (`canary`):** Launch is not complete at deploy exit code 0—watch post-deploy logs, error rates, health probes, and (where applicable) service restart counts, dynamic-link cleanliness on auxiliary binaries, canonical file/lock ownership, migrated config/prompt checksums, and rollback anchors immediately after rollout.

## 5. Visual Acceptance, Pixel Parity & Capture Hygiene
- Drive varied multi-state inputs across every target viewport, orientation (e.g., portrait aspect ratios as well as landscape), theme, settled state, and mid-transition animation keyframe; inspect rendered pixels directly for alignment, clipping, crop/aspect distortion, contrast, and flicker.
- **Capture privacy gate:** Before attaching or uploading any screenshot/recording to a PR, issue, or external target, inspect the full capture for incidental secrets, private data, internal identifiers, or unrelated desktop windows.
- **Visual parity migrations:** Capture the baseline visual harness *before* any change. The baseline is the spec—never tamper with harness/baseline to force green. Migrate one component at a time in isolated worktrees and require zero pixel diff.

## 6. Agentic & LLM Workflow Evals
- Re-run whenever prompts, tool schemas, routing, or providers change: track false-accept rate (isolating high-confidence mistakes), gate wire byte/token budgets and `p95` latency, and verify deterministic fallback parity on primary failure/timeout.
- Feed real production tool-response payloads and concurrent side-channel context (never hand-simplified stubs that strip fields production emits) into offline/live evals.
- Preserve behavioral fence assertions during prompt compaction/ablation, and—if applicable to voice or interactive agent scorecards—gate conciseness/unsolicited narration, wire ordering around tool turns, and out-of-scope language drift (including foreign proper nouns and noise traps).

## 7. 5-Rung Blast-Radius Proof Ladder
When checking *"what could this diff break?"*, don't stop at grepping callers or a prose writeup. Find the **one load-bearing fact** safety depends on, look where grep stops (wire JSON, DB columns, teardown/microtasks, feature flags, pinned library source), and climb as far down as is cheap—stating where proof stopped:
1. Assertion only *(worthless alone)*.
2. Cited `file:line` or pinned dependency source.
3. Step-by-step path proof showing the bad case cannot reach.
4. **Runnable script/test** importing real code that fails loudly if the assumption is wrong.
5. **Live reproduction** in the running app.

## 8. Benchmark Vetting, Performance Mantras & Hillclimb Loops
- **Vet every perf number before reporting or acting** (verdict: `faster` | `slower` | `no measurable difference` | `inconclusive`, with median, run count, range, and limiter):
  1. *Why not double?* Profile in an unreported run to name the true limiter (CPU, I/O, syscalls, load generator).
  2. *Was it tuned?* Compare release builds and production settings on both sides—never tuned vs default.
  3. *Did it break limits?* Sanity-check against hardware bandwidth, core counts, and Amdahl's law.
  4. *Did it error?* Count non-success responses and validate output correctness (fast rejections fake speedups).
  5. *Does it reproduce?* Run `>= 5` alternating A/B trials (`A, B, A, B...`); gaps inside run-to-run spread are noise.
  6. *Does it matter?* Measure end-to-end user latency alongside microbenchmarks.
  7. *Did it even happen?* Confirm lazy generators/promises/JIT didn't elide the timed work.
- **Performance mantras (cheapest first, stop when target is met):** (1) Don't do it → (2) Don't do it again → (3) Do it less → (4) Do it later → (5) Do it when nobody's looking → (6) Do it concurrently → (7) Do it cheaper.
- **Hillclimb loop:** Ground workload → build, vet, and **freeze** the harness → log every attempt in `decision.tsv` (`id / hypothesis / change / before / after / delta / tests / verdict`) → one hypothesis per commit (revert immediately on noise or regression) → stop when target + min-iterations predicate is met.

## 9. Runtime & Trace Forensics (Read-Only Diagnosis)
- **Live symptoms (leaks, spins, glitches):** Capture a real live artifact (CPU profile, heap snapshot, CDP trace) and confirm the mechanism via live instrumentation before patching.
- **Existing captures (`.cpuprofile`, heap snapshot, spindump, `.json.gz`):** Parse bulk traces in a subagent (dump to queryable SQLite rows per sample/frame/node), trace hot frames or GC retainer chains to `file:symbol:line`, and confirm with a paired before/after capture when available.

## 10. Project-Local Verification Skills, Feature Maps & Formal Proofs
- **App verification skill (`.agents/skills/verify-<app>/SKILL.md`):** Interview the repo (Surface, Run from clean state, Drive via stable handles/ARIA/PTY/HTTP, Observe real side effects, Isolate concurrent runs) and generate `Launch`, `Doctor`, `Drive`, `Evidence`, and `Cleanup` (kill only what you started; keep evidence). Pair large apps with scoped `references/features/*.md` maps (one file per feature answering: *what exists, how users reach it, how to drive it, what usually lies*) updated in the same PR as UI changes.
- **Formal verification (concurrency, retries, state machines, parsers):** Pick the cheapest sound tool (TLA+/TLC for interleavings; Lean 4, Kani, or SMT for unbounded/code invariants). Record covered files and sync commit in a project-local skill, **prove the spec catches a deliberately broken variant**, never weaken invariants, and render state transitions or shortest counterexamples as plain-English Mermaid.
