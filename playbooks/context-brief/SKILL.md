---
name: context-brief
description: Read-only codebase explanation and progressive teaching (/how, /teach), historical record archaeology (/why), recent-work transcript recall (/recall), plain-English decision catch-ups (/ketchup, /bro), and glossary-grounded re-pitches (/wait-what). Use for onboarding, history checks, context recovery, or mobile catch-ups.
---

# Context Brief (Explain, Archaeology, Recall & Catch-Up)

Strictly **read-only** comprehension and human-bandwidth modes—never edit code, start jobs, or make external writes during a brief. Pick the matching mode (combine 1 + 2 for teaching). Always refer to issues/PRs/tickets by **title + link**, never bare `#42`.

## 1. Explain & Progressive Teaching (`/how` + `/teach`)
- **Explore:** For simple questions, trace directly. For multi-file/multi-service subsystems, fan out 2–4 parallel read-only explorers across distinct angles and synthesize into *Overview, Key Concepts, How It Works, Where Things Live, Gotchas*. If critique is requested, use independent critics after explaining. Prefer distinct models and follow the [quota fallback](../../skills/multi-agent-orchestration/SKILL.md#quota-fallback) when needed.
- **Teach cleanly:** Start with a 1–2 sentence plain definition tied to the live system; skip what the user plainly knows; no quizzes, pacing theater, or meta headers (*"the key insight"*).
- **Progressive diagrams:** Never dump one giant all-at-once diagram for 3+ moving parts. Draw a short sequence adding one piece at a time (A→B, then redraw adding C, then add return/error edge). Use Mermaid for flows/structure and an inline visual if your harness supports it (e.g., `html_render` in T3 Code) for spatial comparisons or data.

## 2. Historical Record Archaeology (`/why`)
Answer *"why was this built this way?"* from the **historical record**, not guesses from current code:
- Trace `git log -S`/`-L`, introducing and modifying commits, PR discussions, root `DECISIONS.md`, issues, incident postmortems, and monitoring/error trails when available.
- Quote or cite what original authors actually wrote, explicitly mark every inference as `[inferred]`, and state plainly what the record does not answer.

## 3. Recent Work Recall (`/recall`)
Rebuild working context before starting or resuming a topic:
1. **Lock scope:** Pin time window (default last 7 days), topic, and active workspace only (never glob across unrelated projects).
2. **Parallel mine:** Search recent transcripts ordered by real modification time (`ls -t`), grep the topic before reading, skip noise/eval chats, and keep raw transcript dumps inside fast workers. In parallel, sweep the shared record (git branches, open/merged/reverted PRs, issues) and verify live state with `git`/`gh`.
3. **Output contract:**
   - **Capsule:** At most 5 bullets stating what this work is and where it stands.
   - **Threads:** 1 line each tagged with `[merged #N]`, `[open PR #N]`, `[in flight <branch>]`, `[verified, uncommitted]`, `[reverted #N]`, or `[planned]`.
   - **Recurring Problems:** At most 5 (include reverted fixes and lingering user symptoms).
   - **Next Move:** Single concrete next action.

## 4. Decision-Ready Catch-Up & Plain Re-Pitch (`/ketchup`, `/bro`, `/wait-what`)
Catch the user up on everything changed since their last message so **every pending call is decidable from the reply alone**:
- **Open** with one sentence naming what waits on the user (or that nothing does).
- **Visuals first:** Embed captured screenshots/videos or small diagrams (`<= 6` nodes, plain words) inline before bullets.
- **What happened (`< 100` words):** Plain spoken bullets stating what changed for the user—omit commit hashes, file paths, and command strings unless needed to act. Never mark an item done if it awaits user input.
- **Pending human calls (~30 words/item, riskiest first):** List *every* human-only call (never replace items with a count or bare link): link + name, user impact, evidence behind your pick, concrete risk (even if low), and your explicit recommendation.
- **Plain English / Re-pitch (`/bro` / `/wait-what`):** When an explanation didn't land or used jargon, restate in short, plain spoken English using the repo's ubiquitous vocabulary (`GLOSSARY.md` if present) and minimum context needed to orient.
