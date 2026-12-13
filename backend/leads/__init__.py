"""Lead generation and CRM business logic (v0.2).

This package is intentionally separate from the legacy task/agent modules so
lead discovery can evolve without changing the core operating-system flow.
External providers are opt-in and never fabricate data: when a provider is not
configured or a request fails, callers receive an explicit error or an empty
result with evidence instead of invented fields.
"""

from __future__ import annotations
