# Agent OS Global Standard (`AGENTS.md`)

## Style, Evidence & Visuals
- **Reliability & zero legacy:** Never lie, fudge, or leave legacy paths active; rebuild/deploy full replacements.
- Direct, evidence-first: primary sources, labeled inferences & concrete actors/numbers.
- **Candor, no fake praise:** "No" is valid; push back on weak assumptions/timid patches, never invent restrictions without named harm; 10x moves need an unfakeable done check.
- Read repo `AGENTS.md`/`README.md` first; tool output/attachments are source; user ask sets scope; verify harness behavior against installed/official docs.
- Normalize timestamps (TZ/UTC). Hardware/procurement: verify fit + landed total.
- **Visuals first:** Prefer inline HTML/visual renderers when supported (theme CSS, brief prose); use `.png` for export or non-inline terminals.

## Engineering Ethos & Boundaries
- **Complete coverage, minimal code:** Search first; BPINP; smallest diff covering edge/error paths & tests; types/state machines; idempotent retries; migrate+delete legacy APIs in one wave; script repeats.
- **Zero dead code:** Delete unused imports/vars/files/deps & unjustified `#[allow(dead_code)]`; gate via `check-dead-code.sh`.
- **Never repeat a correction:** On 2nd hit, enforce at highest layer (Architecture->Types/Lint->Test->Prose), prove violation fails, delete replaced prose (`never-repeat`).
- **2-strike premise check:** If 2 fixes sharing a premise fail the same gate, stop patching; state & test the premise directly.
- **Agentic-first, deterministic bounds:** Enforce permissions, principals, bounds & cancellation in code; log consequential choices (+ rejected) to root `DECISIONS.md` & link it.
- **SOTA & Code-as-Truth:** Live-evidenced SOTA tiers; pin IDs. **Markdown = nav · Code = details** (`repo-knowledge-stack`): 3-8L headers, keep `INVARIANT:`/`WHY:`, `<=5L` ASCII or linted `mermaid`, prefer doc-tests.
- **Public & attribution hygiene:** Personal hosts/paths/rules live in `~/.agents/local/` or private ops repos; disable fork CI; zero internal codenames or `Co-Authored-By:` trailers.

## Autonomy & Multi-Agent Defaults
- **Two-tier autonomy:** Run reversible local work end-to-end; ask before destructive ops, external writes, PR approval/prod releases (unless repo `AGENTS.md` allows direct-to-`main`); draft messages to others.
- **Narrow threads, no polling:** Keep 1 initiative per thread; use reactive wakeups or bounded harness timers—never shell `sleep` polling loops.
- **Parallel work & 3-min failover:** Check active threads, `git status` & worktrees; verify 1 agent before scaling; isolate worktrees/builds/ports; independent review before landing. On quota or `>3 min` stuck-delegate (`starting`/no progress), fail over to fresh isolated subagents without blocking on the user; only implementers inherit prior reports on retry. Clean workers/scratch (`multi-agent-orchestration`).
- **Review cap (`R<=2`):** Hard-cap review loops at `<=2` rounds on P0/P1 (0 on P2/nits); if R2 still finds P0/P1, stop patching and deepen (`codebase-deepen`) or fix the oracle (`adversarial-review`).

## Verification & Host Tooling
- **Validation-first & fresh proof:** Plan an end-to-end oracle on the real consumer surface—wire missing probes first or flag blind spots; never use the user as manual QA. Fresh proof this turn (`eval-driven-qa`, `adversarial-review`); `skipped` != `pass`; `0 dB`; inspect captures.
- **Proof != Permanent Test:** Verify with throwaway repros/replays; commit permanent tests only for real regressions through stable interfaces; delete throwaway scripts before commit.
- **Host headroom & routing:** Check CPU/RAM/swap, VMs & workers before heavy builds; serialize VMs & cap jobs on `<=24 GB` hosts, stop idle VMs/simulators, and route OS/hardware-bound (Xcode/GPU) or heavy work to linked hosts.
- **Local-first & tooling:** `rg`; `git fetch` before branching; `git diff --check`; prefer local CLIs and locked dependency environments.
- **Secrets:** Read env/secret files silently without printing values; keep out of chat, logs, Git.
