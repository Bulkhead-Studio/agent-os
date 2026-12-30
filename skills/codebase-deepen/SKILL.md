---
name: codebase-deepen
description: Deep-module architecture refactoring and domain modeling using Ousterhout vocabulary (module, interface, depth, seam, adapter, leverage, locality), git-hotspot scoping, the deletion test, and lazy GLOSSARY.md modeling. Use when untangling shallow modules, improving AI navigability, or sharpening domain seams.
---

# Codebase Deepen & Domain Modeling

Turn shallow, scattered wrappers into **deep modules** (small interface, rich implementation, clean seam, testable through the interface) so both humans and agents navigate and test changes locally.

## 1. Shared Deep-Module Vocabulary
Use these terms consistently—do not drift into vague synonyms (*component*, *service*, *boundary*):
- **Module:** Scale-agnostic unit with an interface and implementation (function, class, package, or slice).
- **Interface:** Everything a caller must know to use the module right (types, invariants, ordering, errors, config, perf)—not just the type signature.
- **Depth:** Behavior exercised per unit of interface a caller or test must learn (**deep** = small interface + rich behavior; **shallow** = pass-through wrapper whose interface rivals its body).
- **Seam:** Location where behavior can be substituted without editing callers (e.g., for testing or swapping adapters).
- **Adapter:** Concrete implementation satisfying an interface at a seam. **One adapter = hypothetical seam; two = real.**
- **Leverage / Locality:** Leverage = one implementation paying back across N callers/tests; Locality = bugs, changes, and verification stay concentrated in one module.

## 2. Hotspot-Scoped Deepening Scan (YAGNI)
Deepening pays off most where code actually changes:
1. If the user named a subsystem or pain point, start there. Otherwise walk `git log --oneline` to locate **churn hotspots** first—skip cold, stable code unless asked.
2. Read `GLOSSARY.md` (or `GLOSSARY-MAP.md` for multi-context repos) and root `DECISIONS.md` so you respect ubiquitous terms and do not re-litigate settled choices.
3. Explore in a fresh subagent for concrete friction:
   - Understanding one concept requires bouncing across many tiny pass-through files.
   - Shallow wrappers whose interface is as complex as the implementation.
   - Pure helpers extracted solely for unit testing while real bugs hide in how callers wire them (broken locality).
   - Tightly coupled modules leaking internals across seams, or code untestable through its real interface (*the interface is the test surface*).
4. **Apply the Deletion Test:** Ask of any suspected shallow layer—*"would deleting or inlining this concentrate complexity cleanly, or just scatter it?"* Keep only candidates where collapsing concentrates complexity.

## 3. Present Candidates & Grill Before Refactoring
- Present ranked deepening candidates (for 3+ options, render a compact inline visual if your harness supports it—e.g., `html_render` in T3 Code—or a Markdown table / temp HTML report; never commit throwaway report files).
- Each candidate names: touched hotspot files, current shallow friction, proposed deep interface & seam, deletion-test verdict, and exact test seam proving zero behavior regression.
- Once the user picks a candidate, settle any open interface/seam choices via frontier grilling in [Deep Frame](../deep-frame/SKILL.md) before editing code (or sequence wide call-site migrations as Expand–Contract).

## 4. Lazy Ubiquitous Domain Modeling (`GLOSSARY.md`)
- Challenge overloaded or ambiguous domain terms actively during design; invent edge cases until the term crystallizes.
- Create `GLOSSARY.md` (or `GLOSSARY-MAP.md` pointing to bounded-context glossaries) **lazily**—only when real domain terms settle, never as upfront boilerplate. Record durable architectural choices in root `DECISIONS.md`.
