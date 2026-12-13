"""Billing provider abstraction.

Only the simulated provider ships today. It never contacts a payment network,
never stores card data, and labels every event ``simulated``. Real providers can
implement the same interface later without changing route or workspace code.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol

from ..config import get_config


@dataclass(frozen=True)
class BillingResult:
    provider: str
    status: str
    reference: str
    simulated: bool


class BillingProvider(Protocol):
    name: str

    def charge(self, *, workspace_id: str, amount_cents: int, currency: str, description: str) -> BillingResult: ...


class SimulatedBillingProvider:
    """Local no-network provider used for development and QA."""

    name = "simulated"

    def charge(self, *, workspace_id: str, amount_cents: int, currency: str, description: str) -> BillingResult:
        return BillingResult(
            provider=self.name,
            status="simulated",
            reference=f"sim_{uuid.uuid4().hex[:20]}",
            simulated=True,
        )


def get_billing_provider(mode: str | None = None) -> BillingProvider:
    configured = (mode or get_config().billing_mode or "simulated").lower()
    if configured != "simulated":
        raise ValueError(
            f"Billing mode '{configured}' is not implemented. Only simulated billing is available."
        )
    return SimulatedBillingProvider()


def billing_status() -> dict:
    mode = (get_config().billing_mode or "simulated").lower()
    return {
        "mode": mode,
        "provider": "simulated" if mode == "simulated" else mode,
        "simulated": mode == "simulated",
        "message": (
            "Simulated billing is active. No real payments are processed and no card data is stored."
            if mode == "simulated"
            else "This billing mode is not implemented."
        ),
    }
