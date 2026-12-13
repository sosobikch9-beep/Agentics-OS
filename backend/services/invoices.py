"""Invoice records (Phase I).

Invoices are local records only. The default provider is ``simulated``: creating
or "paying" an invoice never contacts a payment network, never stores card data
and never moves money. A real provider can implement the same shape later, but
must be explicitly configured and authorised.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from ..database import fetch_all, fetch_one, utc_now


class InvoiceNotFound(LookupError):
    pass


class InvoiceConflict(RuntimeError):
    pass


def _public(row: dict[str, Any]) -> dict[str, Any]:
    try:
        metadata = json.loads(row.get("metadata_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        metadata = {}
    return {
        "id": row["id"],
        "number": row["number"],
        "status": row.get("status", "open"),
        "amount_cents": int(row.get("amount_cents") or 0),
        "currency": row.get("currency", "USD"),
        "period_start": row.get("period_start"),
        "period_end": row.get("period_end"),
        "issued_at": row.get("issued_at"),
        "due_at": row.get("due_at"),
        "paid_at": row.get("paid_at"),
        "provider": row.get("provider", "simulated"),
        "provider_ref": row.get("provider_ref"),
        "simulated": bool(row.get("simulated", 1)),
        "description": row.get("description", ""),
        "metadata": metadata if isinstance(metadata, dict) else {},
        "created_at": row.get("created_at"),
    }


def _next_number(conn, workspace_id: str) -> str:
    row = fetch_one(
        conn,
        "SELECT COUNT(*) AS c FROM invoices WHERE workspace_id = ?",
        (workspace_id,),
    )
    return f"INV-{workspace_id[:6].upper()}-{int((row or {}).get('c') or 0) + 1:04d}"


def create_invoice(
    db,
    workspace_id: str,
    *,
    amount_cents: int,
    currency: str = "USD",
    description: str = "",
    period_start: str | None = None,
    period_end: str | None = None,
    due_at: str | None = None,
    provider: str = "simulated",
    provider_ref: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if amount_cents < 0:
        raise InvoiceConflict("Invoice amount cannot be negative.")
    simulated = provider == "simulated"
    now = utc_now()
    invoice_id = uuid.uuid4().hex
    with db.session() as conn:
        number = _next_number(conn, workspace_id)
        conn.execute(
            """
            INSERT INTO invoices
                (id, workspace_id, number, status, amount_cents, currency,
                 period_start, period_end, issued_at, due_at, provider,
                 provider_ref, simulated, description, metadata_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                invoice_id,
                workspace_id,
                number,
                "simulated" if simulated else "open",
                int(amount_cents),
                currency.strip().upper()[:8] or "USD",
                period_start,
                period_end,
                now,
                due_at,
                provider.strip()[:40] or "simulated",
                provider_ref,
                1 if simulated else 0,
                description[:1000],
                json.dumps(metadata or {}),
                now,
            ),
        )
        row = fetch_one(conn, "SELECT * FROM invoices WHERE id = ?", (invoice_id,))
    assert row is not None
    return _public(row)


def list_invoices(db, workspace_id: str, limit: int = 100) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM invoices WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?",
            (workspace_id, max(1, min(300, int(limit)))),
        )
    return [_public(row) for row in rows]


def get_invoice(db, workspace_id: str, invoice_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM invoices WHERE id = ? AND workspace_id = ?",
            (invoice_id, workspace_id),
        )
    if not row:
        raise InvoiceNotFound("Invoice not found.")
    return _public(row)


def mark_paid(db, workspace_id: str, invoice_id: str, *, provider_ref: str | None = None) -> dict[str, Any]:
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM invoices WHERE id = ? AND workspace_id = ?",
            (invoice_id, workspace_id),
        )
        if not row:
            raise InvoiceNotFound("Invoice not found.")
        if not row.get("simulated"):
            raise InvoiceConflict(
                "This invoice belongs to a non-simulated provider; settle it through that provider."
            )
        if row.get("status") == "paid":
            return _public(row)
        conn.execute(
            "UPDATE invoices SET status = 'paid', paid_at = ?, provider_ref = COALESCE(?, provider_ref) "
            "WHERE id = ? AND workspace_id = ?",
            (now, provider_ref, invoice_id, workspace_id),
        )
        updated = fetch_one(conn, "SELECT * FROM invoices WHERE id = ?", (invoice_id,))
    assert updated is not None
    return _public(updated)


def void_invoice(db, workspace_id: str, invoice_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM invoices WHERE id = ? AND workspace_id = ?",
            (invoice_id, workspace_id),
        )
        if not row:
            raise InvoiceNotFound("Invoice not found.")
        if row.get("status") == "paid":
            raise InvoiceConflict("A paid invoice cannot be voided.")
        conn.execute(
            "UPDATE invoices SET status = 'void' WHERE id = ? AND workspace_id = ?",
            (invoice_id, workspace_id),
        )
        updated = fetch_one(conn, "SELECT * FROM invoices WHERE id = ?", (invoice_id,))
    assert updated is not None
    return _public(updated)


def summary(db, workspace_id: str) -> dict[str, Any]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT status, COUNT(*) AS c, COALESCE(SUM(amount_cents), 0) AS total "
            "FROM invoices WHERE workspace_id = ? GROUP BY status",
            (workspace_id,),
        )
    by_status = {row["status"]: {"count": int(row["c"]), "amount_cents": int(row["total"])} for row in rows}
    return {
        "invoices": sum(item["count"] for item in by_status.values()),
        "by_status": by_status,
        "paid_cents": by_status.get("paid", {}).get("amount_cents", 0),
        "open_cents": by_status.get("open", {}).get("amount_cents", 0),
        "simulated": True,
        "note": "Invoice records are simulated. No payment processor is contacted.",
    }
