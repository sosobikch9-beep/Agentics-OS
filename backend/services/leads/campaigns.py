"""Campaign workflow: Validate → Discover → Deduplicate → Enrich → Qualify →
Review → Save → Report.

Every stage is persisted in ``campaign_steps`` and the campaign counters are
updated from real work. A campaign never pretends to run, never invents leads,
and never sends outreach.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from ...database import Database, fetch_all, fetch_one, utc_now
from ...tenancy import DEFAULT_WORKSPACE_ID
from ..activity import log_activity
from ..llm import LLMProvider
from . import crm, dedup, qualification
from .providers import (
    ProviderError,
    discovery_summary,
    get_provider,
    live_discovery_available,
    research_public_website,
)

STAGES = (
    "validate",
    "discover",
    "deduplicate",
    "enrich",
    "qualify",
    "review",
    "save",
    "report",
)
STAGE_LABELS = {
    "validate": "Validate",
    "discover": "Discover",
    "deduplicate": "Deduplicate",
    "enrich": "Enrich",
    "qualify": "Qualify",
    "review": "Review",
    "save": "Save",
    "report": "Report",
}
CAMPAIGN_SELECT = "SELECT * FROM campaigns"


class CampaignConflict(RuntimeError):
    pass


def _json(value: Any, fallback: Any) -> Any:
    if value is None:
        return fallback
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def campaign_row(row: dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    data["search_terms"] = _json(row.get("search_terms"), [])
    data["sources"] = _json(row.get("sources"), [])
    data["warnings"] = _json(row.get("warnings"), [])
    data["report"] = _json(row.get("report"), None)
    return data


def ensure_steps(conn, campaign_id: str, workspace_id: str) -> None:
    now = utc_now()
    for stage in STAGES:
        conn.execute(
            """
            INSERT OR IGNORE INTO campaign_steps
                (workspace_id, campaign_id, stage, status, metadata, created_at)
            VALUES (?, ?, ?, 'pending', '{}', ?)
            """,
            (workspace_id, campaign_id, stage, now),
        )


def _step(
    conn,
    campaign_id: str,
    workspace_id: str,
    stage: str,
    status: str,
    *,
    message: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    now = utc_now()
    started = now if status == "running" else None
    completed = now if status in ("completed", "failed", "skipped", "cancelled") else None
    conn.execute(
        """
        UPDATE campaign_steps
        SET status = ?,
            message = COALESCE(?, message),
            metadata = ?,
            started_at = CASE WHEN ? IS NOT NULL THEN COALESCE(started_at, ?) ELSE started_at END,
            completed_at = COALESCE(?, completed_at)
        WHERE workspace_id = ? AND campaign_id = ? AND stage = ?
        """,
        (
            status,
            message,
            json.dumps(metadata or {}),
            started,
            started,
            completed,
            workspace_id,
            campaign_id,
            stage,
        ),
    )


def _progress(conn, campaign_id: str, workspace_id: str) -> None:
    steps = fetch_all(
        conn,
        "SELECT status FROM campaign_steps WHERE workspace_id = ? AND campaign_id = ?",
        (workspace_id, campaign_id),
    )
    if not steps:
        percent = 0
    else:
        score = 0.0
        for step in steps:
            if step["status"] in ("completed", "skipped"):
                score += 1
            elif step["status"] == "running":
                score += 0.5
        percent = min(100, int(round(score / len(STAGES) * 100)))
    running = fetch_one(
        conn,
        "SELECT stage FROM campaign_steps WHERE workspace_id = ? AND campaign_id = ? AND status = 'running' LIMIT 1",
        (workspace_id, campaign_id),
    )
    stage = running["stage"] if running else "draft"
    if percent >= 100:
        stage = "completed"
    conn.execute(
        "UPDATE campaigns SET progress_percent = ?, progress_stage = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
        (percent, stage, utc_now(), campaign_id, workspace_id),
    )


def _update(conn, campaign_id: str, workspace_id: str, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = utc_now()
    assignments = ", ".join(f"{key} = ?" for key in fields)
    conn.execute(
        f"UPDATE campaigns SET {assignments} WHERE id = ? AND workspace_id = ?",
        (*fields.values(), campaign_id, workspace_id),
    )


def _add_warnings(existing: list[str], new: list[str]) -> list[str]:
    result = list(existing)
    for warning in new:
        if warning and warning not in result:
            result.append(warning)
    return result


def create_campaign(
    db: Database, data: dict[str, Any], *, workspace_id: str = DEFAULT_WORKSPACE_ID
) -> dict[str, Any]:
    campaign_id = uuid.uuid4().hex
    now = utc_now()
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO campaigns
                (id, workspace_id, name, description, target_country, target_region,
                 target_industry, company_size, search_terms, sources, max_records,
                 services_offered, qualification_mode, status, progress_stage, progress_percent,
                 warnings, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', 'draft', 0, '[]', ?, ?)
            """,
            (
                campaign_id,
                workspace_id,
                data["name"],
                data.get("description") or "",
                data.get("target_country"),
                data.get("target_region"),
                data.get("target_industry"),
                data.get("company_size") or "any",
                json.dumps(data.get("search_terms") or []),
                json.dumps(data.get("sources") or []),
                int(data.get("max_records") or 25),
                data.get("services_offered") or "",
                data.get("qualification_mode") or "heuristic",
                now,
                now,
            ),
        )
        ensure_steps(conn, campaign_id, workspace_id)
        log_activity(
            conn,
            "campaign.created",
            f"Campaign “{data['name']}” was created. It has not run yet.",
            metadata={"campaign_id": campaign_id},
            workspace_id=workspace_id,
        )
        row = fetch_one(conn, CAMPAIGN_SELECT + " WHERE id = ? AND workspace_id = ?", (campaign_id, workspace_id))
    return campaign_row(row)  # type: ignore[arg-type]


def list_campaigns(
    db: Database,
    *,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
    status: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    where = ["workspace_id = ?"]
    params: list[Any] = [workspace_id]
    if status:
        where.append("status = ?")
        params.append(status)
    if q:
        where.append("(LOWER(name) LIKE ? OR LOWER(description) LIKE ?)")
        needle = f"%{q.strip().lower()}%"
        params.extend([needle, needle])
    where_sql = " WHERE " + " AND ".join(where)
    with db.session() as conn:
        total = fetch_one(conn, "SELECT COUNT(*) AS c FROM campaigns" + where_sql, tuple(params))
        rows = fetch_all(
            conn,
            CAMPAIGN_SELECT + where_sql + " ORDER BY created_at DESC LIMIT ? OFFSET ?",
            tuple(params + [limit, offset]),
        )
    return [campaign_row(row) for row in rows], int(total["c"] if total else 0)


def get_campaign(
    db: Database, campaign_id: str, *, workspace_id: str = DEFAULT_WORKSPACE_ID
) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(conn, CAMPAIGN_SELECT + " WHERE id = ? AND workspace_id = ?", (campaign_id, workspace_id))
        if not row:
            raise LookupError("Campaign not found.")
        steps = fetch_all(
            conn,
            "SELECT * FROM campaign_steps WHERE workspace_id = ? AND campaign_id = ? ORDER BY id",
            (workspace_id, campaign_id),
        )
    data = campaign_row(row)
    data["steps"] = steps
    data["discovery"] = discovery_summary()
    return data


def update_campaign(
    db: Database,
    campaign_id: str,
    data: dict[str, Any],
    *,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> dict[str, Any]:
    with db.session() as conn:
        current = fetch_one(
            conn, "SELECT * FROM campaigns WHERE id = ? AND workspace_id = ?", (campaign_id, workspace_id)
        )
        if not current:
            raise LookupError("Campaign not found.")
        if current["status"] == "running":
            raise CampaignConflict("A running campaign cannot be edited.")
        fields: dict[str, Any] = {}
        for key in (
            "name",
            "description",
            "target_country",
            "target_region",
            "target_industry",
            "company_size",
            "services_offered",
            "qualification_mode",
        ):
            if key in data:
                fields[key] = data[key]
        if "max_records" in data:
            fields["max_records"] = int(data["max_records"])
        if "search_terms" in data:
            fields["search_terms"] = json.dumps(data["search_terms"] or [])
        if "sources" in data:
            fields["sources"] = json.dumps(data["sources"] or [])
        if not fields:
            raise ValueError("No fields to update.")
        fields.update(
            {
                "status": "draft",
                "progress_stage": "draft",
                "progress_percent": 0,
                "discovered_count": 0,
                "duplicate_count": 0,
                "enriched_count": 0,
                "qualified_count": 0,
                "saved_count": 0,
                "error_count": 0,
                "warnings": "[]",
                "last_error": None,
                "report": None,
                "started_at": None,
                "completed_at": None,
            }
        )
        _update(conn, campaign_id, workspace_id, **fields)
        for stage in STAGES:
            conn.execute(
                """
                UPDATE campaign_steps
                SET status = 'pending', message = NULL, metadata = '{}', started_at = NULL, completed_at = NULL
                WHERE workspace_id = ? AND campaign_id = ? AND stage = ?
                """,
                (workspace_id, campaign_id, stage),
            )
        row = fetch_one(conn, CAMPAIGN_SELECT + " WHERE id = ? AND workspace_id = ?", (campaign_id, workspace_id))
    return campaign_row(row)  # type: ignore[arg-type]


def validate_definition(campaign: dict[str, Any]) -> dict[str, Any]:
    sources = list(campaign.get("sources") or [])
    errors: list[str] = []
    warnings: list[str] = []
    source_status: list[dict[str, Any]] = []
    discovery_available = 0
    if not campaign.get("name"):
        errors.append("Campaign name is required.")
    if int(campaign.get("max_records") or 0) < 1:
        errors.append("max_records must be at least 1.")
    if not sources:
        errors.append("Choose at least one source. Add a live API source, the SIMULATED source, or import leads manually.")
    for source in sources:
        provider = get_provider(source)
        if not provider:
            errors.append(f"Unknown source '{source}'.")
            continue
        status = provider.status()
        source_status.append(status)
        if provider.info.kind == "enrichment":
            warnings.append(
                f"“{provider.info.name}” enriches leads that already have a website; it does not discover new companies."
            )
        elif provider.info.kind == "manual":
            warnings.append(f"“{provider.info.name}” does not discover new records; use the lead import tools instead.")
        elif provider.info.kind == "discovery":
            if provider.available:
                discovery_available += 1
            else:
                warnings.append(f"“{provider.info.name}” is not configured and will be skipped. {provider.info.note}")
    if discovery_available == 0:
        errors.append(
            "No discovery source is available. Configure a live search/directory API or select the SIMULATED source."
        )
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "sources": source_status,
        "discovery_available": discovery_available,
        "live_discovery_available": live_discovery_available(),
    }


def validate_campaign(
    db: Database, campaign_id: str, *, workspace_id: str = DEFAULT_WORKSPACE_ID
) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn, CAMPAIGN_SELECT + " WHERE id = ? AND workspace_id = ?", (campaign_id, workspace_id)
        )
        if not row:
            raise LookupError("Campaign not found.")
        campaign = campaign_row(row)
        expected = {
            "validate",
            "discover",
            "deduplicate",
            "enrich",
            "qualify",
            "review",
            "save",
            "report",
        }
        existing = {
            item["stage"]
            for item in fetch_all(
                conn,
                "SELECT stage FROM campaign_steps WHERE workspace_id = ? AND campaign_id = ?",
                (workspace_id, campaign_id),
            )
        }
        if expected - existing:
            ensure_steps(conn, campaign_id, workspace_id)
        result = validate_definition(campaign)
        now = utc_now()
        _step(
            conn,
            campaign_id,
            workspace_id,
            "validate",
            "completed" if result["valid"] else "failed",
            message=(
                f"Validated with {result['discovery_available']} discovery source(s)."
                if result["valid"]
                else "; ".join(result["errors"])
            ),
            metadata=result,
        )
        _update(
            conn,
            campaign_id,
            workspace_id,
            status="validated" if result["valid"] else "draft",
            progress_stage="validate" if result["valid"] else "draft",
            progress_percent=12 if result["valid"] else 0,
            warnings=json.dumps(result["warnings"]),
            last_error=None if result["valid"] else "; ".join(result["errors"]),
        )
        if result["valid"]:
            log_activity(
                conn,
                "campaign.validated",
                f"Campaign “{campaign['name']}” passed validation. It has not run yet.",
                metadata={"campaign_id": campaign_id},
                workspace_id=workspace_id,
            )
        _progress(conn, campaign_id, workspace_id) if result["valid"] else None
        updated = fetch_one(
            conn, CAMPAIGN_SELECT + " WHERE id = ? AND workspace_id = ?", (campaign_id, workspace_id)
        )
    return {"campaign": campaign_row(updated), **result}  # type: ignore[arg-type]


def start_campaign(
    db: Database, campaign_id: str, *, workspace_id: str = DEFAULT_WORKSPACE_ID
) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn, CAMPAIGN_SELECT + " WHERE id = ? AND workspace_id = ?", (campaign_id, workspace_id)
        )
        if not row:
            raise LookupError("Campaign not found.")
        if row["status"] == "running":
            raise CampaignConflict("This campaign is already running.")
        ensure_steps(conn, campaign_id, workspace_id)
        now = utc_now()
        _update(
            conn,
            campaign_id,
            workspace_id,
            status="running",
            started_at=now,
            completed_at=None,
            progress_stage="validate",
            progress_percent=0,
            discovered_count=0,
            duplicate_count=0,
            enriched_count=0,
            qualified_count=0,
            saved_count=0,
            error_count=0,
            warnings="[]",
            last_error=None,
            report=None,
        )
        for stage in STAGES:
            conn.execute(
                """
                UPDATE campaign_steps
                SET status = 'pending', message = NULL, metadata = '{}', started_at = NULL, completed_at = NULL
                WHERE workspace_id = ? AND campaign_id = ? AND stage = ?
                """,
                (workspace_id, campaign_id, stage),
            )
        log_activity(
            conn,
            "campaign.started",
            f"Campaign “{row['name']}” started its real workflow.",
            metadata={"campaign_id": campaign_id},
            workspace_id=workspace_id,
        )
        updated = fetch_one(
            conn, CAMPAIGN_SELECT + " WHERE id = ? AND workspace_id = ?", (campaign_id, workspace_id)
        )
    return campaign_row(updated)  # type: ignore[arg-type]


def cancel_campaign(
    db: Database, campaign_id: str, *, workspace_id: str = DEFAULT_WORKSPACE_ID
) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn, CAMPAIGN_SELECT + " WHERE id = ? AND workspace_id = ?", (campaign_id, workspace_id)
        )
        if not row:
            raise LookupError("Campaign not found.")
        if row["status"] not in ("running", "validated", "draft"):
            raise CampaignConflict(f"A campaign in status '{row['status']}' cannot be cancelled.")
        _update(
            conn,
            campaign_id,
            workspace_id,
            status="cancelled",
            completed_at=utc_now(),
            last_error="Cancelled by user. No further stages will run.",
        )
        conn.execute(
            """
            UPDATE campaign_steps
            SET status = 'cancelled', completed_at = COALESCE(completed_at, ?)
            WHERE workspace_id = ? AND campaign_id = ? AND status = 'running'
            """,
            (utc_now(), workspace_id, campaign_id),
        )
        log_activity(
            conn,
            "campaign.cancelled",
            f"Campaign “{row['name']}” was cancelled by a human.",
            metadata={"campaign_id": campaign_id},
            workspace_id=workspace_id,
        )
        updated = fetch_one(
            conn, CAMPAIGN_SELECT + " WHERE id = ? AND workspace_id = ?", (campaign_id, workspace_id)
        )
    return campaign_row(updated)  # type: ignore[arg-type]


def _is_cancelled(db: Database, campaign_id: str, workspace_id: str) -> bool:
    with db.session() as conn:
        row = fetch_one(
            conn, "SELECT status FROM campaigns WHERE id = ? AND workspace_id = ?", (campaign_id, workspace_id)
        )
    return bool(row and row["status"] == "cancelled")


def _fail(
    db: Database,
    campaign_id: str,
    workspace_id: str,
    stage: str,
    message: str,
    warnings: list[str],
) -> None:
    with db.session() as conn:
        current = fetch_one(
            conn, "SELECT status FROM campaigns WHERE id = ? AND workspace_id = ?", (campaign_id, workspace_id)
        )
        if current and current["status"] == "cancelled":
            return
        _step(conn, campaign_id, workspace_id, stage, "failed", message=message)
        _update(
            conn,
            campaign_id,
            workspace_id,
            status="failed",
            completed_at=utc_now(),
            last_error=message[:2000],
            warnings=json.dumps(warnings),
        )
        _progress(conn, campaign_id, workspace_id)
        log_activity(
            conn,
            "campaign.failed",
            f"Campaign failed at {STAGE_LABELS.get(stage, stage)}: {message}",
            metadata={"campaign_id": campaign_id, "stage": stage},
            workspace_id=workspace_id,
        )


async def run_campaign(
    db: Database,
    campaign_id: str,
    provider: LLMProvider | None,
    settings: dict[str, Any],
    *,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> None:
    """Execute the persisted workflow. This function never sends outreach."""

    stage = "validate"
    warnings: list[str] = []
    try:
        with db.session() as conn:
            row = fetch_one(
                conn, CAMPAIGN_SELECT + " WHERE id = ? AND workspace_id = ?", (campaign_id, workspace_id)
            )
        if not row:
            raise LookupError("Campaign not found.")
        campaign = campaign_row(row)
        sources = list(campaign.get("sources") or [])
        threshold = int(settings.get("lead_score_threshold", 60))

        # ---- Validate ----------------------------------------------------
        with db.session() as conn:
            ensure_steps(conn, campaign_id, workspace_id)
            _step(conn, campaign_id, workspace_id, "validate", "running", message="Checking campaign definition.")
            _progress(conn, campaign_id, workspace_id)
        validation = validate_definition(campaign)
        warnings = _add_warnings(warnings, validation["warnings"])
        if not validation["valid"]:
            _fail(db, campaign_id, workspace_id, "validate", " ".join(validation["errors"]), warnings)
            return
        with db.session() as conn:
            _step(
                conn,
                campaign_id,
                workspace_id,
                "validate",
                "completed",
                message=f"Validated {validation['discovery_available']} discovery source(s).",
                metadata=validation,
            )
            _update(conn, campaign_id, workspace_id, warnings=json.dumps(warnings))
            _progress(conn, campaign_id, workspace_id)

        if _is_cancelled(db, campaign_id, workspace_id):
            return

        # ---- Discover ----------------------------------------------------
        stage = "discover"
        with db.session() as conn:
            _step(conn, campaign_id, workspace_id, "discover", "running", message="Calling configured discovery providers.")
            _progress(conn, campaign_id, workspace_id)
        candidates: list[dict[str, Any]] = []
        provider_reports: list[dict[str, Any]] = []
        errors = 0
        for source in sources:
            if _is_cancelled(db, campaign_id, workspace_id):
                return
            found = get_provider(source)
            if not found or found.info.kind != "discovery":
                continue
            if not found.available:
                warnings.append(f"Skipped unavailable source “{found.info.name}”: {found.info.note}")
                provider_reports.append({"id": source, "status": "unavailable"})
                continue
            try:
                records = await found.discover(campaign)
            except ProviderError as exc:
                errors += 1
                warnings.append(f"Source “{found.info.name}” failed: {exc}")
                provider_reports.append({"id": source, "status": "failed", "error": str(exc)})
                continue
            except Exception as exc:  # defensive
                errors += 1
                warnings.append(f"Source “{found.info.name}” failed unexpectedly ({type(exc).__name__}).")
                provider_reports.append({"id": source, "status": "failed", "error": type(exc).__name__})
                continue
            else:
                candidates.extend(records)
                provider_reports.append({"id": source, "status": "ok", "records": len(records)})
        discovered_count = len(candidates)
        if not candidates:
            warnings.append(
                "No records were returned by the available discovery sources. No leads were invented."
            )
        with db.session() as conn:
            _step(
                conn,
                campaign_id,
                workspace_id,
                "discover",
                "completed",
                message=f"Discovered {discovered_count} raw record(s) from {len(provider_reports)} source(s).",
                metadata={"providers": provider_reports, "raw_records": discovered_count},
            )
            _update(
                conn,
                campaign_id,
                workspace_id,
                discovered_count=discovered_count,
                error_count=errors,
                warnings=json.dumps(warnings),
            )
            _progress(conn, campaign_id, workspace_id)

        if _is_cancelled(db, campaign_id, workspace_id):
            return

        # ---- Deduplicate -------------------------------------------------
        stage = "deduplicate"
        with db.session() as conn:
            _step(conn, campaign_id, workspace_id, "deduplicate", "running", message="Checking normalized identities.")
            _progress(conn, campaign_id, workspace_id)
        unique: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        duplicates = 0
        with db.session() as conn:
            for candidate in candidates:
                identities = {(item.type, item.value) for item in dedup.identities_for(candidate)}
                if identities & seen:
                    duplicates += 1
                    continue
                existing = dedup.find_duplicate(conn, candidate, workspace_id)
                if existing:
                    duplicates += 1
                    continue
                seen.update(identities)
                unique.append(candidate)
        truncated = max(0, len(unique) - int(campaign.get("max_records") or 25))
        if truncated:
            warnings.append(
                f"{truncated} unique record(s) were not processed because max_records is "
                f"{campaign.get('max_records')}."
            )
            unique = unique[: int(campaign.get("max_records") or 25)]
        with db.session() as conn:
            _step(
                conn,
                campaign_id,
                workspace_id,
                "deduplicate",
                "completed",
                message=f"Kept {len(unique)} unique record(s); skipped {duplicates} duplicate(s).",
                metadata={"unique": len(unique), "duplicates": duplicates, "truncated": truncated},
            )
            _update(
                conn,
                campaign_id,
                workspace_id,
                duplicate_count=duplicates,
                warnings=json.dumps(warnings),
            )
            _progress(conn, campaign_id, workspace_id)

        if _is_cancelled(db, campaign_id, workspace_id):
            return

        # ---- Enrich ------------------------------------------------------
        stage = "enrich"
        enrich_requested = "website" in sources and bool(settings.get("lead_web_research", True))
        enriched = 0
        if not enrich_requested:
            with db.session() as conn:
                _step(
                    conn,
                    campaign_id,
                    workspace_id,
                    "enrich",
                    "skipped",
                    message=(
                        "Website enrichment was not selected, or public website research is disabled in Settings."
                    ),
                )
                _progress(conn, campaign_id, workspace_id)
        else:
            with db.session() as conn:
                _step(conn, campaign_id, workspace_id, "enrich", "running", message="Reading public company websites.")
                _progress(conn, campaign_id, workspace_id)
            for candidate in unique:
                if _is_cancelled(db, campaign_id, workspace_id):
                    return
                if not candidate.get("website") or candidate.get("is_simulated"):
                    continue
                try:
                    research = await research_public_website(candidate)
                except Exception as exc:
                    warnings.append(
                        f"Website research failed for “{candidate.get('company_name')}” ({type(exc).__name__})."
                    )
                    continue
                if research.get("warnings"):
                    for warning in research["warnings"]:
                        warnings.append(f"{candidate.get('company_name')}: {warning}")
                if research.get("updates"):
                    candidate.update(research["updates"])
                    enriched += 1
            with db.session() as conn:
                _step(
                    conn,
                    campaign_id,
                    workspace_id,
                    "enrich",
                    "completed",
                    message=f"Enriched {enriched} lead(s) from public websites without guessing missing fields.",
                    metadata={"enriched": enriched},
                )
                _update(
                    conn,
                    campaign_id,
                    workspace_id,
                    enriched_count=enriched,
                    warnings=json.dumps(warnings),
                )
                _progress(conn, campaign_id, workspace_id)

        if _is_cancelled(db, campaign_id, workspace_id):
            return

        # ---- Qualify -----------------------------------------------------
        stage = "qualify"
        with db.session() as conn:
            _step(conn, campaign_id, workspace_id, "qualify", "running", message="Scoring public fit signals.")
            _progress(conn, campaign_id, workspace_id)
        qualified_count = 0
        use_ai_qualification = campaign.get("qualification_mode") == "ai" and provider is not None
        qualification_warning = None
        if campaign.get("qualification_mode") == "ai" and provider is None:
            qualification_warning = (
                "AI qualification was selected but the model provider is disabled; "
                "the transparent heuristic qualifier was used."
            )
            warnings.append(qualification_warning)
        for candidate in unique:
            if use_ai_qualification:
                result = await qualification.evaluate_lead(
                    candidate,
                    campaign,
                    provider=provider,
                    settings=settings,
                    use_ai=True,
                )
                if result.get("warning"):
                    warnings.append(f"{candidate.get('company_name')}: {result['warning']}")
            else:
                result = qualification.heuristic_qualification(
                    candidate,
                    campaign,
                    campaign.get("services_offered"),
                    threshold=threshold,
                )
            candidate["qualification"] = result
            if result["qualified"]:
                qualified_count += 1
        with db.session() as conn:
            _step(
                conn,
                campaign_id,
                workspace_id,
                "qualify",
                "completed",
                message=f"Scored {len(unique)} lead(s); {qualified_count} met the {threshold}-point threshold.",
                metadata={
                    "qualified": qualified_count,
                    "threshold": threshold,
                    "mode": "ai" if use_ai_qualification else "heuristic",
                },
            )
            _update(
                conn,
                campaign_id,
                workspace_id,
                qualified_count=qualified_count,
                warnings=json.dumps(warnings),
            )
            _progress(conn, campaign_id, workspace_id)

        if _is_cancelled(db, campaign_id, workspace_id):
            return

        # ---- Review ------------------------------------------------------
        stage = "review"
        with db.session() as conn:
            _step(conn, campaign_id, workspace_id, "review", "running", message="Summarizing results for human review.")
            _progress(conn, campaign_id, workspace_id)
        review_message = (
            f"Review: {len(unique)} unique lead(s), {qualified_count} at or above the {threshold}-point threshold. "
            "Saving local CRM records does not contact anyone; outreach still requires separate human approval."
        )
        with db.session() as conn:
            _step(
                conn,
                campaign_id,
                workspace_id,
                "review",
                "completed",
                message=review_message,
                metadata={"unique": len(unique), "qualified": qualified_count, "threshold": threshold},
            )
            _update(conn, campaign_id, workspace_id, warnings=json.dumps(warnings))
            _progress(conn, campaign_id, workspace_id)

        if _is_cancelled(db, campaign_id, workspace_id):
            return

        # ---- Save --------------------------------------------------------
        stage = "save"
        with db.session() as conn:
            _step(conn, campaign_id, workspace_id, "save", "running", message="Saving deduplicated CRM records.")
            _progress(conn, campaign_id, workspace_id)
        saved = 0
        with db.session() as conn:
            for candidate in unique:
                candidate["campaign_id"] = campaign_id
                candidate.setdefault("discovery_source", "campaign")
                candidate.setdefault("provider_id", candidate.get("discovery_source"))
                try:
                    payload = crm.normalize_lead_payload(candidate)
                    crm._insert_lead(
                        conn,
                        payload,
                        workspace_id=workspace_id,
                        qualification=candidate.get("qualification"),
                    )
                    saved += 1
                except dedup.DuplicateLead:
                    duplicates += 1
                except ValueError as exc:
                    errors += 1
                    warnings.append(f"Could not save “{candidate.get('company_name')}”: {exc}")
            _step(
                conn,
                campaign_id,
                workspace_id,
                "save",
                "completed",
                message=f"Saved {saved} lead(s) to the CRM; {duplicates} duplicate(s) skipped.",
                metadata={"saved": saved, "duplicates": duplicates, "errors": errors},
            )
            _update(
                conn,
                campaign_id,
                workspace_id,
                saved_count=saved,
                duplicate_count=duplicates,
                error_count=errors,
                warnings=json.dumps(warnings),
            )
            _progress(conn, campaign_id, workspace_id)

        if _is_cancelled(db, campaign_id, workspace_id):
            return

        # ---- Report ------------------------------------------------------
        stage = "report"
        with db.session() as conn:
            _step(conn, campaign_id, workspace_id, "report", "running", message="Writing an honest campaign report.")
            _progress(conn, campaign_id, workspace_id)
        report = {
            "campaign_id": campaign_id,
            "name": campaign["name"],
            "generated_at": utc_now(),
            "qualification_mode": campaign.get("qualification_mode"),
            "threshold": threshold,
            "selected_sources": sources,
            "provider_results": provider_reports,
            "counts": {
                "discovered": discovered_count,
                "duplicates": duplicates,
                "enriched": enriched,
                "qualified": qualified_count,
                "saved": saved,
                "errors": errors,
            },
            "warnings": warnings,
            "no_send": True,
            "notes": [
                "Every saved lead is a local CRM record built from the fields shown in the UI.",
                "No outreach was sent. Drafts require separate human review and approval.",
                "A qualification score is a transparent fit assessment, not purchase intent.",
                "Simulated records are labelled SIMULATED and are not real businesses.",
            ],
        }
        with db.session() as conn:
            _step(
                conn,
                campaign_id,
                workspace_id,
                "report",
                "completed",
                message="Campaign report written. No outreach was sent.",
                metadata={
                    "saved": saved,
                    "qualified": qualified_count,
                    "errors": errors,
                    "no_send": True,
                },
            )
            _update(
                conn,
                campaign_id,
                workspace_id,
                status="completed",
                completed_at=utc_now(),
                report=json.dumps(report),
                warnings=json.dumps(warnings),
                last_error=None,
            )
            _progress(conn, campaign_id, workspace_id)
            log_activity(
                conn,
                "campaign.completed",
                f"Campaign “{campaign['name']}” completed: {saved} saved, {qualified_count} qualified, 0 messages sent.",
                metadata={
                    "campaign_id": campaign_id,
                    "saved": saved,
                    "qualified": qualified_count,
                    "no_send": True,
                },
                workspace_id=workspace_id,
            )
    except Exception as exc:  # defensive: persist a real failure instead of a fake success
        _fail(
            db,
            campaign_id,
            workspace_id,
            stage,
            f"Campaign failed at {STAGE_LABELS.get(stage, stage)}: {type(exc).__name__}: {exc}",
            warnings,
        )


def campaign_report(
    db: Database, campaign_id: str, *, workspace_id: str = DEFAULT_WORKSPACE_ID
) -> dict[str, Any]:
    campaign = get_campaign(db, campaign_id, workspace_id=workspace_id)
    return {
        "campaign": campaign,
        "report": campaign.get("report"),
        "steps": campaign.get("steps", []),
        "message": (
            "This campaign has not produced a report yet."
            if not campaign.get("report")
            else "Report generated from the real campaign run."
        ),
    }
