---
name: deep-frame
description: Pre-flight prompt sharpening, domain reframing, frontier design-tree grilling, 4-posture founder plan review, vertical tracer-bullet slicing, and pre-code API shaping. Use before big, vague, or ambitious tasks, when grilling/sharpening a prompt, planning specs/tickets, or prototyping empirical forks.
---

# Deep Frame (Grill, Sharpen, Reframe, Plan Review & Slice)

Upgrades the ask, settles scope, and shapes architecture *before* spending implementation tokens. For modes 1–4, **do not implement yet**—hand back the sharper brief or plan for approval.

## 1. Plain Restatement (`in-your-own-words`)
- On noisy reports or long threads, restate the user's goal and underlying problem in plain English before touching code.
- Keep your own root-cause theory out until the problem is restated—an early guess narrows the search.

## 2. Frontier Design-Tree Grilling (`grill-me`)
Use when decisions remain ambiguous and must be resolved before writing a spec or plan:
- Model open decisions as a **design tree** and work in **frontier rounds**: ask every decision whose prerequisites are settled in one batch; defer dependent questions to the next round.
- Format each question numbered (`Q1`, `Q2`, ...) with a concrete `➡️ Recommended:` answer worded so **"yes"** accepts it.
- **Facts are your job, decisions are the user's:** Dispatch a fresh subagent to look up repo/environment facts instead of quizzing the user. Stop when the frontier is empty and confirm shared understanding.

## 3. Sharpen, Search & Delusional Goal Framing (`sharpen`)
- **Search before building:** Check whether an existing library, tool, or upstream pattern already solves the problem before designing custom infrastructure.
- Make the task **deeper, not bigger** by answering four questions before rewriting:
  1. What would a top professional do here that wasn't asked for?
  2. What rawest primary material would they start from instead of digested summaries?
  3. What specific methods and tools would they use?
  4. What independent outside check proves the result is right?
- **Delusional ambition + unfakeable proof:** When an ask is a timid local patch on a target with a strong automated oracle, propose an optional 10x structural framing (*"make it 10x faster"*, *"delete half the module without breaking fixtures"*, *"turn every past bug into a property test"*). **The goal may feel delusional; the done check cannot**—pair it with a frozen pass/fail predicate.
- Rewrite the prompt with goal, pass/fail done check, proof to show, known facts, and constraints (leave out step-by-step *how*); instruct the worker to prototype empirical forks and leave product choices to the user.

## 4. Domain Vocabulary Reframe (`reframe`)
Start from the user's actual files, code, and words when terminology is hand-wavy:
1. If vague, list 2–3 candidate problems with canonical names and observable distinguishing signs; pick the likeliest and say why.
2. Give **8–12 ranked expert terms** (plain meaning, mapped part, verified real project/paper link—cut any citation you cannot confirm—and what it lets you ask an agent for).
3. Borrow from **2–3 neighboring fields** solving the same problem shape; state what carries over and where analogies break.
4. Name missing concerns, then rewrite the description in the precise vocabulary.

## 5. 4-Posture Founder Plan Review (`plan-ceo-review`)
Before locking a major product/architecture plan, pick one explicit scope posture (require approval to change scope):
- **`EXPANSION`:** Build the 10x ideal for ~2x effort; recommend high-leverage expansions enthusiastically.
- **`SELECTIVE`:** Harden current scope; neutrally present expansions with effort/risk; rejected ones move to *Not in Scope*.
- **`HOLD`:** Preserve scope strictly; exhaustively trace failures, edge cases, error paths, tests, and observability.
- **`REDUCTION`:** Strip to minimum viable core; cut only with approval.
- **Prime directives:** Zero silent failures (name error class, trigger, handler, user result, test); trace happy, nil, empty/zero, upstream-error, double-click, back-button, and stale-state paths; apply **concrete harm only** (never invent restrictions without a named harm such as data loss, secret leak, authz/injection, public exposure, or spend).

## 6. Pre-Code Shaping, Vertical Slicing & Expand–Contract (`architect` / `to-tickets`)
- **Shape:** Trace touched systems and sketch **2 distinct shapes** (types, signatures, module depth—see [Codebase Deepen](../codebase-deepen/SKILL.md)). Settle empirical forks with throwaway prototypes (or Arena Mode in [Multi-Agent Orchestration](../multi-agent-orchestration/SKILL.md)); for shared packages/APIs, draft the usage README first.
- **Tracer-bullet vertical slices:** Once design settles, break work into narrow end-to-end vertical tickets cutting every layer (schema, API, UI, tests), each independently demoable/verifiable, sized for **one fresh context window**, with explicit **blocking edges** (a DAG task graph, not a flat list). Every slice must name its **Target-Surface Validation Oracle** (how the agent verifies the real end-to-end consumer without manual human QA); if the probe is missing, make building/wiring it the first blocking slice. Refer to tickets/issues by **title + link**, never bare `#42`.
- **Expand–Contract exception:** For wide mechanical refactors (renaming shared columns/symbols across thousands of call sites), do not force vertical slices—sequence as **Expand** (add new alongside old) → batched **Migrate** tickets (CI green per batch) → **Contract** (delete old once zero callers remain).
