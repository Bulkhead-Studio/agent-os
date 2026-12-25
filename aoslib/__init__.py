"""Agent OS (`aos`) zero-dependency repo tools.

Owns: repo contracts, canonical gate hashing/sync, manifest-probed ecosystem checks,
fleet auditing (`doctor`), and Day-0 / adoption scaffolding (`new`, `adopt`).
Excludes: personal secrets, host-specific credentials, and language-locked templates.

Pipeline:
  manifest probe -> contract load -> gate/invariant checks -> structured JSON/CLI scorecard
"""

from __future__ import annotations

__version__ = "1.0.0"
