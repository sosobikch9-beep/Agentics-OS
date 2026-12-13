"""Universal Business Solution Engine (Phase F).

Discovery -> diagnosis -> solution architecture. The engine only diagnoses a
problem when the customer's own assessment contains evidence for it. It never
invents a client, a metric, a benchmark or a promised outcome. Recommendations
are proposals that require human approval; nothing is executed automatically.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from ..database import fetch_all, fetch_one, utc_now

CATEGORIES: list[dict[str, Any]] = [
    {
        "key": "lead_generation",
        "label": "Lead generation",
        "keywords": ("lead", "prospect", "pipeline gap", "no enquiries", "no inquiries", "cold outreach", "demand"),
        "template_id": "lead_capture",
        "integrations": ["crm"],
        "effort": "medium",
        "impact": "high",
    },
    {
        "key": "sales_pipeline",
        "label": "Sales pipeline management",
        "keywords": ("pipeline", "deals", "opportunit", "sales process", "forecast", "closing"),
        "template_id": "crm_management",
        "integrations": ["crm"],
        "effort": "medium",
        "impact": "high",
    },
    {
        "key": "customer_support",
        "label": "Customer support",
        "keywords": ("support", "ticket", "response time", "complaint", "help desk", "questions"),
        "template_id": "customer_response_preparation",
        "integrations": ["email"],
        "effort": "low",
        "impact": "high",
    },
    {
        "key": "marketing_operations",
        "label": "Marketing operations",
        "keywords": ("marketing", "campaign", "newsletter", "content", "social media", "advertis"),
        "template_id": "follow_up_preparation",
        "integrations": ["email"],
        "effort": "medium",
        "impact": "medium",
    },
    {
        "key": "administrative_workload",
        "label": "Administrative workload",
        "keywords": ("admin", "paperwork", "data entry", "manual entry", "spreadsheet", "time consuming"),
        "template_id": None,
        "integrations": ["storage"],
        "effort": "medium",
        "impact": "medium",
    },
    {
        "key": "disconnected_software",
        "label": "Disconnected business software",
        "keywords": ("disconnected", "silo", "multiple tools", "not integrated", "separate systems", "double entry"),
        "template_id": None,
        "integrations": ["webhook", "crm"],
        "effort": "high",
        "impact": "high",
    },
    {
        "key": "repetitive_manual_processes",
        "label": "Repetitive manual processes",
        "keywords": ("repetitive", "manual", "copy paste", "copy-paste", "every day", "routine", "automat"),
        "template_id": None,
        "integrations": ["webhook"],
        "effort": "medium",
        "impact": "high",
    },
    {
        "key": "poor_onboarding",
        "label": "Poor onboarding",
        "keywords": ("onboarding", "new customer setup", "welcome", "first week", "intake"),
        "template_id": "lead_capture",
        "integrations": ["email", "storage"],
        "effort": "medium",
        "impact": "high",
    },
    {
        "key": "unreliable_business_data",
        "label": "Unreliable business data",
        "keywords": ("unreliable", "inaccurate", "data quality", "missing data", "outdated", "stale"),
        "template_id": None,
        "integrations": ["crm", "storage"],
        "effort": "high",
        "impact": "high",
    },
    {
        "key": "duplicate_outdated_records",
        "label": "Duplicate and outdated records",
        "keywords": ("duplicate", "duplicates", "outdated", "same customer", "merge records"),
        "template_id": "crm_management",
        "integrations": ["crm"],
        "effort": "medium",
        "impact": "medium",
    },
    {
        "key": "automation_failures",
        "label": "Automation failures",
        "keywords": ("automation fail", "workflow fail", "broken automation", "zapier", "integration fail"),
        "template_id": None,
        "integrations": ["webhook"],
        "effort": "medium",
        "impact": "high",
    },
    {
        "key": "project_delays",
        "label": "Project delays",
        "keywords": ("delay", "late", "overdue", "missed deadline", "behind schedule"),
        "template_id": None,
        "integrations": ["storage"],
        "effort": "medium",
        "impact": "high",
    },
    {
        "key": "service_delivery_problems",
        "label": "Service delivery problems",
        "keywords": ("delivery", "fulfil", "fulfill", "service quality", "handoff", "hand-off"),
        "template_id": None,
        "integrations": ["storage"],
        "effort": "high",
        "impact": "high",
    },
    {
        "key": "quality_assurance",
        "label": "Quality assurance",
        "keywords": ("quality", "qa", "review", "mistakes", "rework", "errors"),
        "template_id": None,
        "integrations": ["storage"],
        "effort": "medium",
        "impact": "high",
    },
    {
        "key": "customer_retention",
        "label": "Customer retention",
        "keywords": ("retention", "churn", "renewal", "cancel", "lost customer"),
        "template_id": "follow_up_preparation",
        "integrations": ["crm", "email"],
        "effort": "medium",
        "impact": "high",
    },
    {
        "key": "follow_up_management",
        "label": "Follow-up management",
        "keywords": ("follow up", "follow-up", "no response", "forgot", "reminder"),
        "template_id": "follow_up_preparation",
        "integrations": ["email"],
        "effort": "low",
        "impact": "high",
    },
    {
        "key": "subscription_administration",
        "label": "Subscription administration",
        "keywords": ("subscription", "billing", "invoice", "renewal", "plan change"),
        "template_id": None,
        "integrations": ["crm"],
        "effort": "medium",
        "impact": "medium",
    },
    {
        "key": "reporting_analytics",
        "label": "Reporting and analytics",
        "keywords": ("report", "analytics", "dashboard", "kpi", "visibility", "metrics"),
        "template_id": None,
        "integrations": ["storage", "crm"],
        "effort": "medium",
        "impact": "medium",
    },
    {
        "key": "cost_visibility",
        "label": "Cost visibility",
        "keywords": ("cost", "spend", "expense", "budget", "profit", "margin"),
        "template_id": None,
        "integrations": ["storage"],
        "effort": "medium",
        "impact": "medium",
    },
    {
        "key": "documentation_knowledge",
        "label": "Documentation and knowledge management",
        "keywords": ("document", "knowledge", "wiki", "sop", "process document", "training"),
        "template_id": None,
        "integrations": ["storage"],
        "effort": "medium",
        "impact": "medium",
    },
    {
        "key": "employee_task_coordination",
        "label": "Employee task coordination",
        "keywords": ("coordination", "team task", "assignment", "who owns", "handover", "project management"),
        "template_id": None,
        "integrations": ["storage", "webhook"],
        "effort": "medium",
        "impact": "medium",
    },
    {
        "key": "access_control_security",
        "label": "Access control and security",
        "keywords": ("security", "access", "permission", "password", "unauthor", "privacy"),
        "template_id": None,
        "integrations": ["webhook"],
        "effort": "high",
        "impact": "critical",
    },
    {
        "key": "integration_maintenance",
        "label": "Integration maintenance",
        "keywords": ("integration", "api", "connector", "sync", "webhook"),
        "template_id": None,
        "integrations": ["webhook"],
        "effort": "high",
        "impact": "medium",
    },
    {
        "key": "operational_performance",
        "label": "Operational performance",
        "keywords": ("throughput", "efficiency", "productivity", "bottleneck", "slow process", "capacity"),
        "template_id": None,
        "integrations": ["storage"],
        "effort": "high",
        "impact": "high",
    },
    {
        "key": "customer_experience",
        "label": "Customer experience",
        "keywords": ("experience", "satisfaction", "nps", "feedback", "unhappy", "confusing"),
        "template_id": "customer_response_preparation",
        "integrations": ["email", "crm"],
        "effort": "medium",
        "impact": "high",
    },
]

_CATEGORY_BY_KEY = {category["key"]: category for category in CATEGORIES}

SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}


class AssessmentNotFound(LookupError):
    pass


class AssessmentConflict(RuntimeError):
    pass


def _json_list(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if str(item).strip()]
    try:
        data = json.loads(value or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    return [str(item) for item in data if str(item).strip()] if isinstance(data, list) else []


def categories() -> list[dict[str, Any]]:
    return [
        {
            "key": category["key"],
            "label": category["label"],
            "template_id": category["template_id"],
            "integrations": category["integrations"],
            "effort": category["effort"],
            "impact": category["impact"],
        }
        for category in CATEGORIES
    ]


def _completeness(
    *,
    industry: str,
    goals: list[str],
    tools: list[str],
    processes: list[str],
    pain_points: list[str],
) -> float:
    fields = [
        bool(industry.strip()),
        bool(goals),
        bool(tools),
        bool(processes),
        bool(pain_points),
    ]
    return round(sum(1 for field in fields if field) / len(fields), 2)


def _assessment_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "company_name": row["company_name"],
        "industry": row.get("industry", ""),
        "company_size": row.get("company_size", ""),
        "goals": _json_list(row.get("goals_json")),
        "tools": _json_list(row.get("tools_json")),
        "processes": _json_list(row.get("processes_json")),
        "pain_points": _json_list(row.get("pain_points_json")),
        "notes": row.get("notes", ""),
        "completeness": float(row.get("completeness") or 0),
        "status": row.get("status", "draft"),
        "created_by": row.get("created_by"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def create_assessment(
    db,
    workspace_id: str,
    *,
    company_name: str,
    industry: str = "",
    company_size: str = "",
    goals: list[str] | None = None,
    tools: list[str] | None = None,
    processes: list[str] | None = None,
    pain_points: list[str] | None = None,
    notes: str = "",
    created_by: str | None = None,
) -> dict[str, Any]:
    cleaned = company_name.strip()
    if len(cleaned) < 2:
        raise AssessmentConflict("Company name must be at least 2 characters.")
    goals_list = list(goals or [])
    tools_list = list(tools or [])
    processes_list = list(processes or [])
    pain_list = list(pain_points or [])
    now = utc_now()
    assessment_id = uuid.uuid4().hex
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO business_assessments
                (id, workspace_id, company_name, industry, company_size, goals_json,
                 tools_json, processes_json, pain_points_json, notes, completeness,
                 status, created_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?)
            """,
            (
                assessment_id,
                workspace_id,
                cleaned[:160],
                industry.strip()[:120],
                company_size.strip()[:60],
                json.dumps(goals_list),
                json.dumps(tools_list),
                json.dumps(processes_list),
                json.dumps(pain_list),
                notes[:4000],
                _completeness(
                    industry=industry,
                    goals=goals_list,
                    tools=tools_list,
                    processes=processes_list,
                    pain_points=pain_list,
                ),
                created_by,
                now,
                now,
            ),
        )
        row = fetch_one(conn, "SELECT * FROM business_assessments WHERE id = ?", (assessment_id,))
    assert row is not None
    return _assessment_public(row)


def update_assessment(db, workspace_id: str, assessment_id: str, **fields: Any) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM business_assessments WHERE id = ? AND workspace_id = ?",
            (assessment_id, workspace_id),
        )
        if not row:
            raise AssessmentNotFound("Assessment not found.")
        payload = {
            "company_name": fields.get("company_name", row["company_name"]),
            "industry": fields.get("industry", row.get("industry", "")),
            "company_size": fields.get("company_size", row.get("company_size", "")),
            "goals": _json_list(fields["goals"]) if "goals" in fields else _json_list(row.get("goals_json")),
            "tools": _json_list(fields["tools"]) if "tools" in fields else _json_list(row.get("tools_json")),
            "processes": _json_list(fields["processes"]) if "processes" in fields else _json_list(row.get("processes_json")),
            "pain_points": _json_list(fields["pain_points"]) if "pain_points" in fields else _json_list(row.get("pain_points_json")),
            "notes": fields.get("notes", row.get("notes", "")),
        }
        if len(str(payload["company_name"]).strip()) < 2:
            raise AssessmentConflict("Company name must be at least 2 characters.")
        completeness = _completeness(
            industry=str(payload["industry"]),
            goals=payload["goals"],
            tools=payload["tools"],
            processes=payload["processes"],
            pain_points=payload["pain_points"],
        )
        conn.execute(
            """
            UPDATE business_assessments
            SET company_name = ?, industry = ?, company_size = ?, goals_json = ?,
                tools_json = ?, processes_json = ?, pain_points_json = ?, notes = ?,
                completeness = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (
                str(payload["company_name"]).strip()[:160],
                str(payload["industry"]).strip()[:120],
                str(payload["company_size"]).strip()[:60],
                json.dumps(payload["goals"]),
                json.dumps(payload["tools"]),
                json.dumps(payload["processes"]),
                json.dumps(payload["pain_points"]),
                str(payload["notes"])[:4000],
                completeness,
                utc_now(),
                assessment_id,
                workspace_id,
            ),
        )
        updated = fetch_one(conn, "SELECT * FROM business_assessments WHERE id = ?", (assessment_id,))
    assert updated is not None
    return _assessment_public(updated)


def get_assessment(db, workspace_id: str, assessment_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM business_assessments WHERE id = ? AND workspace_id = ?",
            (assessment_id, workspace_id),
        )
        if not row:
            raise AssessmentNotFound("Assessment not found.")
        problems = fetch_all(
            conn,
            "SELECT * FROM business_problems WHERE workspace_id = ? AND assessment_id = ? "
            "ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END",
            (workspace_id, assessment_id),
        )
        recommendations = fetch_all(
            conn,
            "SELECT * FROM solution_recommendations WHERE workspace_id = ? AND assessment_id = ? "
            "ORDER BY created_at",
            (workspace_id, assessment_id),
        )
    data = _assessment_public(row)
    data["problems"] = [_problem_public(item) for item in problems]
    data["recommendations"] = [_recommendation_public(item) for item in recommendations]
    return data


def list_assessments(db, workspace_id: str, limit: int = 100) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM business_assessments WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?",
            (workspace_id, limit),
        )
        result = []
        for row in rows:
            problems = fetch_one(
                conn,
                "SELECT COUNT(*) AS c FROM business_problems WHERE workspace_id = ? AND assessment_id = ?",
                (workspace_id, row["id"]),
            )
            item = _assessment_public(row)
            item["problem_count"] = int((problems or {}).get("c") or 0)
            result.append(item)
    return result


def _problem_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "assessment_id": row["assessment_id"],
        "category": row["category"],
        "title": row["title"],
        "description": row.get("description", ""),
        "severity": row.get("severity", "medium"),
        "confidence": float(row.get("confidence") or 0),
        "evidence": _json_list(row.get("evidence_json")),
        "diagnosed_at": row.get("diagnosed_at"),
    }


def _recommendation_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "assessment_id": row["assessment_id"],
        "problem_id": row.get("problem_id"),
        "solution_type": row["solution_type"],
        "title": row["title"],
        "rationale": row.get("rationale", ""),
        "template_id": row.get("template_id"),
        "integrations": _json_list(row.get("integrations_json")),
        "effort": row.get("effort", "medium"),
        "impact": row.get("impact", "medium"),
        "requires_approval": bool(row.get("requires_approval", 1)),
        "status": row.get("status", "proposed"),
        "created_at": row.get("created_at"),
    }


def _severity_for(text: str, matches: int) -> str:
    lowered = text.lower()
    if any(word in lowered for word in ("critical", "urgent", "legal", "security", "breach")):
        return "critical"
    if any(word in lowered for word in ("major", "serious", "revenue", "lost")):
        return "high"
    return "high" if matches >= 3 else "medium"


def diagnose(db, workspace_id: str, assessment_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM business_assessments WHERE id = ? AND workspace_id = ?",
            (assessment_id, workspace_id),
        )
        if not row:
            raise AssessmentNotFound("Assessment not found.")
        conn.execute(
            "DELETE FROM business_problems WHERE workspace_id = ? AND assessment_id = ?",
            (workspace_id, assessment_id),
        )
        texts: list[str] = []
        for value in (
            _json_list(row.get("goals_json")),
            _json_list(row.get("tools_json")),
            _json_list(row.get("processes_json")),
            _json_list(row.get("pain_points_json")),
            [row.get("notes", "")],
        ):
            texts.extend(item for item in value if item)
        haystack = " \n ".join(texts).lower()
        has_pain = bool(_json_list(row.get("pain_points_json")))
        problems: list[dict[str, Any]] = []
        for category in CATEGORIES:
            matched = [
                keyword for keyword in category["keywords"] if keyword in haystack
            ]
            if not matched:
                continue
            # Require an explicit pain point or at least two keyword hits. This
            # avoids diagnosing from a single incidental word in a tool name.
            if not has_pain and len(matched) < 2:
                continue
            confidence = min(0.9, round(0.45 + 0.1 * len(matched), 2))
            severity = _severity_for(haystack, len(matched))
            problem_id = uuid.uuid4().hex
            title = category["label"]
            description = (
                f"Evidence in the assessment mentions: {', '.join(matched)}. "
                "This diagnosis is derived only from the information supplied by the customer."
            )
            conn.execute(
                """
                INSERT INTO business_problems
                    (id, workspace_id, assessment_id, category, title, description,
                     severity, confidence, evidence_json, diagnosed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    problem_id,
                    workspace_id,
                    assessment_id,
                    category["key"],
                    title,
                    description,
                    severity,
                    confidence,
                    json.dumps(matched),
                    utc_now(),
                ),
            )
            problems.append(
                {
                    "id": problem_id,
                    "category": category["key"],
                    "title": title,
                    "severity": severity,
                    "confidence": confidence,
                    "evidence": matched,
                }
            )
        # Additional deterministic rules based on supplied structure.
        tools = _json_list(row.get("tools_json"))
        processes = _json_list(row.get("processes_json"))
        pain = _json_list(row.get("pain_points_json"))
        extra_rules = [
            (
                "disconnected_software",
                len(tools) >= 5,
                "The assessment lists five or more tools; integration and data hand-off risk is elevated.",
            ),
            (
                "poor_onboarding",
                bool(processes) and not any("onboard" in item.lower() for item in processes),
                "No onboarding process was listed even though operational processes were supplied.",
            ),
            (
                "documentation_knowledge",
                not any("document" in item.lower() or "sop" in item.lower() for item in processes)
                and bool(pain),
                "No documentation or SOP process was identified in the supplied process list.",
            ),
        ]
        for category_key, condition, description in extra_rules:
            if not condition:
                continue
            category = _CATEGORY_BY_KEY[category_key]
            if any(problem["category"] == category_key for problem in problems):
                continue
            problem_id = uuid.uuid4().hex
            conn.execute(
                """
                INSERT INTO business_problems
                    (id, workspace_id, assessment_id, category, title, description,
                     severity, confidence, evidence_json, diagnosed_at)
                VALUES (?, ?, ?, ?, ?, ?, 'medium', 0.35, ?, ?)
                """,
                (
                    problem_id,
                    workspace_id,
                    assessment_id,
                    category_key,
                    category["label"],
                    description,
                    json.dumps(["derived from supplied tools/processes"]),
                    utc_now(),
                ),
            )
            problems.append(
                {
                    "id": problem_id,
                    "category": category_key,
                    "title": category["label"],
                    "severity": "medium",
                    "confidence": 0.35,
                    "evidence": ["derived from supplied tools/processes"],
                }
            )
        conn.execute(
            "UPDATE business_assessments SET status = 'diagnosed', updated_at = ? WHERE id = ? AND workspace_id = ?",
            (utc_now(), assessment_id, workspace_id),
        )
    return {
        "assessment_id": assessment_id,
        "problems": problems,
        "problem_count": len(problems),
        "diagnosed_at": utc_now(),
    }


def architect(db, workspace_id: str, assessment_id: str) -> dict[str, Any]:
    with db.session() as conn:
        problems = fetch_all(
            conn,
            "SELECT * FROM business_problems WHERE workspace_id = ? AND assessment_id = ?",
            (workspace_id, assessment_id),
        )
        if not problems:
            raise AssessmentConflict("Diagnose the assessment before requesting a solution architecture.")
        conn.execute(
            "DELETE FROM solution_recommendations WHERE workspace_id = ? AND assessment_id = ?",
            (workspace_id, assessment_id),
        )
        created: list[dict[str, Any]] = []
        for problem in problems:
            category = _CATEGORY_BY_KEY.get(problem["category"])
            if not category:
                continue
            recommendation_id = uuid.uuid4().hex
            solution_type = "workflow" if category["template_id"] else "managed_service"
            rationale = (
                f"Address {category['label'].lower()} with a scoped "
                f"{'automation workflow' if solution_type == 'workflow' else 'managed service'} "
                f"built from the {len(category['integrations'])} integration(s) named in the recommendation. "
                "This is a proposal and requires human approval before setup."
            )
            conn.execute(
                """
                INSERT INTO solution_recommendations
                    (id, workspace_id, assessment_id, problem_id, solution_type, title,
                     rationale, template_id, integrations_json, effort, impact,
                     requires_approval, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'proposed', ?)
                """,
                (
                    recommendation_id,
                    workspace_id,
                    assessment_id,
                    problem["id"],
                    solution_type,
                    f"{category['label']} solution",
                    rationale,
                    category["template_id"],
                    json.dumps(category["integrations"]),
                    category["effort"],
                    category["impact"],
                    utc_now(),
                ),
            )
            created.append(
                {
                    "id": recommendation_id,
                    "problem_id": problem["id"],
                    "solution_type": solution_type,
                    "title": f"{category['label']} solution",
                    "template_id": category["template_id"],
                }
            )
        conn.execute(
            "UPDATE business_assessments SET status = 'architected', updated_at = ? WHERE id = ? AND workspace_id = ?",
            (utc_now(), assessment_id, workspace_id),
        )
    return {"assessment_id": assessment_id, "recommendations": created, "count": len(created)}


def summary(db, workspace_id: str) -> dict[str, Any]:
    with db.session() as conn:
        assessments = fetch_one(
            conn, "SELECT COUNT(*) AS c FROM business_assessments WHERE workspace_id = ?", (workspace_id,)
        )
        problems = fetch_one(
            conn, "SELECT COUNT(*) AS c FROM business_problems WHERE workspace_id = ?", (workspace_id,)
        )
        recommendations = fetch_one(
            conn, "SELECT COUNT(*) AS c FROM solution_recommendations WHERE workspace_id = ?", (workspace_id,)
        )
        by_severity = fetch_all(
            conn,
            "SELECT severity, COUNT(*) AS c FROM business_problems WHERE workspace_id = ? GROUP BY severity",
            (workspace_id,),
        )
        recent = fetch_all(
            conn,
            "SELECT id, company_name, industry, status, completeness, created_at FROM business_assessments "
            "WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 5",
            (workspace_id,),
        )
    return {
        "assessments": int((assessments or {}).get("c") or 0),
        "problems": int((problems or {}).get("c") or 0),
        "recommendations": int((recommendations or {}).get("c") or 0),
        "problems_by_severity": {row["severity"]: int(row["c"]) for row in by_severity},
        "recent_assessments": recent,
    }
