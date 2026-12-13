"""Workspace-scoped lead generation, enrichment, qualification, and outreach.

Every SQL statement in this module filters on ``workspace_id``. External calls
are delegated to the provider classes in :mod:`backend.leads.providers`; this
module stores only what those providers (or the operator) actually returned.
Outreach is draft-only: approving a draft records a decision and never sends a
message.
"""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any
from urllib.parse import urlparse

from ..database import Database, fetch_all, fetch_one, utc_now
from ..services.activity import log_activity
from ..services.llm import LLMError, LLMProvider
from ..tenancy import new_id
from .providers import (
    ProviderUnavailable,
    available_providers,
    get_discovery_provider,
    get_enrichment_provider,
)
from .qualification import ai_qualification, heuristic_qualification
from .serializers import (
    campaign_public,
    enrichment_public,
    lead_public,
    outreach_public,
    qualification_public,
    source_public,
)


class LeadNotFound(LookupError):
    pass


class CampaignNotFound(LookupError):
    pass


class DraftNotFound(LookupError):
    pass


class DuplicateError(RuntimeError):
    pass


LEAD_FIELDS = (
    "legal_name",
    "domain",
    "website",
    "industry",
    "country",
    "region",
    "city",
    "source_url",
    "verification_status",
    "verified_at",
    "contact_email",
    "contact_phone",
    "contact_name",
    "contact_role",
    "contact_source",
    "contact_verified",
    "status",
    "stage",
    "owner_agent_id",
    "notes",
)

ENRICHMENT_FIELDS = {
    "legal_name",
    "domain",
    "website",
    "industry",
    "country",
    "region",
    "city",
    "description",
    "contact_email",
    "contact_phone",
    "contact_name",
    "contact_role",
}

CSV_FIELDS = {
    "name",
    "legal_name",
    "website",
    "domain",
    "industry",
    "country",
    "region",
    "city",
    "description",
    "contact_email",
    "contact_phone",
    "contact_name",
    "contact_role",
    "source_url",
}

CSV_ALIASES = {
    "business": "name",
    "business_name": "name",
    "company": "name",
    "company_name": "name",
    "organization": "name",
    "organisation": "name",
    "website_url": "website",
    "url": "source_url",
    "web": "website",
    "email": "contact_email",
    "phone": "contact_phone",
    "telephone": "contact_phone",
    "contact": "contact_name",
    "contact_person": "contact_name",
    "role": "contact_role",
    "job_title": "contact_role",
}


def _as_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if hasattr(value, "model_dump"):
        return value.model_dump()
    return dict(value)


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _json_text(value: Any, fallback: str = "{}") -> str:
    if value is None:
        return fallback
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


def normalize_domain(value: str | None) -> str | None:
    """Normalize a domain or URL for duplicate comparison.

    ``https://www.Example.com/path?x=1`` and ``example.com`` both become
    ``example.com``. Nothing is guessed when the input is empty.
    """

    text = _clean_text(value)
    if not text:
        return None
    text = text.casefold()
    text = re.sub(r"^[a-z][a-z0-9+.-]*://", "", text)
    text = text.split("/", 1)[0]
    text = text.split("?", 1)[0]
    text = text.split("#", 1)[0]
    text = text.split("@", 1)[-1]
    if text.startswith("["):
        return None
    text = text.split(":", 1)[0]
    text = text.strip().strip(".")
    if text.startswith("www."):
        text = text[4:]
    return text or None


def normalize_name(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def _normalize_country(value: str | None) -> str:
    return re.sub(r"\s+", " ", str(value or "").casefold()).strip()


def _lead_row(conn, workspace_id: str, lead_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        "SELECT * FROM leads WHERE id = ? AND workspace_id = ?",
        (lead_id, workspace_id),
    )
    if not row:
        raise LeadNotFound("Lead not found.")
    return row


def _campaign_row(conn, workspace_id: str, campaign_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT c.*,
               (SELECT COUNT(*) FROM campaign_leads cl
                WHERE cl.campaign_id = c.id AND cl.workspace_id = c.workspace_id) AS lead_count
        FROM campaigns c
        WHERE c.id = ? AND c.workspace_id = ?
        """,
        (campaign_id, workspace_id),
    )
    if not row:
        raise CampaignNotFound("Campaign not found.")
    return row


def _log_lead_activity(
    conn,
    workspace_id: str,
    lead_id: str,
    activity_type: str,
    message: str,
    *,
    metadata: dict[str, Any] | None = None,
    agent_id: str | None = None,
) -> None:
    payload = dict(metadata or {})
    conn.execute(
        """
        INSERT INTO lead_activities
            (workspace_id, lead_id, type, message, metadata_json, agent_id, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            workspace_id,
            lead_id,
            activity_type,
            message,
            json.dumps(payload, ensure_ascii=False, default=str),
            agent_id,
            utc_now(),
        ),
    )
    log_activity(
        conn,
        activity_type,
        message,
        agent_id=agent_id,
        metadata={"lead_id": lead_id, **payload},
        workspace_id=workspace_id,
    )


def _lead_public_with_duplicate_flag(conn, workspace_id: str, row: dict[str, Any]) -> dict[str, Any]:
    flagged = fetch_one(
        conn,
        """
        SELECT 1 AS found FROM lead_duplicates
        WHERE workspace_id = ? AND (lead_id = ? OR duplicate_id = ?) LIMIT 1
        """,
        (workspace_id, row["id"], row["id"]),
    )
    return lead_public(row, is_duplicate=flagged is not None)


# ---------------------------------------------------------------------------
# Leads
# ---------------------------------------------------------------------------


def find_duplicates(
    workspace_id: str,
    conn,
    *,
    domain: str | None = None,
    name: str | None = None,
    country: str | None = None,
    exclude_id: str | None = None,
) -> list[dict[str, Any]]:
    """Find existing leads matching a normalized domain or name + country."""

    normalized_domain = normalize_domain(domain)
    matches: list[dict[str, Any]] = []
    seen: set[str] = set()

    if normalized_domain:
        rows = fetch_all(
            conn,
            "SELECT * FROM leads WHERE workspace_id = ? AND domain = ? ORDER BY created_at",
            (workspace_id, normalized_domain),
        )
        for row in rows:
            if exclude_id and row["id"] == exclude_id:
                continue
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            matches.append(
                {
                    "lead_id": row["id"],
                    "name": row["name"],
                    "domain": row.get("domain"),
                    "country": row.get("country"),
                    "score": 100,
                    "reason": f'Same normalized domain "{normalized_domain}".',
                }
            )

    if not matches and normalize_name(name):
        wanted_name = normalize_name(name)
        wanted_country = _normalize_country(country)
        rows = fetch_all(
            conn,
            "SELECT * FROM leads WHERE workspace_id = ? ORDER BY created_at",
            (workspace_id,),
        )
        for row in rows:
            if exclude_id and row["id"] == exclude_id:
                continue
            if normalize_name(row.get("name")) != wanted_name:
                continue
            if _normalize_country(row.get("country")) != wanted_country:
                continue
            seen.add(row["id"])
            matches.append(
                {
                    "lead_id": row["id"],
                    "name": row["name"],
                    "domain": row.get("domain"),
                    "country": row.get("country"),
                    "score": 90,
                    "reason": (
                        "Same normalized name "
                        f'"{wanted_name}" and country '
                        f'"{country or "(none)"}".'
                    ),
                }
            )

    matches.sort(key=lambda item: (-int(item["score"]), item["lead_id"]))
    return matches


def _record_duplicates(
    conn,
    workspace_id: str,
    lead_id: str,
    matches: list[dict[str, Any]],
) -> None:
    now = utc_now()
    for match in matches:
        existing = fetch_one(
            conn,
            """
            SELECT id FROM lead_duplicates
            WHERE workspace_id = ? AND lead_id = ? AND duplicate_id = ?
            """,
            (workspace_id, lead_id, match["lead_id"]),
        )
        if existing:
            continue
        conn.execute(
            """
            INSERT INTO lead_duplicates
                (id, workspace_id, lead_id, duplicate_id, score, reason, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_id(),
                workspace_id,
                lead_id,
                match["lead_id"],
                int(match["score"]),
                match["reason"],
                now,
            ),
        )


def _insert_lead(
    conn,
    workspace_id: str,
    data: dict[str, Any],
    *,
    source_id: str | None = None,
    source_type: str = "manual",
    activity_type: str = "lead.created",
    activity_message: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    data = dict(data or {})
    name = _clean_text(data.get("name"))
    if not name:
        raise ValueError("Lead name is required.")

    now = utc_now()
    lead_id = new_id()
    website = _clean_text(data.get("website"))
    domain = normalize_domain(data.get("domain") or website)
    description = _clean_text(data.get("description")) or ""
    verification_status = _clean_text(data.get("verification_status")) or "unverified"
    status = _clean_text(data.get("status")) or "new"
    stage = _clean_text(data.get("stage")) or "discovered"
    effective_source_type = _clean_text(source_type) or "manual"

    values = (
        lead_id,
        workspace_id,
        name,
        _clean_text(data.get("legal_name")),
        domain,
        website,
        _clean_text(data.get("industry")),
        _clean_text(data.get("country")),
        _clean_text(data.get("region")),
        _clean_text(data.get("city")),
        description,
        source_id,
        effective_source_type,
        _clean_text(data.get("source_url")),
        verification_status,
        _clean_text(data.get("verified_at")),
        _clean_text(data.get("contact_email")),
        _clean_text(data.get("contact_phone")),
        _clean_text(data.get("contact_name")),
        _clean_text(data.get("contact_role")),
        _clean_text(data.get("contact_source")),
        1 if data.get("contact_verified") else 0,
        status,
        stage,
        _clean_text(data.get("owner_agent_id")),
        data.get("score") if isinstance(data.get("score"), int) else None,
        _clean_text(data.get("score_mode")),
        _clean_text(data.get("notes")) or "",
        now,
        now,
    )
    conn.execute(
        """
        INSERT INTO leads (
            id, workspace_id, name, legal_name, domain, website, industry,
            country, region, city, description, source_id, source_type,
            source_url, verification_status, verified_at, contact_email,
            contact_phone, contact_name, contact_role, contact_source,
            contact_verified, status, stage, owner_agent_id, score, score_mode,
            notes, created_at, updated_at
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
        """,
        values,
    )

    matches = find_duplicates(
        workspace_id,
        conn,
        domain=domain,
        name=name,
        country=data.get("country"),
        exclude_id=lead_id,
    )
    _record_duplicates(conn, workspace_id, lead_id, matches)

    row = fetch_one(
        conn,
        "SELECT * FROM leads WHERE id = ? AND workspace_id = ?",
        (lead_id, workspace_id),
    )
    assert row is not None

    message = activity_message or f'Lead "{name}" created from {effective_source_type}.'
    _log_lead_activity(
        conn,
        workspace_id,
        lead_id,
        activity_type,
        message,
        metadata={
            "source_type": effective_source_type,
            "is_duplicate": bool(matches),
            "duplicate_count": len(matches),
        },
    )
    return row, matches


def create_lead(
    db: Database,
    workspace_id: str,
    data: dict[str, Any],
    *,
    source_id: str | None = None,
    source_type: str | None = None,
) -> dict[str, Any]:
    payload = _as_dict(data)
    effective_source = source_type or _clean_text(payload.get("source_type")) or "manual"
    with db.session() as conn:
        row, matches = _insert_lead(
            conn,
            workspace_id,
            payload,
            source_id=source_id,
            source_type=effective_source,
        )
        return lead_public(row, is_duplicate=bool(matches))


def get_lead(db: Database, workspace_id: str, lead_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = _lead_row(conn, workspace_id, lead_id)
        return _lead_public_with_duplicate_flag(conn, workspace_id, row)


def record_lead_activity(
    db: Database,
    workspace_id: str,
    lead_id: str,
    activity_type: str,
    message: str,
    *,
    metadata: dict[str, Any] | None = None,
    agent_id: str | None = None,
) -> dict[str, Any]:
    """Record a workspace-scoped lead activity (public, additive helper)."""

    with db.session() as conn:
        _lead_row(conn, workspace_id, lead_id)
        _log_lead_activity(
            conn,
            workspace_id,
            lead_id,
            activity_type,
            message,
            metadata=metadata,
            agent_id=agent_id,
        )
    return {
        "lead_id": lead_id,
        "activity_type": activity_type,
        "message": message,
        "recorded": True,
    }


def list_leads(
    db: Database,
    workspace_id: str,
    filters: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    filters = filters or {}
    where = ["l.workspace_id = ?"]
    params: list[Any] = [workspace_id]

    query = _clean_text(filters.get("q"))
    if query:
        like = f"%{query.casefold()}%"
        where.append(
            "(LOWER(l.name) LIKE ? OR LOWER(COALESCE(l.domain, '')) LIKE ? "
            "OR LOWER(COALESCE(l.industry, '')) LIKE ? OR LOWER(l.description) LIKE ?)"
        )
        params.extend([like, like, like, like])
    for field in ("stage", "status", "verification_status", "source_type"):
        value = _clean_text(filters.get(field))
        if value:
            where.append(f"l.{field} = ?")
            params.append(value)
    if filters.get("min_score") is not None:
        where.append("l.score >= ?")
        params.append(int(filters["min_score"]))
    if filters.get("max_score") is not None:
        where.append("l.score <= ?")
        params.append(int(filters["max_score"]))
    campaign_id = _clean_text(filters.get("campaign_id"))
    if campaign_id:
        where.append(
            "EXISTS (SELECT 1 FROM campaign_leads cl WHERE cl.workspace_id = l.workspace_id "
            "AND cl.lead_id = l.id AND cl.campaign_id = ?)"
        )
        params.append(campaign_id)

    limit = max(1, min(int(filters.get("limit", 100) or 100), 300))
    offset = max(0, int(filters.get("offset", 0) or 0))
    sql = f"""
        SELECT l.*, EXISTS(
            SELECT 1 FROM lead_duplicates d
            WHERE d.workspace_id = l.workspace_id
              AND (d.lead_id = l.id OR d.duplicate_id = l.id)
        ) AS is_duplicate
        FROM leads l
        WHERE {' AND '.join(where)}
        ORDER BY l.created_at DESC, l.id DESC
        LIMIT ? OFFSET ?
    """
    with db.session() as conn:
        rows = fetch_all(conn, sql, tuple(params + [limit, offset]))
        return [
            lead_public(row, is_duplicate=bool(row.get("is_duplicate")))
            for row in rows
        ]


def update_lead(
    db: Database,
    workspace_id: str,
    lead_id: str,
    updates: dict[str, Any],
) -> dict[str, Any]:
    updates = _as_dict(updates)
    allowed = set(LEAD_FIELDS) | {"name", "description", "domain", "website"}
    changes = {key: value for key, value in updates.items() if key in allowed}
    if not changes:
        raise ValueError("No fields to update.")
    if "name" in changes and not _clean_text(changes["name"]):
        raise ValueError("Lead name cannot be empty.")

    with db.session() as conn:
        current = _lead_row(conn, workspace_id, lead_id)
        now = utc_now()
        assignments: dict[str, Any] = {}

        for key, value in changes.items():
            if key == "name":
                assignments[key] = _clean_text(value)
            elif key == "description":
                assignments[key] = _clean_text(value) or ""
            elif key in ("domain", "website"):
                assignments[key] = _clean_text(value)
            elif key in (
                "contact_email",
                "contact_phone",
                "contact_name",
                "contact_role",
            ):
                assignments[key] = _clean_text(value)
                assignments["contact_verified"] = 0
            elif key == "contact_verified":
                assignments[key] = 1 if value else 0
            elif key == "verification_status":
                assignments[key] = _clean_text(value) or "unverified"
            elif key == "notes":
                assignments[key] = _clean_text(value) or ""
            else:
                assignments[key] = _clean_text(value)

        if "domain" in assignments:
            assignments["domain"] = normalize_domain(assignments["domain"])
        elif "website" in assignments and assignments.get("website"):
            assignments["domain"] = normalize_domain(assignments["website"])

        if assignments.get("verification_status") == "verified_public_source":
            assignments.setdefault("verified_at", now)
        elif assignments.get("verification_status") in (
            "unverified",
            "simulated",
        ) and "verified_at" not in assignments:
            assignments["verified_at"] = None

        assignments["updated_at"] = now
        columns = ", ".join(f"{key} = ?" for key in assignments)
        conn.execute(
            f"UPDATE leads SET {columns} WHERE id = ? AND workspace_id = ?",
            (*assignments.values(), lead_id, workspace_id),
        )
        row = _lead_row(conn, workspace_id, lead_id)
        _log_lead_activity(
            conn,
            workspace_id,
            lead_id,
            "lead.updated",
            f'Lead "{row["name"]}" was updated.',
            metadata={"fields": sorted(assignments.keys())},
        )
        return _lead_public_with_duplicate_flag(conn, workspace_id, row)


def delete_lead(db: Database, workspace_id: str, lead_id: str) -> bool:
    with db.session() as conn:
        row = _lead_row(conn, workspace_id, lead_id)
        conn.execute(
            "DELETE FROM leads WHERE id = ? AND workspace_id = ?",
            (lead_id, workspace_id),
        )
        log_activity(
            conn,
            "lead.deleted",
            f'Lead "{row["name"]}" was deleted.',
            metadata={"lead_id": lead_id},
            workspace_id=workspace_id,
        )
    return True


# ---------------------------------------------------------------------------
# CSV import
# ---------------------------------------------------------------------------


def _map_csv_header(header: str) -> str | None:
    key = re.sub(r"[^a-z0-9]+", "_", str(header or "").strip().casefold()).strip("_")
    key = CSV_ALIASES.get(key, key)
    return key if key in CSV_FIELDS else None


def import_csv(
    db: Database,
    workspace_id: str,
    csv_text: str,
    *,
    source_name: str = "csv-import",
) -> dict[str, Any]:
    """Import rows from a CSV string. Blank rows are skipped, not invented."""

    try:
        reader = csv.DictReader(io.StringIO(str(csv_text).lstrip("\ufeff")))
        fieldnames = reader.fieldnames or []
        mapping = {
            header: _map_csv_header(header)
            for header in fieldnames
            if header is not None
        }
        valid_rows: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []

        for row_number, raw in enumerate(reader, start=2):
            mapped: dict[str, Any] = {}
            for header, target in mapping.items():
                if not target:
                    continue
                value = _clean_text(raw.get(header))
                if value is not None:
                    mapped[target] = value

            if not mapped:
                continue
            if not _clean_text(mapped.get("name")):
                errors.append(
                    {"row": row_number, "error": "Missing required name column value."}
                )
                continue
            valid_rows.append(mapped)
    except (csv.Error, UnicodeError) as exc:
        raise ValueError(f"CSV could not be parsed: {exc}") from exc

    if not fieldnames:
        return {
            "created": 0,
            "duplicates": 0,
            "errors": [{"row": 0, "error": "CSV has no header row."}],
            "leads": [],
            "source": None,
        }
    if not valid_rows:
        return {
            "created": 0,
            "duplicates": 0,
            "errors": errors,
            "leads": [],
            "source": None,
        }

    with db.session() as conn:
        source_id = new_id()
        now = utc_now()
        conn.execute(
            """
            INSERT INTO lead_sources
                (id, workspace_id, name, provider, query, external_id, url,
                 retrieved_at, raw_reference, created_at)
            VALUES (?, ?, ?, 'csv', '', NULL, NULL, ?, ?, ?)
            """,
            (
                source_id,
                workspace_id,
                _clean_text(source_name) or "csv-import",
                now,
                json.dumps({"rows": len(valid_rows)}, ensure_ascii=False),
                now,
            ),
        )

        leads: list[dict[str, Any]] = []
        duplicate_count = 0
        for data in valid_rows:
            try:
                row, matches = _insert_lead(
                    conn,
                    workspace_id,
                    data,
                    source_id=source_id,
                    source_type="csv",
                    activity_type="lead.imported",
                    activity_message=f'Lead "{data["name"]}" imported from CSV.',
                )
            except ValueError as exc:
                errors.append({"row": None, "error": str(exc)})
                continue
            if matches:
                duplicate_count += 1
            leads.append(lead_public(row, is_duplicate=bool(matches)))

        source = fetch_one(
            conn,
            "SELECT * FROM lead_sources WHERE id = ? AND workspace_id = ?",
            (source_id, workspace_id),
        )
        log_activity(
            conn,
            "leads.imported",
            f"CSV import finished: {len(leads)} lead(s) created, "
            f"{duplicate_count} duplicate(s) flagged.",
            metadata={
                "source_name": source_name,
                "created": len(leads),
                "duplicates": duplicate_count,
                "errors": len(errors),
            },
            workspace_id=workspace_id,
        )
        return {
            "created": len(leads),
            "duplicates": duplicate_count,
            "errors": errors,
            "leads": leads,
            "source": source_public(source) if source else None,
        }


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def _business_value(business: Any, key: str) -> Any:
    if isinstance(business, dict):
        return business.get(key)
    return getattr(business, key, None)


async def discover_leads(
    db: Database,
    workspace_id: str,
    provider_name: str,
    query: str,
    limit: int,
    settings: dict[str, Any] | None,
) -> dict[str, Any]:
    """Run a discovery provider and store only the results it returned."""

    provider = get_discovery_provider(provider_name, settings)
    if not provider.configured(settings):
        raise ProviderUnavailable(
            f"Discovery provider '{provider.name}' is not configured."
        )

    results = await provider.search(query, limit=limit, settings=settings)
    results = list(results or [])
    warnings: list[str] = []
    if provider.name == "manual":
        warnings.append("Manual discovery performs no external search; no leads were created.")

    source_row: dict[str, Any] | None = None
    source_id: str | None = None
    if results or provider.name != "manual":
        urls: list[str] = []
        for business in results:
            url = _clean_text(_business_value(business, "source_url"))
            if url and url not in urls:
                urls.append(url)
        with db.session() as conn:
            source_id = new_id()
            now = utc_now()
            conn.execute(
                """
                INSERT INTO lead_sources
                    (id, workspace_id, name, provider, query, external_id, url,
                     retrieved_at, raw_reference, verification_status, created_at)
                VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, 'unverified', ?)
                """,
                (
                    source_id,
                    workspace_id,
                    f"{provider.name}: {query}"[:300],
                    provider.name,
                    query,
                    urls[0] if urls else None,
                    now,
                    json.dumps(
                        {
                            "urls": urls,
                            "found": len(results),
                            "provider": provider.name,
                            "query": query,
                            "retrieved_at": now,
                            "verification_status": "unverified",
                        },
                        ensure_ascii=False,
                    ),
                    now,
                ),
            )
            source_row = fetch_one(
                conn,
                "SELECT * FROM lead_sources WHERE id = ? AND workspace_id = ?",
                (source_id, workspace_id),
            )

    leads: list[dict[str, Any]] = []
    duplicate_count = 0
    skipped = 0
    missing_source_url = 0
    with db.session() as conn:
        for business in results:
            name = _clean_text(_business_value(business, "name"))
            if not name:
                skipped += 1
                continue
            data: dict[str, Any] = {
                "name": name,
                "legal_name": _clean_text(_business_value(business, "legal_name")),
                "domain": _clean_text(_business_value(business, "domain")),
                "website": _clean_text(_business_value(business, "website")),
                "industry": _clean_text(_business_value(business, "industry")),
                "country": _clean_text(_business_value(business, "country")),
                "region": _clean_text(_business_value(business, "region")),
                "city": _clean_text(_business_value(business, "city")),
                "description": _clean_text(_business_value(business, "description")) or "",
                "source_url": _clean_text(_business_value(business, "source_url")),
                "contact_email": _clean_text(_business_value(business, "contact_email")),
                "contact_phone": _clean_text(_business_value(business, "contact_phone")),
                "contact_name": _clean_text(_business_value(business, "contact_name")),
                "contact_role": _clean_text(_business_value(business, "contact_role")),
                "verification_status": "unverified",
            }
            if any(
                data.get(field)
                for field in ("contact_email", "contact_phone", "contact_name", "contact_role")
            ):
                data["contact_source"] = provider.name
            row, matches = _insert_lead(
                conn,
                workspace_id,
                data,
                source_id=source_id,
                source_type="discovery",
                activity_type="lead.discovered",
                activity_message=(
                    f'Lead "{name}" discovered via {provider.name} for query "{query}".'
                ),
            )
            if matches:
                duplicate_count += 1
            if not data.get("source_url"):
                missing_source_url += 1
            leads.append(lead_public(row, is_duplicate=bool(matches)))

        if skipped:
            warnings.append(f"{skipped} result(s) without a business name were skipped.")
        if missing_source_url:
            warnings.append(
                f"{missing_source_url} discovered lead(s) had no result URL; "
                "their provider source record is still linked by source_id."
            )
        if not results:
            warnings.append("The provider returned no results.")
        if skipped or not results or provider.name == "manual":
            log_activity(
                conn,
                "leads.discovery",
                f"Discovery via {provider.name} for query \"{query}\": "
                f"{len(leads)} lead(s) created.",
                metadata={
                    "provider": provider.name,
                    "query": query,
                    "found": len(results),
                    "created": len(leads),
                    "duplicates": duplicate_count,
                },
                workspace_id=workspace_id,
            )

    return {
        "provider": provider.name,
        "query": query,
        "found": len(results),
        "created": len(leads),
        "duplicates": duplicate_count,
        "sources": [source_public(source_row)] if source_row else [],
        "leads": leads,
        "warning": " ".join(warnings) if warnings else None,
    }


# ---------------------------------------------------------------------------
# Enrichment and qualification
# ---------------------------------------------------------------------------


async def enrich_lead(
    db: Database,
    workspace_id: str,
    lead_id: str,
    provider_name: str,
    settings: dict[str, Any] | None,
) -> dict[str, Any]:
    provider = get_enrichment_provider(provider_name, settings)
    if not provider.configured(settings):
        raise ProviderUnavailable(
            f"Enrichment provider '{provider.name}' is not configured."
        )

    with db.session() as conn:
        lead = _lead_row(conn, workspace_id, lead_id)

    result = await provider.enrich(lead, settings)
    fields = result.fields if isinstance(result.fields, dict) else {}
    evidence = result.evidence if isinstance(result.evidence, list) else []

    evidence_fields = {
        str(item.get("field"))
        for item in evidence
        if isinstance(item, dict) and item.get("field")
    }
    updates: dict[str, Any] = {}
    for field, value in fields.items():
        if field not in ENRICHMENT_FIELDS or field not in evidence_fields:
            continue
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        if field == "domain":
            updates[field] = normalize_domain(value)
        else:
            updates[field] = str(value).strip()
    if any(key in updates for key in ("contact_email", "contact_phone", "contact_name", "contact_role")):
        updates["contact_source"] = provider.name
        updates["contact_verified"] = 0

    with db.session() as conn:
        lead = _lead_row(conn, workspace_id, lead_id)
        now = utc_now()
        record_id = new_id()
        conn.execute(
            """
            INSERT INTO enrichment_records
                (id, workspace_id, lead_id, provider, status, fields_json,
                 evidence_json, error, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record_id,
                workspace_id,
                lead_id,
                provider.name,
                str(result.status),
                json.dumps(fields, ensure_ascii=False, default=str),
                json.dumps(evidence, ensure_ascii=False, default=str),
                result.error,
                now,
            ),
        )
        if updates:
            assignments = dict(updates)
            assignments["updated_at"] = now
            columns = ", ".join(f"{key} = ?" for key in assignments)
            conn.execute(
                f"UPDATE leads SET {columns} WHERE id = ? AND workspace_id = ?",
                (*assignments.values(), lead_id, workspace_id),
            )
        updated = _lead_row(conn, workspace_id, lead_id)
        record = fetch_one(
            conn,
            """
            SELECT * FROM enrichment_records
            WHERE id = ? AND workspace_id = ?
            """,
            (record_id, workspace_id),
        )
        message = (
            f'Enrichment via {provider.name} for lead "{lead["name"]}" finished '
            f"with status {result.status}; {len(updates)} field(s) updated."
        )
        _log_lead_activity(
            conn,
            workspace_id,
            lead_id,
            "lead.enriched",
            message,
            metadata={
                "provider": provider.name,
                "status": result.status,
                "updated_fields": sorted(updates.keys()),
            },
        )
        return {
            "lead": _lead_public_with_duplicate_flag(conn, workspace_id, updated),
            "enrichment": enrichment_public(record),
            "updated_fields": sorted(updates.keys()),
        }


def persist_qualification(
    db: Database,
    workspace_id: str,
    lead_id: str,
    criteria: dict[str, Any] | Any,
    result: dict[str, Any],
    *,
    created_by: str = "ceo",
) -> dict[str, Any]:
    """Persist an already-computed qualification result.

    Splitting persistence from scoring lets synchronous callers (the automation
    template runner) reuse the exact same storage path as the async API.
    """

    criteria_dict = _as_dict(criteria)
    score = max(0, min(100, int(result.get("score", 0))))
    mode = _clean_text(result.get("mode")) or "heuristic"
    rationale = str(result.get("rationale") or "")
    evidence = result.get("evidence") if isinstance(result.get("evidence"), list) else []
    factors = result.get("factors") if isinstance(result.get("factors"), list) else []
    breakdown = result.get("breakdown") if isinstance(result.get("breakdown"), dict) else {}
    if not breakdown and factors:
        breakdown = {
            factor.get("key"): factor.get("score")
            for factor in factors
            if isinstance(factor, dict) and factor.get("key")
        }
    limitations = (
        result.get("limitations") if isinstance(result.get("limitations"), list) else []
    )
    confidence = result.get("confidence") if isinstance(result.get("confidence"), dict) else {}
    data_quality = (
        result.get("data_quality") if isinstance(result.get("data_quality"), dict) else {}
    )
    disclaimer = str(result.get("disclaimer") or "")

    with db.session() as conn:
        lead = _lead_row(conn, workspace_id, lead_id)
        now = utc_now()
        qualification_id = new_id()
        conn.execute(
            """
            INSERT INTO qualifications
                (id, workspace_id, lead_id, score, mode, criteria_json,
                 rationale, evidence_json, breakdown_json, limitations_json,
                 confidence_json, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                qualification_id,
                workspace_id,
                lead_id,
                score,
                mode,
                json.dumps(criteria_dict, ensure_ascii=False, default=str),
                rationale,
                json.dumps(evidence, ensure_ascii=False, default=str),
                json.dumps(breakdown, ensure_ascii=False, default=str),
                json.dumps(limitations, ensure_ascii=False, default=str),
                json.dumps(
                    {
                        "confidence": confidence,
                        "data_quality": data_quality,
                        "factors": factors,
                        "disclaimer": disclaimer,
                    },
                    ensure_ascii=False,
                    default=str,
                ),
                created_by,
                now,
            ),
        )
        conn.execute(
            """
            UPDATE leads SET score = ?, score_mode = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (score, mode, now, lead_id, workspace_id),
        )
        updated = _lead_row(conn, workspace_id, lead_id)
        qualification = fetch_one(
            conn,
            "SELECT * FROM qualifications WHERE id = ? AND workspace_id = ?",
            (qualification_id, workspace_id),
        )
        _log_lead_activity(
            conn,
            workspace_id,
            lead_id,
            "lead.qualified",
            f'Lead "{lead["name"]}" qualified with score {score} ({mode}).',
            metadata={"score": score, "mode": mode, "criteria": criteria_dict},
        )
        response = {
            "lead": _lead_public_with_duplicate_flag(conn, workspace_id, updated),
            "qualification": qualification_public(qualification),
            "factors": factors,
            "limitations": limitations,
            "confidence": confidence,
            "data_quality": data_quality,
            "breakdown": breakdown,
            "disclaimer": disclaimer,
        }
        if result.get("note"):
            response["note"] = result["note"]
        return response


async def qualify_lead(
    db: Database,
    workspace_id: str,
    lead_id: str,
    criteria: dict[str, Any] | Any,
    use_ai: bool,
    provider: LLMProvider | None,
    settings: dict[str, Any] | None,
    *,
    created_by: str = "ceo",
) -> dict[str, Any]:
    criteria_dict = _as_dict(criteria)
    with db.session() as conn:
        lead = _lead_row(conn, workspace_id, lead_id)

    if use_ai:
        result = await ai_qualification(provider, lead, criteria_dict, settings)
    else:
        result = heuristic_qualification(lead, criteria_dict)

    return persist_qualification(
        db,
        workspace_id,
        lead_id,
        criteria_dict,
        result,
        created_by=created_by,
    )


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------


def _group_counts(conn, workspace_id: str, column: str) -> dict[str, int]:
    rows = fetch_all(
        conn,
        f"""
        SELECT {column} AS value, COUNT(*) AS count
        FROM leads WHERE workspace_id = ?
        GROUP BY {column} ORDER BY count DESC, value
        """,
        (workspace_id,),
    )
    return {str(row["value"]): int(row["count"]) for row in rows if row["value"] is not None}


def _top_values(conn, workspace_id: str, column: str, limit: int = 5) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        f"""
        SELECT {column} AS value, COUNT(*) AS count
        FROM leads
        WHERE workspace_id = ? AND {column} IS NOT NULL AND TRIM({column}) != ''
        GROUP BY {column} ORDER BY count DESC, value LIMIT ?
        """,
        (workspace_id, limit),
    )
    return [{"value": row["value"], "count": int(row["count"])} for row in rows]


def list_analytics(db: Database, workspace_id: str) -> dict[str, Any]:
    with db.session() as conn:
        total = fetch_one(
            conn,
            "SELECT COUNT(*) AS count FROM leads WHERE workspace_id = ?",
            (workspace_id,),
        )
        average = fetch_one(
            conn,
            """
            SELECT AVG(score) AS average FROM leads
            WHERE workspace_id = ? AND score IS NOT NULL
            """,
            (workspace_id,),
        )
        duplicates = fetch_one(
            conn,
            "SELECT COUNT(*) AS count FROM lead_duplicates WHERE workspace_id = ?",
            (workspace_id,),
        )
        qualifications = fetch_one(
            conn,
            "SELECT COUNT(*) AS count FROM qualifications WHERE workspace_id = ?",
            (workspace_id,),
        )
        campaign_total = fetch_one(
            conn,
            "SELECT COUNT(*) AS count FROM campaigns WHERE workspace_id = ?",
            (workspace_id,),
        )
        campaign_leads = fetch_one(
            conn,
            "SELECT COUNT(*) AS count FROM campaign_leads WHERE workspace_id = ?",
            (workspace_id,),
        )
        campaign_status_rows = fetch_all(
            conn,
            """
            SELECT status AS value, COUNT(*) AS count FROM campaigns
            WHERE workspace_id = ? GROUP BY status ORDER BY count DESC, value
            """,
            (workspace_id,),
        )
        outreach_rows = fetch_all(
            conn,
            """
            SELECT status AS value, COUNT(*) AS count FROM outreach_drafts
            WHERE workspace_id = ? GROUP BY status ORDER BY count DESC, value
            """,
            (workspace_id,),
        )

        return {
            "total_leads": int(total["count"]) if total else 0,
            "by_stage": _group_counts(conn, workspace_id, "stage"),
            "by_status": _group_counts(conn, workspace_id, "status"),
            "by_verification": _group_counts(conn, workspace_id, "verification_status"),
            "by_source_type": _group_counts(conn, workspace_id, "source_type"),
            "average_score": (
                round(float(average["average"]), 1)
                if average and average["average"] is not None
                else None
            ),
            "top_industries": _top_values(conn, workspace_id, "industry"),
            "top_countries": _top_values(conn, workspace_id, "country"),
            "duplicates": int(duplicates["count"]) if duplicates else 0,
            "qualifications": int(qualifications["count"]) if qualifications else 0,
            "campaigns": {
                "total": int(campaign_total["count"]) if campaign_total else 0,
                "by_status": {
                    str(row["value"]): int(row["count"])
                    for row in campaign_status_rows
                },
                "leads_linked": int(campaign_leads["count"]) if campaign_leads else 0,
            },
            "outreach": {
                "by_status": {
                    str(row["value"]): int(row["count"])
                    for row in outreach_rows
                },
            },
        }


# ---------------------------------------------------------------------------
# Campaigns
# ---------------------------------------------------------------------------


def create_campaign(
    db: Database, workspace_id: str, data: dict[str, Any] | Any
) -> dict[str, Any]:
    data = _as_dict(data)
    name = _clean_text(data.get("name"))
    if not name:
        raise ValueError("Campaign name is required.")
    now = utc_now()
    campaign_id = new_id()
    status = _clean_text(data.get("status")) or "draft"
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO campaigns
                (id, workspace_id, name, goal, status, icp_json, budget_json,
                 start_date, end_date, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                campaign_id,
                workspace_id,
                name,
                _clean_text(data.get("goal")) or "",
                status,
                _json_text(data.get("icp", data.get("icp_json")), "{}"),
                _json_text(data.get("budget", data.get("budget_json")), "{}"),
                _clean_text(data.get("start_date")),
                _clean_text(data.get("end_date")),
                now,
                now,
            ),
        )
        log_activity(
            conn,
            "campaign.created",
            f'Campaign "{name}" created.',
            metadata={"campaign_id": campaign_id},
            workspace_id=workspace_id,
        )
        return campaign_public(_campaign_row(conn, workspace_id, campaign_id))


def list_campaigns(
    db: Database,
    workspace_id: str,
    filters: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    filters = filters or {}
    where = ["c.workspace_id = ?"]
    params: list[Any] = [workspace_id]
    status = _clean_text(filters.get("status"))
    if status:
        where.append("c.status = ?")
        params.append(status)
    limit = max(1, min(int(filters.get("limit", 100) or 100), 300))
    offset = max(0, int(filters.get("offset", 0) or 0))
    sql = f"""
        SELECT c.*,
               (SELECT COUNT(*) FROM campaign_leads cl
                WHERE cl.campaign_id = c.id AND cl.workspace_id = c.workspace_id) AS lead_count
        FROM campaigns c
        WHERE {' AND '.join(where)}
        ORDER BY c.created_at DESC, c.id DESC
        LIMIT ? OFFSET ?
    """
    with db.session() as conn:
        rows = fetch_all(conn, sql, tuple(params + [limit, offset]))
        return [campaign_public(row) for row in rows]


def get_campaign(db: Database, workspace_id: str, campaign_id: str) -> dict[str, Any]:
    with db.session() as conn:
        return campaign_public(_campaign_row(conn, workspace_id, campaign_id))


def update_campaign(
    db: Database,
    workspace_id: str,
    campaign_id: str,
    updates: dict[str, Any] | Any,
) -> dict[str, Any]:
    updates = _as_dict(updates)
    allowed = {"name", "goal", "status", "icp", "budget", "start_date", "end_date"}
    changes = {key: value for key, value in updates.items() if key in allowed}
    if not changes:
        raise ValueError("No fields to update.")
    if "name" in changes and not _clean_text(changes["name"]):
        raise ValueError("Campaign name cannot be empty.")

    with db.session() as conn:
        _campaign_row(conn, workspace_id, campaign_id)
        assignments: dict[str, Any] = {}
        for key, value in changes.items():
            if key == "name":
                assignments[key] = _clean_text(value)
            elif key == "goal":
                assignments[key] = _clean_text(value) or ""
            elif key == "status":
                assignments[key] = _clean_text(value) or "draft"
            elif key == "icp":
                assignments["icp_json"] = _json_text(value, "{}")
            elif key == "budget":
                assignments["budget_json"] = _json_text(value, "{}")
            else:
                assignments[key] = _clean_text(value)
        assignments["updated_at"] = utc_now()
        columns = ", ".join(f"{key} = ?" for key in assignments)
        conn.execute(
            f"UPDATE campaigns SET {columns} WHERE id = ? AND workspace_id = ?",
            (*assignments.values(), campaign_id, workspace_id),
        )
        log_activity(
            conn,
            "campaign.updated",
            "Campaign was updated.",
            metadata={"campaign_id": campaign_id, "fields": sorted(assignments.keys())},
            workspace_id=workspace_id,
        )
        return campaign_public(_campaign_row(conn, workspace_id, campaign_id))


def add_lead_to_campaign(
    db: Database,
    workspace_id: str,
    campaign_id: str,
    lead_id: str,
    stage: str = "targeted",
) -> dict[str, Any]:
    with db.session() as conn:
        _campaign_row(conn, workspace_id, campaign_id)
        lead = _lead_row(conn, workspace_id, lead_id)
        existing = fetch_one(
            conn,
            """
            SELECT id FROM campaign_leads
            WHERE workspace_id = ? AND campaign_id = ? AND lead_id = ?
            """,
            (workspace_id, campaign_id, lead_id),
        )
        if existing:
            raise DuplicateError("Lead is already in this campaign.")
        campaign_lead_id = new_id()
        now = utc_now()
        conn.execute(
            """
            INSERT INTO campaign_leads
                (id, workspace_id, campaign_id, lead_id, stage, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (campaign_lead_id, workspace_id, campaign_id, lead_id, stage or "targeted", now),
        )
        _log_lead_activity(
            conn,
            workspace_id,
            lead_id,
            "campaign.lead_added",
            f'Lead "{lead["name"]}" added to campaign {campaign_id}.',
            metadata={"campaign_id": campaign_id, "stage": stage or "targeted"},
        )
        row = fetch_one(
            conn,
            """
            SELECT cl.id AS campaign_lead_id, cl.campaign_id AS campaign_id,
                   cl.lead_id AS lead_id, cl.stage AS campaign_stage,
                   cl.created_at AS campaign_created_at, l.*
            FROM campaign_leads cl
            JOIN leads l ON l.id = cl.lead_id AND l.workspace_id = cl.workspace_id
            WHERE cl.id = ? AND cl.workspace_id = ?
            """,
            (campaign_lead_id, workspace_id),
        )
        assert row is not None
        return {
            "id": row["campaign_lead_id"],
            "campaign_id": row["campaign_id"],
            "lead_id": row["lead_id"],
            "stage": row["campaign_stage"],
            "created_at": row["campaign_created_at"],
            "lead": lead_public(row),
        }


def list_campaign_leads(
    db: Database, workspace_id: str, campaign_id: str
) -> list[dict[str, Any]]:
    with db.session() as conn:
        _campaign_row(conn, workspace_id, campaign_id)
        rows = fetch_all(
            conn,
            """
            SELECT cl.id AS campaign_lead_id, cl.campaign_id AS campaign_id,
                   cl.lead_id AS lead_id, cl.stage AS campaign_stage,
                   cl.created_at AS campaign_created_at, l.*
            FROM campaign_leads cl
            JOIN leads l ON l.id = cl.lead_id AND l.workspace_id = cl.workspace_id
            WHERE cl.workspace_id = ? AND cl.campaign_id = ?
            ORDER BY cl.created_at DESC, cl.id DESC
            """,
            (workspace_id, campaign_id),
        )
        return [
            {
                "id": row["campaign_lead_id"],
                "campaign_id": row["campaign_id"],
                "lead_id": row["lead_id"],
                "stage": row["campaign_stage"],
                "created_at": row["campaign_created_at"],
                "lead": lead_public(row),
            }
            for row in rows
        ]


# ---------------------------------------------------------------------------
# Outreach
# ---------------------------------------------------------------------------


def list_outreach(
    db: Database,
    workspace_id: str,
    filters: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    filters = filters or {}
    where = ["workspace_id = ?"]
    params: list[Any] = [workspace_id]
    for field in ("status", "lead_id", "campaign_id"):
        value = _clean_text(filters.get(field))
        if value:
            where.append(f"{field} = ?")
            params.append(value)
    limit = max(1, min(int(filters.get("limit", 100) or 100), 300))
    offset = max(0, int(filters.get("offset", 0) or 0))
    sql = f"""
        SELECT * FROM outreach_drafts
        WHERE {' AND '.join(where)}
        ORDER BY created_at DESC, id DESC
        LIMIT ? OFFSET ?
    """
    with db.session() as conn:
        rows = fetch_all(conn, sql, tuple(params + [limit, offset]))
        return [outreach_public(row) for row in rows]


def _facts_for_outreach(lead: dict[str, Any]) -> dict[str, Any]:
    fields = (
        "name",
        "legal_name",
        "industry",
        "country",
        "region",
        "city",
        "description",
        "website",
        "contact_name",
        "contact_role",
    )
    return {key: lead.get(key) for key in fields if lead.get(key) not in (None, "")}


def _local_location(lead: dict[str, Any]) -> str | None:
    parts = [
        _clean_text(lead.get("city")),
        _clean_text(lead.get("region")),
        _clean_text(lead.get("country")),
    ]
    values = [part for part in parts if part]
    return ", ".join(values) if values else None


def _local_outreach(
    lead: dict[str, Any], tone: str, company_name: str
) -> tuple[str, str]:
    name = _clean_text(lead.get("name")) or "your organization"
    contact_name = _clean_text(lead.get("contact_name"))
    greeting = f"Hi {contact_name}," if contact_name else "Hello,"
    subject = f"A note for {name}"
    lines = [greeting, ""]

    if tone == "friendly":
        lines.append(f"I hope this finds you well. I'm reaching out regarding {name}.")
    elif tone == "direct":
        lines.append(f"I'll keep this brief: I'm reaching out regarding {name}.")
    else:
        lines.append(f"I'm reaching out regarding {name}.")
    lines.append("")

    industry = _clean_text(lead.get("industry"))
    if industry:
        lines.append(f"Public information on file lists your organization in the {industry} sector.")
    location = _local_location(lead)
    if location:
        lines.append(f"The same record lists a location in {location}.")
    website = _clean_text(lead.get("website"))
    if website:
        lines.append(f"I also located your website at {website}.")
    description = _clean_text(lead.get("description"))
    if description:
        shortened = description[:400].rstrip()
        lines.append(f'The description on file reads: "{shortened}"')
    if len(lines) > 3:
        lines.append("")
    lines.append(
        f"I'm contacting you because {company_name} may be able to help. "
        "If this is relevant, I would be glad to share more. If not, no action is needed."
    )
    lines.extend(["", "Best regards,", company_name])
    return subject, "\n".join(lines)


def _outreach_prompt(
    lead: dict[str, Any], tone: str, company_name: str
) -> list[dict[str, str]]:
    facts = _facts_for_outreach(lead)
    system = (
        "You write short, honest B2B outreach drafts. Use ONLY the facts in the "
        "supplied JSON. Never invent names, emails, phone numbers, pain points, "
        "funding, customers, results, or prior contact. Do not claim anything "
        "that is not in the facts. Return JSON only."
    )
    user = (
        f"COMPANY SENDING THE MESSAGE: {company_name}\n"
        f"TONE: {tone}\n"
        "LEAD FACTS:\n"
        f"{json.dumps(facts, ensure_ascii=False, default=str)}\n\n"
        "Write a concise outreach email draft. Return exactly this shape:\n"
        '{"subject": "<subject>", "body": "<body>"}'
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def _parse_outreach_json(raw: str) -> tuple[str, str]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("The model did not return a JSON object.")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(f"The model returned invalid JSON: {exc.msg}.") from exc
    subject = data.get("subject")
    body = data.get("body")
    if not isinstance(subject, str) or not subject.strip():
        raise ValueError("The model did not return a subject.")
    if not isinstance(body, str) or not body.strip():
        raise ValueError("The model did not return a body.")
    return subject.strip(), body.strip()


async def create_outreach_draft(
    db: Database,
    workspace_id: str,
    campaign_id: str | None,
    lead_id: str,
    tone: str,
    provider: LLMProvider | None,
    settings: dict[str, Any] | None,
    *,
    created_by: str = "copywriter",
) -> dict[str, Any]:
    """Create a draft from stored facts. This function never sends anything."""

    settings = settings or {}
    with db.session() as conn:
        lead = _lead_row(conn, workspace_id, lead_id)
        campaign = (
            _campaign_row(conn, workspace_id, campaign_id) if campaign_id else None
        )

    company_name = _clean_text(settings.get("company_name")) or "Agentics OS"
    mode = "local"
    warning: str | None = None
    subject: str
    body: str

    if provider is not None:
        try:
            raw = await provider.chat(
                _outreach_prompt(lead, tone, company_name),
                json_mode=True,
                max_tokens=500,
            )
            subject, body = _parse_outreach_json(raw)
            mode = "ai"
        except LLMError as exc:
            subject, body = _local_outreach(lead, tone, company_name)
            warning = (
                f"AI generation was unavailable ({exc}); a deterministic local draft was used."
            )
        except ValueError as exc:
            subject, body = _local_outreach(lead, tone, company_name)
            warning = (
                f"AI returned an invalid draft ({exc}); a deterministic local draft was used."
            )
    else:
        subject, body = _local_outreach(lead, tone, company_name)

    with db.session() as conn:
        lead = _lead_row(conn, workspace_id, lead_id)
        if campaign_id:
            _campaign_row(conn, workspace_id, campaign_id)
        draft_id = new_id()
        now = utc_now()
        conn.execute(
            """
            INSERT INTO outreach_drafts
                (id, workspace_id, campaign_id, lead_id, subject, body, status,
                 created_by, approved_by, approved_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, NULL, NULL, ?, ?)
            """,
            (
                draft_id,
                workspace_id,
                campaign_id,
                lead_id,
                subject,
                body,
                created_by or "copywriter",
                now,
                now,
            ),
        )
        _log_lead_activity(
            conn,
            workspace_id,
            lead_id,
            "outreach.drafted",
            f'Outreach draft created for lead "{lead["name"]}" using {mode} generation. '
            "No message was sent.",
            metadata={
                "draft_id": draft_id,
                "campaign_id": campaign_id,
                "mode": mode,
                "sent": False,
            },
        )
        draft = fetch_one(
            conn,
            "SELECT * FROM outreach_drafts WHERE id = ? AND workspace_id = ?",
            (draft_id, workspace_id),
        )
        response = {
            "draft": outreach_public(draft),
            "mode": mode,
            "sent": False,
            "message": "Draft created. No message was sent.",
        }
        if warning:
            response["warning"] = warning
        return response


def decide_outreach(
    db: Database,
    workspace_id: str,
    draft_id: str,
    decision: str,
    note: str,
    decided_by: str,
) -> dict[str, Any]:
    if decision not in ("approved", "rejected"):
        raise ValueError("Decision must be 'approved' or 'rejected'.")

    with db.session() as conn:
        draft = fetch_one(
            conn,
            "SELECT * FROM outreach_drafts WHERE id = ? AND workspace_id = ?",
            (draft_id, workspace_id),
        )
        if not draft:
            raise DraftNotFound("Outreach draft not found.")
        if draft["status"] in ("approved", "rejected"):
            raise ValueError("This outreach draft has already been decided.")

        now = utc_now()
        conn.execute(
            """
            UPDATE outreach_drafts
            SET status = ?, approved_by = ?, approved_at = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (
                decision,
                _clean_text(decided_by) or "human",
                now,
                now,
                draft_id,
                workspace_id,
            ),
        )
        updated = fetch_one(
            conn,
            "SELECT * FROM outreach_drafts WHERE id = ? AND workspace_id = ?",
            (draft_id, workspace_id),
        )
        verb = "approved" if decision == "approved" else "rejected"
        _log_lead_activity(
            conn,
            workspace_id,
            draft["lead_id"],
            f"outreach.{verb}",
            f"Outreach draft {verb} by {_clean_text(decided_by) or 'human'}. "
            "No message was sent.",
            metadata={
                "draft_id": draft_id,
                "decision": decision,
                "note": note,
                "sent": False,
            },
        )
        return {
            "draft": outreach_public(updated),
            "sent": False,
            "message": (
                f"Outreach draft {verb}. No message was sent; approval records "
                "a decision only and never delivers email."
            ),
        }
