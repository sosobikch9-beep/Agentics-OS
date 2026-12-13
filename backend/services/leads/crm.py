"""Lead CRM operations: dedup-safe CRUD, tags, notes, stages and CSV import."""

from __future__ import annotations

import csv
import io
import json
import re
import uuid
from typing import Any

from ...database import Database, fetch_all, fetch_one, utc_now
from ...tenancy import DEFAULT_WORKSPACE_ID
from ..activity import log_activity
from .dedup import (
    DuplicateLead,
    clean_text,
    find_duplicate,
    normalize_domain,
    normalize_email,
    normalize_name,
    normalize_phone,
    normalize_website,
    refresh_identities,
    register_identities,
)

STAGES = (
    "discovered",
    "researching",
    "qualified",
    "unqualified",
    "contact_ready",
    "outreach_drafted",
    "awaiting_approval",
    "contacted",
    "responded",
    "interested",
    "not_interested",
    "converted",
    "archived",
)
COMPANY_SIZES = ("any", "micro", "small", "medium", "large", "unknown")
VERIFICATION_STATUSES = ("unverified", "partially_verified", "verified_public_source", "simulated")

LEAD_SELECT = """
    SELECT l.*, c.name AS campaign_name,
           (SELECT GROUP_CONCAT(lt.tag, CHAR(31)) FROM lead_tags lt
             WHERE lt.workspace_id = l.workspace_id AND lt.lead_id = l.id) AS tags_joined,
           (SELECT COUNT(*) FROM lead_notes ln
             WHERE ln.workspace_id = l.workspace_id AND ln.lead_id = l.id) AS notes_count
    FROM leads l
    LEFT JOIN campaigns c ON c.id = l.campaign_id AND c.workspace_id = l.workspace_id
"""

SORT_COLUMNS = {
    "created_at": "l.created_at",
    "updated_at": "l.updated_at",
    "discovered_at": "l.discovered_at",
    "qualification_score": "l.qualification_score",
    "company_name": "l.company_name COLLATE NOCASE",
}


def _clean_tags(values: Any) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        values = re.split(r"[;,]", values)
    result: list[str] = []
    for value in values:
        tag = re.sub(r"\s+", " ", str(value or "")).strip()[:50]
        if tag and tag.lower() not in {item.lower() for item in result}:
            result.append(tag)
    return result[:30]


def _url_list(values: Any) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        values = [part.strip() for part in re.split(r"[\n,;]", values) if part.strip()]
    result: list[str] = []
    for value in values:
        url = normalize_website(str(value))
        if url and url not in result:
            result.append(url)
    return result[:20]


def normalize_lead_payload(data: dict[str, Any]) -> dict[str, Any]:
    """Normalize public fields and reject malformed contact data.

    A supplied but invalid website/email/phone is rejected rather than silently
    transformed into a guessed value.
    """

    company_name = clean_text(data.get("company_name"))
    if not company_name:
        raise ValueError("company_name is required.")
    website_raw = clean_text(data.get("website"))
    website = normalize_website(website_raw) if website_raw else None
    if website_raw and not website:
        raise ValueError("website must be a valid public http(s) URL or domain.")
    email_raw = clean_text(data.get("email"))
    email = normalize_email(email_raw) if email_raw else None
    if email_raw and not email:
        raise ValueError("email is not a valid address.")
    phone_raw = clean_text(data.get("phone"))
    phone = normalize_phone(phone_raw) if phone_raw else None
    if phone_raw and not phone:
        raise ValueError("phone does not contain a usable phone number.")
    contact_raw = clean_text(data.get("contact_page"))
    contact_page = normalize_website(contact_raw) if contact_raw else None
    if contact_raw and not contact_page:
        raise ValueError("contact_page must be a valid public http(s) URL.")
    company_size = str(data.get("company_size") or "unknown").lower()
    if company_size not in COMPANY_SIZES:
        company_size = "unknown"
    verification = str(data.get("verification_status") or "unverified").lower()
    if verification not in VERIFICATION_STATUSES:
        verification = "unverified"
    stage = str(data.get("pipeline_stage") or "discovered").lower()
    if stage not in STAGES:
        stage = "discovered"
    return {
        "company_name": company_name[:200],
        "normalized_name": normalize_name(company_name),
        "website": website,
        "normalized_domain": normalize_domain(website),
        "country": clean_text(data.get("country")),
        "region": clean_text(data.get("region")),
        "city": clean_text(data.get("city")),
        "industry": clean_text(data.get("industry")),
        "company_size": company_size,
        "description": clean_text(data.get("description")),
        "email": email,
        "phone": phone,
        "contact_page": contact_page,
        "social_links": _url_list(data.get("social_links")),
        "source_urls": _url_list(data.get("source_urls")),
        "discovery_source": clean_text(data.get("discovery_source")) or "manual",
        "provider_id": clean_text(data.get("provider_id")),
        "verification_status": verification,
        "verification_note": clean_text(data.get("verification_note")),
        "pipeline_stage": stage,
        "campaign_id": clean_text(data.get("campaign_id")),
        "is_simulated": bool(data.get("is_simulated")),
        "tags": _clean_tags(data.get("tags")),
        "qualification": data.get("qualification"),
    }


def _insert_lead(
    conn,
    payload: dict[str, Any],
    *,
    workspace_id: str,
    qualification: dict[str, Any] | None = None,
) -> dict[str, Any]:
    duplicate = find_duplicate(conn, payload, workspace_id)
    if duplicate:
        raise DuplicateLead(
            duplicate["lead_id"], duplicate["identity_type"], duplicate["identity_value"]
        )
    campaign_id = payload.get("campaign_id")
    if campaign_id and not fetch_one(
        conn, "SELECT id FROM campaigns WHERE id = ? AND workspace_id = ?", (campaign_id, workspace_id)
    ):
        raise ValueError("campaign_id does not exist.")

    lead_id = uuid.uuid4().hex
    now = utc_now()
    score = None
    breakdown = None
    mode = None
    qualified_at = None
    stage = payload["pipeline_stage"]
    if qualification:
        score = int(qualification.get("score") or 0)
        breakdown = json.dumps(qualification)
        mode = qualification.get("mode")
        qualified_at = now
        if stage in ("discovered", "researching", "qualified", "unqualified"):
            stage = "qualified" if qualification.get("qualified") else "unqualified"

    conn.execute(
        """
        INSERT INTO leads
            (id, workspace_id, company_name, normalized_name, website, normalized_domain,
             country, region, city, industry, company_size, description, email, phone,
             contact_page, social_links, source_urls, discovery_source, provider_id,
             discovered_at, verification_status, verification_note, pipeline_stage,
             qualification_score, qualification_breakdown, qualification_mode, qualification_at,
             campaign_id, is_simulated, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            lead_id,
            workspace_id,
            payload["company_name"],
            payload["normalized_name"],
            payload["website"],
            payload["normalized_domain"],
            payload["country"],
            payload["region"],
            payload["city"],
            payload["industry"],
            payload["company_size"],
            payload["description"],
            payload["email"],
            payload["phone"],
            payload["contact_page"],
            json.dumps(payload["social_links"]),
            json.dumps(payload["source_urls"]),
            payload["discovery_source"],
            payload["provider_id"],
            now,
            payload["verification_status"],
            payload["verification_note"],
            stage,
            score,
            breakdown,
            mode,
            qualified_at,
            campaign_id,
            1 if payload["is_simulated"] else 0,
            now,
            now,
        ),
    )
    register_identities(conn, lead_id, payload, workspace_id)
    for tag in payload["tags"]:
        conn.execute(
            """
            INSERT OR IGNORE INTO lead_tags (workspace_id, lead_id, tag, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (workspace_id, lead_id, tag, now),
        )
    conn.execute(
        """
        INSERT INTO lead_events (workspace_id, lead_id, campaign_id, type, message, metadata, created_at)
        VALUES (?, ?, ?, 'lead.created', ?, ?, ?)
        """,
        (
            workspace_id,
            lead_id,
            campaign_id,
            f"Lead created from {payload['discovery_source']}"
            + (" (SIMULATED)" if payload["is_simulated"] else "."),
            json.dumps({"source": payload["discovery_source"], "simulated": payload["is_simulated"]}),
            now,
        ),
    )
    log_activity(
        conn,
        "lead.created",
        f"Lead “{payload['company_name']}” was saved from {payload['discovery_source']}.",
        metadata={
            "lead_id": lead_id,
            "source": payload["discovery_source"],
            "simulated": payload["is_simulated"],
            "campaign_id": campaign_id,
        },
        workspace_id=workspace_id,
    )
    row = fetch_one(
        conn, LEAD_SELECT + " WHERE l.id = ? AND l.workspace_id = ?", (lead_id, workspace_id)
    )
    return row  # type: ignore[return-value]


def create_lead(
    db: Database,
    data: dict[str, Any],
    *,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
    qualification: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = normalize_lead_payload(data)
    with db.session() as conn:
        return _insert_lead(conn, payload, workspace_id=workspace_id, qualification=qualification)


def list_leads(
    db: Database,
    *,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
    q: str | None = None,
    stage: str | None = None,
    country: str | None = None,
    industry: str | None = None,
    company_size: str | None = None,
    campaign_id: str | None = None,
    source: str | None = None,
    tag: str | None = None,
    min_score: int | None = None,
    max_score: int | None = None,
    sort: str = "created_at",
    order: str = "desc",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    where = ["l.workspace_id = ?"]
    params: list[Any] = [workspace_id]
    if q:
        needle = f"%{q.strip().lower()}%"
        where.append(
            "(LOWER(l.company_name) LIKE ? OR LOWER(COALESCE(l.website,'')) LIKE ? "
            "OR LOWER(COALESCE(l.country,'')) LIKE ? OR LOWER(COALESCE(l.industry,'')) LIKE ? "
            "OR LOWER(COALESCE(l.description,'')) LIKE ? OR LOWER(COALESCE(l.email,'')) LIKE ?)"
        )
        params.extend([needle] * 6)
    if stage:
        where.append("l.pipeline_stage = ?")
        params.append(stage)
    if country:
        where.append("LOWER(COALESCE(l.country,'')) = ?")
        params.append(country.strip().lower())
    if industry:
        where.append("LOWER(COALESCE(l.industry,'')) = ?")
        params.append(industry.strip().lower())
    if company_size:
        where.append("l.company_size = ?")
        params.append(company_size)
    if campaign_id:
        where.append("l.campaign_id = ?")
        params.append(campaign_id)
    if source:
        where.append("l.discovery_source = ?")
        params.append(source)
    if tag:
        where.append(
            "EXISTS (SELECT 1 FROM lead_tags lt WHERE lt.workspace_id = l.workspace_id "
            "AND lt.lead_id = l.id AND lt.tag = ?)"
        )
        params.append(tag)
    if min_score is not None:
        where.append("l.qualification_score >= ?")
        params.append(min_score)
    if max_score is not None:
        where.append("l.qualification_score <= ?")
        params.append(max_score)

    sort_sql = SORT_COLUMNS.get(sort, SORT_COLUMNS["created_at"])
    direction = "ASC" if str(order).lower() == "asc" else "DESC"
    where_sql = " WHERE " + " AND ".join(where)
    with db.session() as conn:
        total_row = fetch_one(conn, "SELECT COUNT(*) AS c FROM leads l" + where_sql, tuple(params))
        rows = fetch_all(
            conn,
            LEAD_SELECT + where_sql + f" ORDER BY {sort_sql} {direction} LIMIT ? OFFSET ?",
            tuple(params + [limit, offset]),
        )
    return rows, int(total_row["c"] if total_row else 0)


def get_lead(db: Database, lead_id: str, *, workspace_id: str = DEFAULT_WORKSPACE_ID) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn, LEAD_SELECT + " WHERE l.id = ? AND l.workspace_id = ?", (lead_id, workspace_id)
        )
    if not row:
        raise LookupError("Lead not found.")
    return row


def lead_notes(
    db: Database, lead_id: str, *, workspace_id: str = DEFAULT_WORKSPACE_ID
) -> list[dict[str, Any]]:
    with db.session() as conn:
        if not fetch_one(
            conn, "SELECT id FROM leads WHERE id = ? AND workspace_id = ?", (lead_id, workspace_id)
        ):
            raise LookupError("Lead not found.")
        return fetch_all(
            conn,
            "SELECT * FROM lead_notes WHERE lead_id = ? AND workspace_id = ? ORDER BY created_at DESC",
            (lead_id, workspace_id),
        )


def lead_events(
    db: Database, lead_id: str, *, workspace_id: str = DEFAULT_WORKSPACE_ID
) -> list[dict[str, Any]]:
    with db.session() as conn:
        if not fetch_one(
            conn, "SELECT id FROM leads WHERE id = ? AND workspace_id = ?", (lead_id, workspace_id)
        ):
            raise LookupError("Lead not found.")
        return fetch_all(
            conn,
            "SELECT * FROM lead_events WHERE lead_id = ? AND workspace_id = ? ORDER BY id DESC",
            (lead_id, workspace_id),
        )


def update_lead(
    db: Database,
    lead_id: str,
    updates: dict[str, Any],
    *,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> dict[str, Any]:
    with db.session() as conn:
        current = fetch_one(
            conn, "SELECT * FROM leads WHERE id = ? AND workspace_id = ?", (lead_id, workspace_id)
        )
        if not current:
            raise LookupError("Lead not found.")
        merged = dict(current)
        merged.update(updates)
        if "company_name" in updates and not clean_text(updates["company_name"]):
            raise ValueError("company_name cannot be empty.")

        # Normalize optional URL/contact fields only when they are supplied.
        if "website" in updates:
            raw = clean_text(updates["website"])
            merged["website"] = normalize_website(raw) if raw else None
            if raw and not merged["website"]:
                raise ValueError("website must be a valid public http(s) URL or domain.")
            merged["normalized_domain"] = normalize_domain(merged["website"])
        if "email" in updates:
            raw = clean_text(updates["email"])
            merged["email"] = normalize_email(raw) if raw else None
            if raw and not merged["email"]:
                raise ValueError("email is not a valid address.")
        if "phone" in updates:
            raw = clean_text(updates["phone"])
            merged["phone"] = normalize_phone(raw) if raw else None
            if raw and not merged["phone"]:
                raise ValueError("phone does not contain a usable phone number.")
        if "contact_page" in updates:
            raw = clean_text(updates["contact_page"])
            merged["contact_page"] = normalize_website(raw) if raw else None
            if raw and not merged["contact_page"]:
                raise ValueError("contact_page must be a valid public http(s) URL.")
        if "social_links" in updates:
            merged["social_links"] = _url_list(updates["social_links"])
        if "source_urls" in updates:
            merged["source_urls"] = _url_list(updates["source_urls"])
        if "company_name" in updates:
            merged["normalized_name"] = normalize_name(merged["company_name"])
        if "company_size" in updates:
            size = str(updates["company_size"] or "unknown").lower()
            merged["company_size"] = size if size in COMPANY_SIZES else "unknown"
        if "verification_status" in updates:
            status = str(updates["verification_status"] or "unverified").lower()
            merged["verification_status"] = (
                status if status in VERIFICATION_STATUSES else "unverified"
            )

        identity_changed = any(
            key in updates for key in ("company_name", "website", "email", "phone", "country")
        )
        if identity_changed:
            duplicate = find_duplicate(conn, merged, workspace_id)
            if duplicate and duplicate["lead_id"] != lead_id:
                raise DuplicateLead(
                    duplicate["lead_id"], duplicate["identity_type"], duplicate["identity_value"]
                )

        allowed = {
            "company_name",
            "normalized_name",
            "website",
            "normalized_domain",
            "country",
            "region",
            "city",
            "industry",
            "company_size",
            "description",
            "email",
            "phone",
            "contact_page",
            "social_links",
            "source_urls",
            "verification_status",
            "verification_note",
        }
        values: dict[str, Any] = {}
        for key in updates:
            if key not in allowed:
                continue
            if key in ("social_links", "source_urls"):
                values[key] = json.dumps(merged.get(key) or [])
            else:
                values[key] = merged.get(key)
        if "company_name" in updates:
            values["normalized_name"] = merged.get("normalized_name")
        if "website" in updates:
            values["normalized_domain"] = merged.get("normalized_domain")
        values["updated_at"] = utc_now()
        assignments = ", ".join(f"{key} = ?" for key in values)
        conn.execute(
            f"UPDATE leads SET {assignments} WHERE id = ? AND workspace_id = ?",
            (*values.values(), lead_id, workspace_id),
        )
        if identity_changed:
            refresh_identities(conn, lead_id, merged, workspace_id)
        changed = sorted(key for key in updates if key in allowed)
        if changed:
            conn.execute(
                """
                INSERT INTO lead_events (workspace_id, lead_id, campaign_id, type, message, metadata, created_at)
                VALUES (?, ?, ?, 'lead.updated', ?, ?, ?)
                """,
                (
                    workspace_id,
                    lead_id,
                    current.get("campaign_id"),
                    f"Lead fields updated: {', '.join(changed)}.",
                    json.dumps({"fields": changed}),
                    utc_now(),
                ),
            )
            log_activity(
                conn,
                "lead.updated",
                f"Lead “{current['company_name']}” was updated.",
                metadata={"lead_id": lead_id, "fields": changed},
                workspace_id=workspace_id,
            )
        row = fetch_one(
            conn, LEAD_SELECT + " WHERE l.id = ? AND l.workspace_id = ?", (lead_id, workspace_id)
        )
    return row  # type: ignore[return-value]


def set_stage(
    db: Database,
    lead_id: str,
    stage: str,
    *,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> dict[str, Any]:
    if stage not in STAGES:
        raise ValueError(f"Unknown pipeline stage '{stage}'.")
    with db.session() as conn:
        current = fetch_one(
            conn, "SELECT * FROM leads WHERE id = ? AND workspace_id = ?", (lead_id, workspace_id)
        )
        if not current:
            raise LookupError("Lead not found.")
        now = utc_now()
        conn.execute(
            "UPDATE leads SET pipeline_stage = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
            (stage, now, lead_id, workspace_id),
        )
        conn.execute(
            """
            INSERT INTO lead_events (workspace_id, lead_id, campaign_id, type, message, metadata, created_at)
            VALUES (?, ?, ?, 'lead.stage_changed', ?, ?, ?)
            """,
            (
                workspace_id,
                lead_id,
                current.get("campaign_id"),
                f"Pipeline stage changed from {current.get('pipeline_stage')} to {stage}.",
                json.dumps({"from": current.get("pipeline_stage"), "to": stage}),
                now,
            ),
        )
        log_activity(
            conn,
            "lead.stage_changed",
            f"Lead “{current['company_name']}” moved to {stage}.",
            metadata={"lead_id": lead_id, "from": current.get("pipeline_stage"), "to": stage},
            workspace_id=workspace_id,
        )
        row = fetch_one(
            conn, LEAD_SELECT + " WHERE l.id = ? AND l.workspace_id = ?", (lead_id, workspace_id)
        )
    return row  # type: ignore[return-value]


def add_note(
    db: Database,
    lead_id: str,
    content: str,
    author: str = "human",
    *,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> dict[str, Any]:
    note_id = uuid.uuid4().hex
    now = utc_now()
    with db.session() as conn:
        if not fetch_one(
            conn, "SELECT id FROM leads WHERE id = ? AND workspace_id = ?", (lead_id, workspace_id)
        ):
            raise LookupError("Lead not found.")
        conn.execute(
            """
            INSERT INTO lead_notes (id, workspace_id, lead_id, content, author, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (note_id, workspace_id, lead_id, content.strip(), author, now),
        )
        conn.execute(
            """
            INSERT INTO lead_events (workspace_id, lead_id, type, message, metadata, created_at)
            SELECT ?, id, 'lead.note_added', ?, ?, ? FROM leads WHERE id = ? AND workspace_id = ?
            """,
            (
                workspace_id,
                "A note was added by a human reviewer.",
                json.dumps({"note_id": note_id}),
                now,
                lead_id,
                workspace_id,
            ),
        )
        row = fetch_one(
            conn, "SELECT * FROM lead_notes WHERE id = ? AND workspace_id = ?", (note_id, workspace_id)
        )
    return row  # type: ignore[return-value]


def add_tag(
    db: Database,
    lead_id: str,
    tag: str,
    *,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> list[str]:
    clean = re.sub(r"\s+", " ", tag).strip()[:50]
    if not clean:
        raise ValueError("tag cannot be empty.")
    with db.session() as conn:
        if not fetch_one(
            conn, "SELECT id FROM leads WHERE id = ? AND workspace_id = ?", (lead_id, workspace_id)
        ):
            raise LookupError("Lead not found.")
        conn.execute(
            """
            INSERT OR IGNORE INTO lead_tags (workspace_id, lead_id, tag, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (workspace_id, lead_id, clean, utc_now()),
        )
        rows = fetch_all(
            conn,
            "SELECT tag FROM lead_tags WHERE workspace_id = ? AND lead_id = ? ORDER BY tag",
            (workspace_id, lead_id),
        )
    return [row["tag"] for row in rows]


def remove_tag(
    db: Database,
    lead_id: str,
    tag: str,
    *,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> list[str]:
    with db.session() as conn:
        if not fetch_one(
            conn, "SELECT id FROM leads WHERE id = ? AND workspace_id = ?", (lead_id, workspace_id)
        ):
            raise LookupError("Lead not found.")
        conn.execute(
            "DELETE FROM lead_tags WHERE workspace_id = ? AND lead_id = ? AND tag = ?",
            (workspace_id, lead_id, tag),
        )
        rows = fetch_all(
            conn,
            "SELECT tag FROM lead_tags WHERE workspace_id = ? AND lead_id = ? ORDER BY tag",
            (workspace_id, lead_id),
        )
    return [row["tag"] for row in rows]


def delete_lead(db: Database, lead_id: str, *, workspace_id: str = DEFAULT_WORKSPACE_ID) -> None:
    with db.session() as conn:
        current = fetch_one(
            conn, "SELECT * FROM leads WHERE id = ? AND workspace_id = ?", (lead_id, workspace_id)
        )
        if not current:
            raise LookupError("Lead not found.")
        conn.execute(
            "DELETE FROM leads WHERE id = ? AND workspace_id = ?", (lead_id, workspace_id)
        )
        log_activity(
            conn,
            "lead.deleted",
            f"Lead “{current['company_name']}” was deleted.",
            metadata={"lead_id": lead_id},
            workspace_id=workspace_id,
        )


def check_duplicate(
    db: Database, data: dict[str, Any], *, workspace_id: str = DEFAULT_WORKSPACE_ID
) -> dict[str, Any] | None:
    payload = normalize_lead_payload(data)
    with db.session() as conn:
        duplicate = find_duplicate(conn, payload, workspace_id)
        if not duplicate:
            return None
        lead = fetch_one(
            conn, LEAD_SELECT + " WHERE l.id = ? AND l.workspace_id = ?", (duplicate["lead_id"], workspace_id)
        )
    return {"duplicate": duplicate, "lead": lead}


CSV_ALIASES = {
    "company_name": ("company_name", "name", "company", "business_name", "organization"),
    "website": ("website", "url", "domain", "site", "web"),
    "country": ("country", "country_name"),
    "region": ("region", "state", "province"),
    "city": ("city", "locality", "town"),
    "industry": ("industry", "sector", "category"),
    "company_size": ("company_size", "size", "employees"),
    "description": ("description", "about", "summary", "notes"),
    "email": ("email", "contact_email", "business_email"),
    "phone": ("phone", "contact_phone", "telephone"),
    "contact_page": ("contact_page", "contact_url"),
    "social_links": ("social_links", "socials", "profiles"),
    "source_urls": ("source_urls", "source_url", "sources"),
    "tags": ("tags", "labels"),
    "verification_status": ("verification_status", "verified"),
}


def _row_value(row: dict[str, str], field: str) -> str | None:
    lowered = {str(key).strip().lower(): value for key, value in row.items() if key is not None}
    for alias in CSV_ALIASES.get(field, (field,)):
        if alias in lowered and clean_text(lowered[alias]):
            return clean_text(lowered[alias])
    return None


def import_csv(
    db: Database,
    csv_text: str,
    *,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
    campaign_id: str | None = None,
    default_country: str | None = None,
    default_industry: str | None = None,
) -> dict[str, Any]:
    text = csv_text.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV has no header row.")
    created: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    skipped = 0
    with db.session() as conn:
        if campaign_id and not fetch_one(
            conn, "SELECT id FROM campaigns WHERE id = ? AND workspace_id = ?", (campaign_id, workspace_id)
        ):
            raise ValueError("campaign_id does not exist.")
        for index, row in enumerate(reader, start=2):
            if index > 2002:
                errors.append({"row": index, "error": "CSV import is limited to 2000 data rows."})
                break
            company = _row_value(row, "company_name")
            if not company:
                skipped += 1
                continue
            data = {
                "company_name": company,
                "website": _row_value(row, "website"),
                "country": _row_value(row, "country") or default_country,
                "region": _row_value(row, "region"),
                "city": _row_value(row, "city"),
                "industry": _row_value(row, "industry") or default_industry,
                "company_size": _row_value(row, "company_size") or "unknown",
                "description": _row_value(row, "description"),
                "email": _row_value(row, "email"),
                "phone": _row_value(row, "phone"),
                "contact_page": _row_value(row, "contact_page"),
                "social_links": _row_value(row, "social_links"),
                "source_urls": _row_value(row, "source_urls"),
                "tags": _row_value(row, "tags"),
                "verification_status": _row_value(row, "verification_status") or "unverified",
                "discovery_source": "csv",
                "provider_id": "csv",
                "campaign_id": campaign_id,
                "pipeline_stage": "discovered",
            }
            try:
                payload = normalize_lead_payload(data)
                lead = _insert_lead(conn, payload, workspace_id=workspace_id)
            except DuplicateLead as exc:
                duplicates.append(
                    {
                        "row": index,
                        "company_name": company,
                        "duplicate_lead_id": exc.lead_id,
                        "reason": str(exc),
                    }
                )
            except ValueError as exc:
                errors.append({"row": index, "company_name": company, "error": str(exc)})
            else:
                created.append(
                    {
                        "row": index,
                        "id": lead["id"],
                        "company_name": lead["company_name"],
                        "simulated_label": None,
                    }
                )
    if created:
        with db.session() as conn:
            log_activity(
                conn,
                "lead.csv_imported",
                f"CSV import saved {len(created)} lead(s); {len(duplicates)} duplicate(s) skipped.",
                metadata={
                    "created": len(created),
                    "duplicates": len(duplicates),
                    "errors": len(errors),
                    "skipped": skipped,
                    "campaign_id": campaign_id,
                },
                workspace_id=workspace_id,
            )
    return {
        "created_count": len(created),
        "duplicate_count": len(duplicates),
        "error_count": len(errors),
        "skipped_count": skipped,
        "created": created[:100],
        "duplicates": duplicates[:100],
        "errors": errors[:100],
        "message": (
            f"Imported {len(created)} lead(s); skipped {len(duplicates)} duplicate(s) and "
            f"{len(errors)} invalid row(s)."
        ),
    }
