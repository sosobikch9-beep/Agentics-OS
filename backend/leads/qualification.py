"""Transparent 100-point lead qualification.

Five fixed factors make the score inspectable:

* industry relevance (25)
* potential business need (25)
* business activity (20)
* service compatibility (20)
* information completeness (10)

Every factor exposes its score, maximum, rationale and evidence. The scorer
uses only stored lead fields and explicit criteria. It never infers contact
details, purchase intent, or unstated facts. AI-assisted mode must return the
same factor shape; an unavailable or invalid model response falls back to the
deterministic scorer with an honest note.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..services.llm import LLMError, LLMProvider

FACTORS: tuple[tuple[str, str, int], ...] = (
    ("industry_relevance", "Industry relevance", 25),
    ("potential_business_need", "Potential business need", 25),
    ("business_activity", "Business activity", 20),
    ("service_compatibility", "Service compatibility", 20),
    ("information_completeness", "Information completeness", 10),
)
FACTOR_LABELS = {key: label for key, label, _maximum in FACTORS}
FACTOR_MAX = {key: maximum for key, _label, maximum in FACTORS}
# Backwards-compatible name for callers that imported the old weight map.
WEIGHTS = dict(FACTOR_MAX)

COMPLETENESS_FIELDS = (
    "name",
    "legal_name",
    "domain",
    "website",
    "industry",
    "country",
    "region",
    "city",
    "description",
    "source_url",
)

DATA_QUALITY_FIELDS = COMPLETENESS_FIELDS + (
    "contact_email",
    "contact_phone",
    "contact_name",
    "contact_role",
    "verified_at",
)

DISCLAIMER = (
    "This is a transparent fit score based on stored public fields and supplied "
    "criteria. It is not a claim of purchase intent or a prediction that the "
    "business will buy."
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


def _norm(value: Any) -> str:
    return str(value or "").strip().casefold()


def _tokens(value: Any) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", str(value or "").lower())
        if len(token) > 2 and token not in STOPWORDS
    }


def _criteria_list(criteria: dict[str, Any], key: str) -> list[str]:
    raw = criteria.get(key) or []
    if isinstance(raw, str):
        raw = [raw]
    result: list[str] = []
    for item in raw:
        text = str(item).strip()
        if text:
            result.append(text)
    return result


def _match(value: Any, candidates: list[str]) -> str | None:
    text = _norm(value)
    if not text:
        return None
    for candidate in candidates:
        wanted = _norm(candidate)
        if wanted and (wanted == text or wanted in text or text in wanted):
            return candidate
    return None


def _clamp(value: Any, maximum: int) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        return 0
    return max(0, min(maximum, number))


def _has_contact_path(lead: dict[str, Any]) -> bool:
    return any(
        _norm(lead.get(field))
        for field in ("contact_email", "contact_phone", "contact_name", "contact_role")
    )


def _evidence(
    factor: str,
    field: str,
    value: Any,
    points: int,
    detail: str,
) -> dict[str, Any]:
    return {
        "criterion": factor,
        "factor": factor,
        "field": field,
        "value": value,
        "points": int(points),
        "detail": detail,
    }


def _factor(
    key: str,
    score: Any,
    rationale: str,
    evidence: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    maximum = FACTOR_MAX[key]
    return {
        "key": key,
        "label": FACTOR_LABELS[key],
        "max": maximum,
        "score": _clamp(score, maximum),
        "rationale": rationale,
        "evidence": [
            item for item in (evidence or []) if isinstance(item, dict)
        ],
    }


def _industry_factor(
    lead: dict[str, Any], criteria: dict[str, Any]
) -> dict[str, Any]:
    targets = _criteria_list(criteria, "industries")
    actual = str(lead.get("industry") or "").strip()
    description = str(lead.get("description") or "")

    if not targets:
        if actual:
            detail = (
                "No target industries were supplied. The lead lists "
                f'"{actual}", so a neutral score is used.'
            )
            return _factor(
                "industry_relevance",
                12,
                detail,
                [_evidence("industry_relevance", "industry", actual, 12, detail)],
            )
        detail = (
            "No target industries and no lead industry were supplied, so this "
            "factor cannot be assessed."
        )
        return _factor("industry_relevance", 0, detail)

    if not actual:
        detail = (
            "Target industries were supplied but the lead has no industry field. "
            "Nothing was inferred."
        )
        return _factor("industry_relevance", 0, detail)

    target_tokens: set[str] = set()
    for target in targets:
        target_tokens.update(_tokens(target))
    actual_tokens = _tokens(actual)

    exact = next(
        (target for target in targets if _norm(target) == _norm(actual)), None
    )
    if exact:
        detail = (
            f'The public industry "{actual}" exactly matched the target '
            f'"{exact}" (+25).'
        )
        return _factor(
            "industry_relevance",
            25,
            detail,
            [_evidence("industry_relevance", "industry", actual, 25, detail)],
        )

    overlap = sorted(target_tokens & actual_tokens)
    if overlap:
        detail = (
            f'The public industry "{actual}" matched the target on: '
            f"{', '.join(overlap)} (+20)."
        )
        return _factor(
            "industry_relevance",
            20,
            detail,
            [_evidence("industry_relevance", "industry", actual, 20, detail)],
        )

    if target_tokens & _tokens(description):
        detail = (
            "The lead's public description mentions a target industry, but its "
            "industry field differs (+14)."
        )
        return _factor(
            "industry_relevance",
            14,
            detail,
            [_evidence("industry_relevance", "description", description[:240], 14, detail)],
        )

    detail = (
        f'The public industry "{actual}" did not match the supplied target '
        "industries (+4 for having a recorded industry, not for fit)."
    )
    return _factor(
        "industry_relevance",
        4,
        detail,
        [_evidence("industry_relevance", "industry", actual, 4, detail)],
    )


def _potential_need_factor(
    lead: dict[str, Any],
    criteria: dict[str, Any],
    industry_score: int,
) -> dict[str, Any]:
    score = 0
    reasons: list[str] = []
    evidence: list[dict[str, Any]] = []
    description = str(lead.get("description") or "")
    need_terms = _criteria_list(criteria, "keywords") + _criteria_list(
        criteria, "needs"
    )

    if description:
        points = 6 if len(description) >= 80 else 3
        score += points
        reasons.append("a public description is present")
        evidence.append(
            _evidence(
                "potential_business_need",
                "description",
                description[:240],
                points,
                f"Public description present (+{points}).",
            )
        )

    if need_terms:
        lead_text = f"{lead.get('industry') or ''} {description}"
        matched = sorted(_tokens(" ".join(need_terms)) & _tokens(lead_text))
        if matched:
            points = min(10, len(matched) * 2)
            score += points
            reasons.append(
                "public text matched need keyword(s): " + ", ".join(matched[:6])
            )
            evidence.append(
                _evidence(
                    "potential_business_need",
                    "description",
                    matched,
                    points,
                    f"Need keywords matched (+{points}).",
                )
            )
    elif description:
        score += 4
        reasons.append(
            "no need keywords were supplied, so only public context is considered"
        )
        evidence.append(
            _evidence(
                "potential_business_need",
                "description",
                None,
                4,
                "No need keywords supplied; public context only (+4).",
            )
        )

    if industry_score >= 20:
        score += 4
        reasons.append("the industry matched the target criteria")
        evidence.append(
            _evidence(
                "potential_business_need",
                "industry",
                lead.get("industry"),
                4,
                "Industry matched the target criteria (+4).",
            )
        )

    if _has_contact_path(lead):
        score += 4
        reasons.append("a public contact path is stored")
        evidence.append(
            _evidence(
                "potential_business_need",
                "contact",
                None,
                4,
                "A public contact path is stored (+4).",
            )
        )

    if _norm(lead.get("website") or lead.get("domain")):
        score += 3
        reasons.append("a public website is present")
        evidence.append(
            _evidence(
                "potential_business_need",
                "website",
                lead.get("website") or lead.get("domain"),
                3,
                "A public website is present (+3).",
            )
        )

    score = min(score, FACTOR_MAX["potential_business_need"])
    if reasons:
        rationale = "Signals observed: " + "; ".join(reasons) + "."
    else:
        rationale = "No public need signals were present. Nothing was inferred."
    rationale += (
        " This factor measures public fit signals only and does not claim "
        "purchase intent."
    )
    return _factor("potential_business_need", score, rationale, evidence)


def _activity_factor(lead: dict[str, Any]) -> dict[str, Any]:
    score = 0
    reasons: list[str] = []
    evidence: list[dict[str, Any]] = []

    def add(field: str, points: int, value: Any, reason: str) -> None:
        nonlocal score
        score += points
        reasons.append(reason)
        evidence.append(
            _evidence(
                "business_activity",
                field,
                value,
                points,
                f"{reason} (+{points}).",
            )
        )

    if _norm(lead.get("website") or lead.get("domain")):
        add(
            "website",
            6,
            lead.get("website") or lead.get("domain"),
            "public website",
        )
    if _norm(lead.get("description")):
        add("description", 4, lead.get("description"), "public description")
    if _norm(lead.get("city")) or _norm(lead.get("region")):
        add(
            "location",
            2,
            ", ".join(
                part
                for part in (lead.get("city"), lead.get("region"))
                if _norm(part)
            ),
            "public location detail",
        )
    if _norm(lead.get("country")):
        add("country", 2, lead.get("country"), "public country")
    if _has_contact_path(lead):
        add("contact", 3, None, "public contact path")

    verification = _norm(lead.get("verification_status"))
    if verification == "verified_public_source":
        add(
            "verification_status",
            3,
            lead.get("verification_status"),
            "source marked verified_public_source",
        )
    elif verification == "partially_verified":
        add(
            "verification_status",
            1,
            lead.get("verification_status"),
            "source marked partially_verified",
        )

    score = min(score, FACTOR_MAX["business_activity"])
    if reasons:
        rationale = (
            "Observable public activity indicators: " + ", ".join(reasons) + "."
        )
    else:
        rationale = "No public activity indicators were available."
    return _factor("business_activity", score, rationale, evidence)


def _compatibility_factor(
    lead: dict[str, Any], criteria: dict[str, Any]
) -> dict[str, Any]:
    services = _criteria_list(criteria, "services")
    if not services:
        return _factor(
            "service_compatibility",
            8,
            "No services offered were supplied to the criteria, so a neutral "
            "score is used. This is a limitation, not evidence of fit.",
        )

    service_tokens: set[str] = set()
    for service in services:
        service_tokens.update(_tokens(service))
    lead_tokens = _tokens(
        " ".join(
            str(lead.get(field) or "")
            for field in ("name", "industry", "description")
        )
    )
    matched = sorted(service_tokens & lead_tokens)
    denominator = max(1, min(len(service_tokens), 8))
    score = 2 + round((len(matched) / denominator) * 18) if matched else 2
    if matched:
        rationale = (
            "The offered services share public vocabulary with this lead on: "
            + ", ".join(matched[:6])
            + f" (+{score})."
        )
        evidence = [
            _evidence(
                "service_compatibility",
                "description",
                matched,
                score,
                "Service vocabulary matched public lead text.",
            )
        ]
    else:
        rationale = (
            "No public overlap was found between the offered services and this "
            "lead's public text (+2 for having a recorded lead, not for fit)."
        )
        evidence = [
            _evidence(
                "service_compatibility",
                "description",
                None,
                2,
                "No service overlap found (+2 baseline).",
            )
        ]
    return _factor("service_compatibility", score, rationale, evidence)


def _completeness_factor(lead: dict[str, Any]) -> dict[str, Any]:
    present = [field for field in COMPLETENESS_FIELDS if _norm(lead.get(field))]
    missing = [field for field in COMPLETENESS_FIELDS if field not in present]
    score = round(len(present) / len(COMPLETENESS_FIELDS) * 10)
    rationale = (
        f"{len(present)} of {len(COMPLETENESS_FIELDS)} tracked business fields "
        "are present."
    )
    if missing:
        rationale += f" Missing: {', '.join(missing)}."
    evidence = [
        _evidence(
            "information_completeness",
            "fields",
            present,
            score,
            f"{len(present)} tracked fields present.",
        )
    ]
    return _factor("information_completeness", score, rationale, evidence)


def _limitations(
    lead: dict[str, Any],
    criteria: dict[str, Any],
    factors: list[dict[str, Any]],
) -> list[str]:
    limitations: list[str] = []

    def add(text: str) -> None:
        if text and text not in limitations:
            limitations.append(text)

    if not _criteria_list(criteria, "industries"):
        add(
            "No target industries were supplied; industry relevance uses a "
            "neutral score when an industry is present."
        )
    if not _criteria_list(criteria, "services"):
        add(
            "No services were supplied; service compatibility uses a neutral "
            "score and cannot confirm fit."
        )
    if not (
        _criteria_list(criteria, "keywords") or _criteria_list(criteria, "needs")
    ):
        add(
            "No need keywords were supplied; potential business need relies on "
            "other public signals."
        )
    if not _norm(lead.get("industry")):
        add("No industry field is stored; industry relevance cannot be fully assessed.")
    if not _norm(lead.get("description")):
        add("No public description is stored; need and compatibility signals are limited.")
    if not _norm(lead.get("website") or lead.get("domain")):
        add("No website or domain is stored; online business activity may be understated.")
    if not _norm(lead.get("source_url")):
        add("No per-lead source URL is stored; provenance is limited to the source record.")
    if not _has_contact_path(lead):
        add("No public contact information is stored; contactability was not scored.")
    verification = _norm(lead.get("verification_status"))
    if verification not in ("verified_public_source", "partially_verified"):
        add(
            f'The lead verification status is "{lead.get("verification_status") or "unverified"}"; '
            "no external verification was performed."
        )

    weak = [
        factor["label"]
        for factor in factors
        if factor["score"] == 0
    ]
    if weak:
        add("Zero-score factors indicate missing evidence, not a negative judgment: " + ", ".join(weak) + ".")
    add(DISCLAIMER)
    return limitations


def _confidence(
    lead: dict[str, Any],
    criteria: dict[str, Any],
    factors: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    present = [field for field in DATA_QUALITY_FIELDS if _norm(lead.get(field))]
    missing = [field for field in DATA_QUALITY_FIELDS if field not in present]
    ratio = len(present) / len(DATA_QUALITY_FIELDS)
    verification = _norm(lead.get("verification_status"))

    if ratio >= 0.75 and verification == "verified_public_source":
        level = "high"
    elif ratio >= 0.4 or verification in ("verified_public_source", "partially_verified"):
        level = "medium"
    else:
        level = "low"

    notes = [
        f"{len(present)} of {len(DATA_QUALITY_FIELDS)} tracked public fields are populated.",
    ]
    if verification not in ("verified_public_source", "partially_verified"):
        notes.append(
            "The lead source is not verified; no external verification was performed."
        )
    if not (
        _criteria_list(criteria, "industries")
        and (
            _criteria_list(criteria, "keywords")
            or _criteria_list(criteria, "needs")
        )
        and _criteria_list(criteria, "services")
    ):
        notes.append(
            "Some qualification criteria were omitted; neutral factor scores are "
            "used where required."
        )
    notes.append("Confidence describes data completeness, not purchase intent or predicted sales.")
    confidence = {
        "level": level,
        "score": round(ratio * 100),
        "notes": notes,
    }
    data_quality = {
        "fields_present": present,
        "fields_missing": missing,
        "completeness": round(ratio, 2),
    }
    return confidence, data_quality


def heuristic_qualification(
    lead: dict[str, Any], criteria: dict[str, Any]
) -> dict[str, Any]:
    """Score a lead from explicit stored fields and supplied criteria only."""

    criteria = dict(criteria or {})
    factors = [
        _industry_factor(lead, criteria),
        _potential_need_factor(lead, criteria, 0),
        _activity_factor(lead),
        _compatibility_factor(lead, criteria),
        _completeness_factor(lead),
    ]
    # Recompute potential need now that the industry factor is known.
    factors[1] = _potential_need_factor(lead, criteria, factors[0]["score"])

    total = max(0, min(100, sum(factor["score"] for factor in factors)))
    evidence = [
        item
        for factor in factors
        for item in factor.get("evidence", [])
        if isinstance(item, dict)
    ]
    summary = (
        f"Transparent qualification score {total}/100. "
        + " ".join(
            f'{factor["label"]}: {factor["score"]}/{factor["max"]} - '
            f'{factor["rationale"]}'
            for factor in factors
        )
        + " "
        + DISCLAIMER
    )
    limitations = _limitations(lead, criteria, factors)
    confidence, data_quality = _confidence(lead, criteria, factors)
    return {
        "score": total,
        "rationale": summary,
        "evidence": evidence,
        "mode": "heuristic",
        "factors": factors,
        "breakdown": {factor["key"]: factor["score"] for factor in factors},
        "limitations": limitations,
        "confidence": confidence,
        "data_quality": data_quality,
        "disclaimer": DISCLAIMER,
    }


def _extract_json(raw: str) -> dict[str, Any]:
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
    if not isinstance(data, dict):
        raise ValueError("The model's JSON root must be an object.")
    return data


def _ai_prompt(
    lead: dict[str, Any], criteria: dict[str, Any]
) -> list[dict[str, str]]:
    facts = {
        key: lead.get(key)
        for key in (
            "name",
            "legal_name",
            "domain",
            "website",
            "industry",
            "country",
            "region",
            "city",
            "description",
            "source_url",
            "verification_status",
            "contact_role",
        )
        if lead.get(key) not in (None, "")
    }
    factor_lines = "\n".join(
        f"- {key} ({label}): maximum {maximum}"
        for key, label, maximum in FACTORS
    )
    system = (
        "You qualify business leads for a sales team. Use ONLY the facts in the "
        "supplied JSON. Never invent or infer facts, contact details, prices, "
        "policies, or purchase intent. If evidence is missing, say so and score "
        "conservatively. Return JSON only."
    )
    user = (
        "LEAD FACTS:\n"
        f"{json.dumps(facts, ensure_ascii=False, default=str)}\n\n"
        "IDEAL CUSTOMER CRITERIA:\n"
        f"{json.dumps(criteria or {}, ensure_ascii=False, default=str)}\n\n"
        "FACTORS AND MAXIMUMS:\n"
        f"{factor_lines}\n\n"
        "RULES:\n"
        "- Score every factor from the supplied facts only.\n"
        "- A missing field must lower information completeness, not be invented.\n"
        "- Explain each factor in one or two honest sentences.\n"
        "- Never claim the business intends to buy or has an unobserved need.\n"
        "- Return exactly this shape:\n"
        '{"summary": "short overall rationale", "factors": ['
        '{"key": "industry_relevance", "score": 0, "rationale": "...", '
        '"evidence": [{"field": "...", "value": "...", "points": 0}]}'
        '], "limitations": ["..."], "confidence": {"level": "low|medium|high", '
        '"notes": ["..."]}}'
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def _parse_ai_result(
    data: dict[str, Any], lead: dict[str, Any], criteria: dict[str, Any]
) -> dict[str, Any]:
    raw_factors = data.get("factors")
    if not isinstance(raw_factors, list):
        raise ValueError("The model's factors must be a list.")
    by_key: dict[str, dict[str, Any]] = {}
    for item in raw_factors:
        if isinstance(item, dict) and item.get("key") in FACTOR_MAX:
            by_key[str(item["key"])] = item
    if set(by_key) != set(FACTOR_MAX):
        raise ValueError("The model did not return every required factor.")

    factors: list[dict[str, Any]] = []
    for key, _label, maximum in FACTORS:
        item = by_key[key]
        score = item.get("score")
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            raise ValueError(f"The model's {key} score must be a number.")
        rationale = str(item.get("rationale") or "").strip()
        if not rationale:
            raise ValueError(f"The model's {key} rationale must not be empty.")
        raw_evidence = item.get("evidence", [])
        evidence: list[dict[str, Any]] = []
        if isinstance(raw_evidence, list):
            for evidence_item in raw_evidence:
                if isinstance(evidence_item, dict):
                    evidence.append(
                        _evidence(
                            key,
                            str(evidence_item.get("field") or ""),
                            evidence_item.get("value"),
                            _clamp(evidence_item.get("points"), maximum),
                            str(evidence_item.get("detail") or rationale),
                        )
                    )
        factors.append(_factor(key, score, rationale, evidence))

    total = max(0, min(100, sum(factor["score"] for factor in factors)))
    deterministic_limitations = _limitations(lead, criteria, factors)
    raw_limitations = data.get("limitations")
    limitations: list[str] = []
    if isinstance(raw_limitations, list):
        for item in raw_limitations:
            text = str(item).strip()
            if text and text not in limitations:
                limitations.append(text)
    for text in deterministic_limitations:
        if text not in limitations:
            limitations.append(text)

    deterministic_confidence, data_quality = _confidence(lead, criteria, factors)
    raw_confidence = data.get("confidence")
    if (
        isinstance(raw_confidence, dict)
        and raw_confidence.get("level") in ("low", "medium", "high")
    ):
        confidence = {
            "level": raw_confidence["level"],
            "score": deterministic_confidence["score"],
            "notes": list(deterministic_confidence["notes"]),
        }
        raw_notes = raw_confidence.get("notes")
        if isinstance(raw_notes, list):
            for item in raw_notes:
                text = str(item).strip()
                if text and text not in confidence["notes"]:
                    confidence["notes"].append(text)
    else:
        confidence = deterministic_confidence

    summary = str(data.get("summary") or "").strip()
    if not summary:
        summary = " ".join(f'{factor["label"]}: {factor["rationale"]}' for factor in factors)
    summary = f"{summary} {DISCLAIMER}"

    evidence = [
        item
        for factor in factors
        for item in factor.get("evidence", [])
        if isinstance(item, dict)
    ]
    return {
        "score": total,
        "rationale": summary,
        "evidence": evidence,
        "mode": "ai",
        "factors": factors,
        "breakdown": {factor["key"]: factor["score"] for factor in factors},
        "limitations": limitations,
        "confidence": confidence,
        "data_quality": data_quality,
        "disclaimer": DISCLAIMER,
    }


async def ai_qualification(
    provider: LLMProvider | None,
    lead: dict[str, Any],
    criteria: dict[str, Any],
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ask the model for validated factor scores, falling back on any error."""

    settings = settings or {}
    if provider is None:
        result = heuristic_qualification(lead, criteria)
        result["note"] = (
            "AI was unavailable (no model provider configured); heuristic score used."
        )
        return result

    max_tokens = 900
    try:
        configured = int(settings.get("max_tokens", max_tokens))
        max_tokens = max(256, min(configured, 1200))
    except (TypeError, ValueError):
        pass

    try:
        raw = await provider.chat(
            _ai_prompt(lead, criteria),
            json_mode=True,
            max_tokens=max_tokens,
        )
        data = _extract_json(raw)
        result = _parse_ai_result(data, lead, criteria)
        result["note"] = (
            "AI-generated factor rationales were validated against fixed maximums; "
            "the system recomputed the total from the factors."
        )
        return result
    except LLMError as exc:
        result = heuristic_qualification(lead, criteria)
        result["note"] = f"AI was unavailable ({exc}); heuristic score used."
        return result
    except ValueError as exc:
        result = heuristic_qualification(lead, criteria)
        result["note"] = (
            f"AI returned an invalid qualification ({exc}); heuristic score used."
        )
        return result
    except Exception as exc:  # defensive: a provider bug must never fabricate a score
        result = heuristic_qualification(lead, criteria)
        result["note"] = (
            f"AI qualification failed ({type(exc).__name__}); heuristic score used."
        )
        return result
