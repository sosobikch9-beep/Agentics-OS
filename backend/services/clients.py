"""Derived client records for the Command Center and CRM workspace.

Agentics OS does not keep a separate client table. Client identities are
derived from real workspace records: converted leads, service orders and
customer inquiries. Nothing here invents a client or activity; a client exists
only because at least one of those records exists.

All reads are workspace-scoped by the caller.
"""

from __future__ import annotations

from typing import Any

from ..database import fetch_all, fetch_one


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _is_email(value: str) -> bool:
    return "@" in value and "." in value.split("@")[-1]


def _identity(name: str, email: str) -> str:
    """Stable, non-secret client key.

    Email wins when present. Otherwise the normalized name is used. The key is
    only an opaque identifier for routing inside the SPA.
    """

    basis = _clean(email).lower() if _is_email(_clean(email)) else _clean(name).lower()
    if not basis:
        return ""
    import hashlib

    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]


def _merge(
    clients: dict[str, dict[str, Any]],
    *,
    name: str,
    email: str,
    source: str,
    record_id: str | None,
    timestamp: str | None,
    status: str | None = None,
) -> str | None:
    key = _identity(name, email)
    if not key:
        return None
    client = clients.get(key)
    if client is None:
        client = {
            "key": key,
            "name": _clean(name) or _clean(email) or "Unnamed client",
            "email": _clean(email),
            "sources": [],
            "source_counts": {},
            "record_ids": {},
            "last_activity_at": timestamp,
            "statuses": [],
        }
        clients[key] = client
    if source not in client["sources"]:
        client["sources"].append(source)
    client["source_counts"][source] = client["source_counts"].get(source, 0) + 1
    if record_id:
        client["record_ids"].setdefault(source, []).append(record_id)
    if not client.get("email") and _clean(email):
        client["email"] = _clean(email)
    if timestamp and (not client["last_activity_at"] or timestamp > client["last_activity_at"]):
        client["last_activity_at"] = timestamp
    if status and status not in client["statuses"]:
        client["statuses"].append(status)
    return key


def _load_clients(conn, workspace_id: str) -> dict[str, dict[str, Any]]:
    clients: dict[str, dict[str, Any]] = {}

    for row in fetch_all(
        conn,
        """
        SELECT id, name, contact_email, status, stage, updated_at
        FROM leads
        WHERE workspace_id = ? AND (status = 'converted' OR stage = 'converted')
        ORDER BY updated_at DESC
        """,
        (workspace_id,),
    ):
        _merge(
            clients,
            name=row["name"],
            email=_clean(row.get("contact_email")),
            source="lead",
            record_id=row["id"],
            timestamp=row.get("updated_at"),
            status=row.get("status"),
        )

    for row in fetch_all(
        conn,
        """
        SELECT id, customer_name, customer_contact, status, updated_at
        FROM service_orders
        WHERE workspace_id = ?
        ORDER BY updated_at DESC
        """,
        (workspace_id,),
    ):
        contact = _clean(row.get("customer_contact"))
        _merge(
            clients,
            name=row["customer_name"],
            email=contact if _is_email(contact) else "",
            source="service_order",
            record_id=row["id"],
            timestamp=row.get("updated_at"),
            status=row.get("status"),
        )

    for row in fetch_all(
        conn,
        """
        SELECT id, customer_name, customer_email, status, updated_at
        FROM customer_inquiries
        WHERE workspace_id = ?
        ORDER BY updated_at DESC
        """,
        (workspace_id,),
    ):
        _merge(
            clients,
            name=row["customer_name"],
            email=_clean(row.get("customer_email")),
            source="inquiry",
            record_id=row["id"],
            timestamp=row.get("updated_at"),
            status=row.get("status"),
        )
    return clients


def _public(client: dict[str, Any]) -> dict[str, Any]:
    return {
        "key": client["key"],
        "name": client["name"],
        "email": client.get("email") or "",
        "sources": list(client["sources"]),
        "source_counts": dict(client["source_counts"]),
        "last_activity_at": client.get("last_activity_at"),
        "statuses": list(client.get("statuses") or []),
    }


def list_clients(
    db,
    workspace_id: str,
    *,
    q: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    with db.session() as conn:
        clients = _load_clients(conn, workspace_id)
    rows = [_public(client) for client in clients.values()]
    query = _clean(q).lower()
    if query:
        rows = [
            row
            for row in rows
            if query in row["name"].lower() or query in row["email"].lower()
        ]
    rows.sort(
        key=lambda row: (row.get("last_activity_at") or "", row.get("name") or ""),
        reverse=True,
    )
    total = len(rows)
    return {"clients": rows[:limit], "total": total}


def get_client(db, workspace_id: str, key: str) -> dict[str, Any] | None:
    with db.session() as conn:
        clients = _load_clients(conn, workspace_id)
        client = clients.get(key)
        if not client:
            return None

        lead_ids = client["record_ids"].get("lead", [])[:50]
        order_ids = client["record_ids"].get("service_order", [])[:100]
        inquiry_ids = client["record_ids"].get("inquiry", [])[:100]

        leads: list[dict[str, Any]] = []
        for lead_id in lead_ids:
            row = fetch_one(conn, "SELECT * FROM leads WHERE id = ? AND workspace_id = ?", (lead_id, workspace_id))
            if row:
                leads.append(
                    {
                        "id": row["id"],
                        "name": row["name"],
                        "domain": row.get("domain") or "",
                        "industry": row.get("industry") or "",
                        "status": row.get("status"),
                        "stage": row.get("stage"),
                        "score": row.get("score"),
                        "contact_email": row.get("contact_email") or "",
                        "website": row.get("website") or "",
                        "updated_at": row.get("updated_at"),
                    }
                )

        orders: list[dict[str, Any]] = []
        project_ids: list[str] = []
        workflow_ids: list[str] = []
        for order_id in order_ids:
            row = fetch_one(conn, "SELECT * FROM service_orders WHERE id = ? AND workspace_id = ?", (order_id, workspace_id))
            if not row:
                continue
            orders.append(
                {
                    "id": row["id"],
                    "title": row["title"],
                    "service_type": row.get("service_type") or "general",
                    "status": row.get("status"),
                    "priority": row.get("priority"),
                    "deadline_at": row.get("deadline_at"),
                    "approval_status": row.get("approval_status"),
                    "created_at": row.get("created_at"),
                    "updated_at": row.get("updated_at"),
                }
            )
            if row.get("assigned_project_id"):
                project_ids.append(row["assigned_project_id"])
            if row.get("workflow_run_id"):
                workflow_ids.append(row["workflow_run_id"])

        inquiries: list[dict[str, Any]] = []
        for inquiry_id in inquiry_ids:
            row = fetch_one(
                conn,
                "SELECT id, subject, channel, status, urgency, category, created_at FROM customer_inquiries WHERE id = ? AND workspace_id = ?",
                (inquiry_id, workspace_id),
            )
            if row:
                inquiries.append(dict(row))

        projects: list[dict[str, Any]] = []
        for project_id in dict.fromkeys(project_ids):
            row = fetch_one(
                conn,
                "SELECT id, title, status, owner_agent_id, created_at, updated_at FROM projects WHERE id = ? AND workspace_id = ?",
                (project_id, workspace_id),
            )
            if row:
                projects.append(dict(row))

        workflows: list[dict[str, Any]] = []
        for run_id in dict.fromkeys(workflow_ids):
            row = fetch_one(
                conn,
                "SELECT id, name, workflow_type, status, created_at, completed_at FROM workflow_runs WHERE id = ? AND workspace_id = ?",
                (run_id, workspace_id),
            )
            if row:
                workflows.append(dict(row))

        evidence = []
        if order_ids:
            placeholders = ",".join("?" for _ in order_ids)
            evidence = [
                dict(row)
                for row in fetch_all(
                    conn,
                    f"""
                    SELECT id, service_order_id, evidence_type, title, verification_status, qa_result, created_at
                    FROM delivery_evidence
                    WHERE workspace_id = ? AND service_order_id IN ({placeholders})
                    ORDER BY created_at DESC LIMIT 50
                    """,
                    (workspace_id, *order_ids),
                )
            ]

        approvals = []
        if order_ids:
            placeholders = ",".join("?" for _ in order_ids)
            approvals = [
                dict(row)
                for row in fetch_all(
                    conn,
                    f"""
                    SELECT id, service_order_id, decision, note, decided_by, created_at
                    FROM delivery_approvals
                    WHERE workspace_id = ? AND service_order_id IN ({placeholders})
                    ORDER BY created_at DESC LIMIT 50
                    """,
                    (workspace_id, *order_ids),
                )
            ]

        related_ids = [*lead_ids, *order_ids, *inquiry_ids]
        activity: list[dict[str, Any]] = []
        if related_ids:
            clauses = " OR ".join("metadata LIKE ?" for _ in related_ids)
            params: list[Any] = [workspace_id]
            params.extend(f"%{record_id}%" for record_id in related_ids)
            activity = [
                dict(row)
                for row in fetch_all(
                    conn,
                    f"""
                    SELECT id, type, message, created_at
                    FROM activities
                    WHERE workspace_id = ? AND ({clauses})
                    ORDER BY id DESC LIMIT 30
                    """,
                    tuple(params),
                )
            ]

        knowledge = [
            dict(row)
            for row in fetch_all(
                conn,
                """
                SELECT id, kind, title, content, approved, updated_at
                FROM leadflow_knowledge_items
                WHERE workspace_id = ? AND approved = 1
                ORDER BY updated_at DESC LIMIT 20
                """,
                (workspace_id,),
            )
        ]

    return {
        "client": _public(client),
        "profile": {
            "name": client["name"],
            "email": client.get("email") or "",
            "sources": list(client["sources"]),
            "statuses": list(client.get("statuses") or []),
            "last_activity_at": client.get("last_activity_at"),
        },
        "leads": leads,
        "projects": projects,
        "service_orders": orders,
        "inquiries": inquiries,
        "workflows": workflows,
        "evidence": evidence,
        "approvals": approvals,
        "activity": activity,
        "knowledge": knowledge,
    }


def search_workspace(db, workspace_id: str, query: str, *, limit: int = 8) -> dict[str, Any]:
    """Workspace-scoped global search for the Command Center header."""

    text = _clean(query)
    if len(text) < 2:
        return {"query": text, "groups": {}, "total": 0}
    like = f"%{text.lower()}%"
    groups: dict[str, list[dict[str, Any]]] = {}

    client_matches = list_clients(db, workspace_id, q=text, limit=limit)["clients"]
    groups["clients"] = [
        {
            "key": row["key"],
            "name": row["name"],
            "email": row["email"],
            "sublabel": ", ".join(row["sources"]),
        }
        for row in client_matches
    ]

    with db.session() as conn:
        groups["leads"] = [
            {
                "id": row["id"],
                "name": row["name"],
                "sublabel": f"{row.get('stage') or 'lead'} · {row.get('domain') or 'no domain'}",
            }
            for row in fetch_all(
                conn,
                """
                SELECT id, name, stage, domain FROM leads
                WHERE workspace_id = ? AND (LOWER(name) LIKE ? OR LOWER(COALESCE(domain,'')) LIKE ? OR LOWER(COALESCE(contact_email,'')) LIKE ?)
                ORDER BY updated_at DESC LIMIT ?
                """,
                (workspace_id, like, like, like, limit),
            )
        ]

        groups["projects"] = [
            {
                "id": row["id"],
                "name": row["title"],
                "sublabel": f"project · {row.get('status') or 'new'}",
            }
            for row in fetch_all(
                conn,
                """
                SELECT id, title, status FROM projects
                WHERE workspace_id = ? AND LOWER(title) LIKE ?
                ORDER BY updated_at DESC LIMIT ?
                """,
                (workspace_id, like, limit),
            )
        ]

        groups["service_orders"] = [
            {
                "id": row["id"],
                "name": row["title"],
                "sublabel": f"service · {row.get('status') or 'requested'} · {row.get('customer_name') or ''}",
            }
            for row in fetch_all(
                conn,
                """
                SELECT id, title, status, customer_name FROM service_orders
                WHERE workspace_id = ? AND (LOWER(title) LIKE ? OR LOWER(customer_name) LIKE ?)
                ORDER BY updated_at DESC LIMIT ?
                """,
                (workspace_id, like, like, limit),
            )
        ]

        groups["inquiries"] = [
            {
                "id": row["id"],
                "name": row.get("subject") or "Customer inquiry",
                "sublabel": f"inquiry · {row.get('status') or 'new'} · {row.get('customer_name') or ''}",
            }
            for row in fetch_all(
                conn,
                """
                SELECT id, subject, status, customer_name FROM customer_inquiries
                WHERE workspace_id = ? AND (LOWER(COALESCE(subject,'')) LIKE ? OR LOWER(customer_name) LIKE ? OR LOWER(COALESCE(customer_email,'')) LIKE ?)
                ORDER BY updated_at DESC LIMIT ?
                """,
                (workspace_id, like, like, like, limit),
            )
        ]

        groups["agents"] = [
            {
                "id": row["id"],
                "name": row["name"],
                "sublabel": f"agent · {row.get('title') or 'specialist'}",
            }
            for row in fetch_all(
                conn,
                """
                SELECT id, name, title FROM agents
                WHERE (LOWER(name) LIKE ? OR LOWER(title) LIKE ?)
                ORDER BY sort_order, name LIMIT ?
                """,
                (like, like, limit),
            )
        ]

    groups = {name: items for name, items in groups.items() if items}
    return {
        "query": text,
        "groups": groups,
        "total": sum(len(items) for items in groups.values()),
    }
