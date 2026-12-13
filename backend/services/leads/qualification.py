"""Transparent 100-point lead qualification.

Weights: industry relevance 25, potential need 25, business activity 20,
service compatibility 20, information completeness 10. Every category stores a
short rationale derived from public fields. A score is never presented as
purchase intent or a prediction that a business will buy.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ...database import Database, fetch_one, utc_now
from ...tenancy import DEFAULT_WORKSPACE_ID
from ..activity import log_activity
from ..llm import LLMError, LLMProvider

CRITERIA: tuple[tuple[str, int, str], ...] = (
    ("industry_relevance", 25, "Industry relevance"),
    ("potential_need", 25, "Potential need (public signals only)"),
    ("business_activity", 20, "Business activity"),
    ("service_compatibility", 20, "Service compatibility"),
    ("information_completeness", 10, "Information completeness"),
)
MAX_SCORES = {key: maximum for key, maximum, _ in CRITERIA}
DISCLAIMER = (
    "This is a transparent fit score based on public fields and campaign criteria. "
    "It is not a claim of purchase intent or a prediction that the business will buy."
)
STOPWORDS = {
    "and",
    "the",
    "for",
    "with",
    "from",
    "that",
    "this",
    "your",
    "our",
    "you",
    "are",
    "can",
    "will",
    "services",
    "service",
    "solutions",
    "company",
}


def _tokens(value: str | None) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", str(value or "").lower())
        if len(token) > 2 and token not in STOPWORDS
    }


def _clamp(value: Any, maximum: int) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        return 0
    return max(0, min(maximum, number))


def _category(key: str, score: int, rationale: str, evidence: list[Any] | None = None) -> dict[str, Any]:
    maximum = MAX_SCORES[key]
    return {
        "key": key,
        "max": maximum,
        "score": _clamp(score, maximum),
        "rationale": rationale,
        "evidence": [item for item in (evidence or []) if item not in (None, "")],
    }


def _industry_category(lead: dict[str, Any], campaign: dict[str, Any]) -> dict[str, Any]:
    target = str(campaign.get("target_industry") or "").strip()
    actual = str(lead.get("industry") or "").strip()
    if not target:
        if actual:
            return _category(
                "industry_relevance",
                12,
                f"No target industry was configured. The lead lists “{actual}”, so a neutral score is used.",
                [f"lead industry: {actual}"],
            )
        return _category(
            "industry_relevance",
            4,
            "No target industry and no lead industry were supplied, so this category cannot be assessed.",
        )
    if not actual:
        return _category(
            "industry_relevance",
            0,
            f"The campaign targets “{target}” but the lead has no public industry field. Nothing was inferred.",
            [f"campaign target: {target}"],
        )
    target_tokens, actual_tokens = _tokens(target), _tokens(actual)
    overlap = sorted(target_tokens & actual_tokens)
    if target.strip().lower() == actual.strip().lower():
        return _category(
            "industry_relevance",
            25,
            f"The public industry “{actual}” exactly matches the campaign target “{target}”.",
            [f"campaign target: {target}", f"lead industry: {actual}"],
        )
    if overlap:
        return _category(
            "industry_relevance",
            20,
            f"The public industry “{actual}” overlaps the target “{target}” on: {', '.join(overlap)}.",
            [f"campaign target: {target}", f"lead industry: {actual}"],
        )
    if target_tokens & _tokens(lead.get("description")):
        return _category(
            "industry_relevance",
            14,
            f"The lead's public description mentions the target industry “{target}”, but its industry field differs.",
            [f"campaign target: {target}", f"lead industry: {actual}"],
        )
    return _category(
        "industry_relevance",
        4,
        f"The public industry “{actual}” does not match the campaign target “{target}”.",
        [f"campaign target: {target}", f"lead industry: {actual}"],
    )


def _potential_need_category(
    lead: dict[str, Any], campaign: dict[str, Any], services: str
) -> dict[str, Any]:
    score = 0
    reasons: list[str] = []
    description = str(lead.get("description") or "")
    if description:
        score += 6 if len(description) >= 80 else 3
        reasons.append("a public description is present")
    service_tokens = _tokens(services)
    lead_text = f"{lead.get('industry') or ''} {description}"
    if service_tokens:
        matched = sorted(service_tokens & _tokens(lead_text))
        if matched:
            score += min(8, len(matched) * 2)
            reasons.append(f"public text overlaps the offered services on {', '.join(matched[:4])}")
    elif description:
        score += 4
        reasons.append("no services were supplied, so only public context is considered")
    industry = _industry_category(lead, campaign)
    if industry["score"] >= 20:
        score += 4
        reasons.append("the industry matches the campaign target")
    if any(lead.get(field) for field in ("email", "phone", "contact_page")):
        score += 4
        reasons.append("a public contact path is available")
    if lead.get("website"):
        score += 3
        reasons.append("a public website is available")
    rationale = (
        "Signals observed: " + "; ".join(reasons) + "."
        if reasons
        else "No public need signals were present. Nothing was inferred."
    )
    rationale += " This category measures public fit signals only and does not claim purchase intent."
    return _category("potential_need", score, rationale)


def _activity_category(lead: dict[str, Any]) -> dict[str, Any]:
    score = 0
    reasons: list[str] = []
    if lead.get("website"):
        score += 6
        reasons.append("public website")
    if lead.get("contact_page"):
        score += 4
        reasons.append("public contact page")
    if lead.get("social_links"):
        score += 3
        reasons.append("public social profiles")
    if lead.get("city") or lead.get("region"):
        score += 2
        reasons.append("public location detail")
    if lead.get("country"):
        score += 2
        reasons.append("public country")
    if lead.get("description"):
        score += 3
        reasons.append("public description")
    rationale = (
        "Observable public activity indicators: " + ", ".join(reasons) + "."
        if reasons
        else "No public activity indicators were available."
    )
    return _category("business_activity", score, rationale)


def _compatibility_category(lead: dict[str, Any], services: str) -> dict[str, Any]:
    service_tokens = _tokens(services)
    if not service_tokens:
        return _category(
            "service_compatibility",
            8,
            "No services offered were supplied to the campaign, so a neutral score is used.",
        )
    lead_tokens = _tokens(
        f"{lead.get('industry') or ''} {lead.get('description') or ''} {lead.get('company_name') or ''}"
    )
    matched = sorted(service_tokens & lead_tokens)
    denominator = max(1, min(len(service_tokens), 8))
    score = 2 + round((len(matched) / denominator) * 18) if matched else 2
    rationale = (
        f"The offered services share public vocabulary with this lead on: {', '.join(matched[:6])}."
        if matched
        else "No public overlap was found between the offered services and this lead's public text."
    )
    return _category("service_compatibility", score, rationale)


def _completeness_category(lead: dict[str, Any]) -> dict[str, Any]:
    fields = ["website", "country", "city", "industry", "description", "email", "phone", "contact_page"]
    present = [field for field in fields if lead.get(field)]
    score = round(len(present) / len(fields) * 10)
    missing = [field for field in fields if field not in present]
    rationale = f"{len(present)} of {len(fields)} core public fields are present."
    if missing:
        rationale += f" Missing: {', '.join(missing)}."
    return _category("information_completeness", score, rationale, present)


def heuristic_qualification(
    lead: dict[str, Any],
    campaign: dict[str, Any] | None,
    services_offered: str | None = None,
    *,
    threshold: int = 60,
) -> dict[str, Any]:
    campaign = campaign or {}
    services = services_offered or campaign.get("services_offered") or ""
    categories = [
        _industry_category(lead, campaign),
        _potential_need_category(lead, campaign, services),
        _activity_category(lead),
        _compatibility_category(lead, services),
        _completeness_category(lead),
    ]
    total = sum(category["score"] for category in categories)
    return {
        "score": max(0, min(100, total)),
        "threshold": threshold,
        "qualified": total >= threshold,
        "mode": "heuristic",
        "summary": (
            f"Transparent heuristic score: {total}/100 (threshold {threshold}). "
            f"Scored from public fields only. {DISCLAIMER}"
        ),
        "categories": categories,
    }


def _ai_prompt(lead: dict[str, Any], campaign: dict[str, Any], services: str) -> list[dict[str, str]]:
    public = {
        key: lead.get(key)
        for key in (
            "company_name",
            "website",
            "country",
            "region",
            "city",
            "industry",
            "company_size",
            "description",
            "email",
            "phone",
            "contact_page",
        )
        if lead.get(key)
    }
    criteria = "\n".join(f"- {key}: maximum {maximum}" for key, maximum, _ in CRITERIA)
    user = f"""Score this lead for campaign fit. This is lead qualification, not a prediction of purchase intent.

PUBLIC LEAD FIELDS (do not invent anything beyond them):
{json.dumps(public, ensure_ascii=False, indent=2)}

CAMPAIGN TARGET:
{json.dumps({key: campaign.get(key) for key in ('target_country', 'target_region', 'target_industry', 'company_size', 'services_offered')}, ensure_ascii=False)}

SERVICES OFFERED:
{services or '(not supplied)'}

SCORING CATEGORIES AND MAXIMUMS:
{criteria}

RULES:
- Use only the public fields above. Missing data must lower information completeness, not be invented.
- Explain every category in one or two honest sentences.
- Never claim the business intends to buy or has a need that is not evidenced by public fields.
- Return JSON only:
{{"summary": "short overall rationale", "categories": [{{"key": "industry_relevance", "score": 0, "max": 25, "rationale": "..."}}]}}
"""
    return [
        {
            "role": "system",
            "content": (
                "You are a careful B2B lead-qualification analyst. You score only from supplied public "
                "business fields, explain every score, and never claim purchase intent. Return JSON only."
            ),
        },
        {"role": "user", "content": user},
    ]


def _parse_ai(raw: str) -> dict[str, Any] | None:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("categories"), list):
        return None
    by_key = {}
    for item in data["categories"]:
        if isinstance(item, dict) and item.get("key") in MAX_SCORES:
            by_key[item["key"]] = item
    if set(by_key) != set(MAX_SCORES):
        return None
    categories = []
    for key, maximum, label in CRITERIA:
        item = by_key[key]
        rationale = str(item.get("rationale") or "").strip()
        if not rationale:
            return None
        categories.append(
            _category(key, _clamp(item.get("score"), maximum), rationale, item.get("evidence") or [])
        )
    total = sum(category["score"] for category in categories)
    summary = str(data.get("summary") or "").strip() or "AI qualification completed from public fields."
    return {
        "score": max(0, min(100, total)),
        "mode": "ai",
        "summary": f"{summary} {DISCLAIMER}",
        "categories": categories,
    }


async def evaluate_lead(
    lead: dict[str, Any],
    campaign: dict[str, Any] | None,
    *,
    provider: LLMProvider | None,
    settings: dict[str, Any],
    use_ai: bool,
    services_offered: str | None = None,
) -> dict[str, Any]:
    threshold = int(settings.get("lead_score_threshold", 60))
    campaign = campaign or {}
    services = services_offered or campaign.get("services_offered") or ""
    warning: str | None = None
    if use_ai and provider is not None:
        try:
            raw = await provider.chat(_ai_prompt(lead, campaign, services), json_mode=True)
            parsed = _parse_ai(raw)
            if parsed:
                parsed["threshold"] = threshold
                parsed["qualified"] = parsed["score"] >= threshold
                return parsed
            warning = "The model's qualification JSON was invalid, so the transparent heuristic score was used."
        except LLMError as exc:
            warning = f"AI qualification was unavailable ({exc}); the transparent heuristic score was used."
        except Exception as exc:  # defensive: never let a provider bug fabricate a score
            warning = f"AI qualification failed ({type(exc).__name__}); the transparent heuristic score was used."
    elif use_ai and provider is None:
        warning = "The model provider is disabled, so the transparent heuristic score was used."
    else:
        warning = "AI qualification was skipped by request; the transparent heuristic score was used."

    result = heuristic_qualification(lead, campaign, services, threshold=threshold)
    result["warning"] = warning
    return result


async def qualify_lead(
    db: Database,
    lead_id: str,
    provider: LLMProvider | None,
    settings: dict[str, Any],
    *,
    use_ai: bool = True,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> dict[str, Any]:
    with db.session() as conn:
        lead = fetch_one(
            conn,
            "SELECT * FROM leads WHERE id = ? AND workspace_id = ?",
            (lead_id, workspace_id),
        )
        if not lead:
            raise LookupError("Lead not found.")
        campaign = None
        if lead.get("campaign_id"):
            campaign = fetch_one(
                conn,
                "SELECT * FROM campaigns WHERE id = ? AND workspace_id = ?",
                (lead["campaign_id"], workspace_id),
            )

    result = await evaluate_lead(
        lead,
        campaign,
        provider=provider,
        settings=settings,
        use_ai=use_ai,
    )
    now = utc_now()
    new_stage = lead.get("pipeline_stage") or "discovered"
    if new_stage in ("discovered", "researching", "qualified", "unqualified"):
        new_stage = "qualified" if result["qualified"] else "unqualified"
    with db.session() as conn:
        conn.execute(
            """
            UPDATE leads
            SET qualification_score = ?, qualification_breakdown = ?, qualification_mode = ?,
                qualification_at = ?, pipeline_stage = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (
                result["score"],
                json.dumps(result),
                result["mode"],
                now,
                new_stage,
                now,
                lead_id,
                workspace_id,
            ),
        )
        conn.execute(
            """
            INSERT INTO lead_events
                (workspace_id, lead_id, campaign_id, type, message, metadata, created_at)
            VALUES (?, ?, ?, 'lead.qualified', ?, ?, ?)
            """,
            (
                workspace_id,
                lead_id,
                lead.get("campaign_id"),
                f"Qualification score {result['score']}/100 ({result['mode']}); stage set to {new_stage}.",
                json.dumps(
                    {
                        "score": result["score"],
                        "threshold": result["threshold"],
                        "mode": result["mode"],
                        "warning": result.get("warning"),
                    }
                ),
                now,
            ),
        )
        log_activity(
            conn,
            "lead.qualified",
            f"Lead “{lead['company_name']}” scored {result['score']}/100 with the {result['mode']} qualifier.",
            metadata={
                "lead_id": lead_id,
                "score": result["score"],
                "threshold": result["threshold"],
                "mode": result["mode"],
            },
            workspace_id=workspace_id,
        )
        updated = fetch_one(
            conn,
            "SELECT * FROM leads WHERE id = ? AND workspace_id = ?",
            (lead_id, workspace_id),
        )
    result["lead"] = updated
    return result
