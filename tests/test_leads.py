"""Lead generation API tests.

The real network is never used. Discovery calls are monkeypatched, and every
other test exercises the deterministic SQLite paths with the existing
``client`` and ``fake_llm`` fixtures.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from backend.database import fetch_one, utc_now
from backend.leads.providers import (
    DiscoveredBusiness,
    DuckDuckGoHtmlDiscoveryProvider,
    ProviderUnavailable,
)
from backend.leads.qualification import heuristic_qualification
from backend.services.llm import LLMError
from backend.tenancy import new_id


@pytest.fixture(autouse=True)
def _register_leads_router(app):
    """Register the router when the parent application has not done so yet."""

    from backend.api import routes_leads

    paths = {getattr(route, "path", "") for route in app.routes}
    if "/api/leads" not in paths:
        app.include_router(routes_leads.router, prefix="/api")


def _make_lead(client, **overrides):
    payload = {"name": "Acme Robotics"}
    payload.update(overrides)
    response = client.post("/api/leads", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _make_campaign(client, name="Qualified prospects", **overrides):
    payload = {"name": name}
    payload.update(overrides)
    response = client.post("/api/campaigns", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _count(client, table: str) -> int:
    db = client.app.state.db
    with db.session() as conn:
        row = fetch_one(conn, f"SELECT COUNT(*) AS count FROM {table}")
    assert row is not None
    return int(row["count"])


def _insert_other_workspace_lead(client, workspace_id: str, name: str) -> str:
    db = client.app.state.db
    lead_id = new_id()
    now = utc_now()
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO leads (id, workspace_id, name, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (lead_id, workspace_id, name, now, now),
        )
    return lead_id


def test_manual_lead_create_get_and_list(client):
    data = _make_lead(client, name="Solo Consulting", industry="Consulting")

    assert data["name"] == "Solo Consulting"
    assert data["source_type"] == "manual"
    assert data["verification_status"] == "unverified"
    assert data["status"] == "new"
    assert data["stage"] == "discovered"
    assert data["contact_email"] is None
    assert data["contact_phone"] is None
    assert data["contact_name"] is None
    assert data["is_duplicate"] is False

    detail = client.get(f"/api/leads/{data['id']}")
    assert detail.status_code == 200
    assert detail.json()["id"] == data["id"]

    listing = client.get("/api/leads")
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert listing.json()["leads"][0]["name"] == "Solo Consulting"


def test_duplicate_domain_is_flagged(client):
    first = _make_lead(
        client,
        name="Example One",
        website="https://www.Example.com/about",
        country="United States",
    )
    second = _make_lead(
        client,
        name="A Different Name",
        domain="example.com",
        country="United States",
    )

    assert first["domain"] == "example.com"
    assert second["domain"] == "example.com"
    assert second["is_duplicate"] is True
    assert _count(client, "lead_duplicates") == 1

    listing = client.get("/api/leads").json()["leads"]
    assert all(lead["is_duplicate"] is True for lead in listing)


def test_csv_import_skips_blank_rows_and_does_not_invent_contacts(client):
    csv_text = (
        "Name,Website,Industry,Country,Description,Contact Email\n"
        "Acme Robotics,https://www.Acme.example,Software,United States,"
        "Builds warehouse robots,\n"
        ",,,, ,\n"
        ",https://missing.example,Retail,Canada,No name column,\n"
        "Beta Bakery,https://beta.example,Food,Canada,Local bakery,"
        "hello@beta.example\n"
    )
    response = client.post(
        "/api/leads/import",
        json={"csv_text": csv_text, "source_name": "test-import"},
    )
    assert response.status_code == 201, response.text
    result = response.json()

    assert result["created"] == 2
    assert result["duplicates"] == 0
    assert len(result["errors"]) == 1
    assert "name" in result["errors"][0]["error"].lower()
    assert result["source"]["provider"] == "csv"

    by_name = {lead["name"]: lead for lead in result["leads"]}
    acme = by_name["Acme Robotics"]
    assert acme["contact_email"] is None
    assert acme["contact_phone"] is None
    assert acme["contact_name"] is None
    assert acme["domain"] == "acme.example"
    assert acme["source_type"] == "csv"

    beta = by_name["Beta Bakery"]
    assert beta["contact_email"] == "hello@beta.example"
    assert beta["contact_name"] is None
    assert beta["contact_phone"] is None
    assert _count(client, "leads") == 2


def test_heuristic_qualification_is_deterministic_with_rationale(client):
    lead = _make_lead(
        client,
        name="Cloud CRM Labs",
        domain="cloudcrm.example",
        website="https://cloudcrm.example",
        industry="Software",
        country="United States",
        region="California",
        city="San Francisco",
        description="We build SaaS CRM tools for growing teams.",
        verification_status="verified_public_source",
    )
    criteria = {
        "industries": ["software"],
        "countries": ["united states"],
        "regions": ["california"],
        "keywords": ["saas", "crm", "robotics"],
    }
    expected = heuristic_qualification(lead, criteria)

    first = client.post(
        f"/api/leads/{lead['id']}/qualify",
        json={"criteria": criteria, "use_ai": False},
    )
    assert first.status_code == 200, first.text
    qualification = first.json()["qualification"]
    assert qualification["mode"] == "heuristic"
    assert qualification["score"] == expected["score"]
    assert qualification["rationale"] == expected["rationale"]
    assert "matched" in qualification["rationale"].lower() or "present" in qualification["rationale"].lower()
    assert qualification["evidence"]
    assert all(isinstance(item["points"], int) for item in qualification["evidence"])

    second = client.post(
        f"/api/leads/{lead['id']}/qualify",
        json={"criteria": criteria, "use_ai": False},
    )
    assert second.status_code == 200
    assert second.json()["qualification"]["score"] == qualification["score"]
    assert second.json()["lead"]["score"] == qualification["score"]
    assert second.json()["lead"]["score_mode"] == "heuristic"


def test_heuristic_qualification_exposes_factors_limitations_and_confidence(client):
    lead = _make_lead(
        client,
        name="Cloud CRM Labs",
        domain="cloudcrm.example",
        website="https://cloudcrm.example",
        industry="Software",
        country="United States",
        region="California",
        city="San Francisco",
        description="We build SaaS CRM tools for growing teams.",
        verification_status="verified_public_source",
    )
    criteria = {
        "industries": ["software"],
        "keywords": ["saas", "crm"],
        "services": ["automation", "crm integration"],
        "needs": ["lead follow-up"],
    }

    response = client.post(
        f"/api/leads/{lead['id']}/qualify",
        json={"criteria": criteria, "use_ai": False},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    qualification = data["qualification"]

    assert qualification["mode"] == "heuristic"
    assert isinstance(qualification["score"], int)
    assert 0 <= qualification["score"] <= 100

    factors = qualification["factors"]
    expected = {
        "industry_relevance": 25,
        "potential_business_need": 25,
        "business_activity": 20,
        "service_compatibility": 20,
        "information_completeness": 10,
    }
    assert [factor["key"] for factor in factors] == list(expected.keys())
    total = 0
    for factor in factors:
        key = factor["key"]
        assert factor["label"]
        assert factor["max"] == expected[key]
        assert isinstance(factor["score"], int)
        assert 0 <= factor["score"] <= factor["max"]
        assert factor["rationale"]
        assert isinstance(factor["evidence"], list)
        total += factor["score"]
    assert qualification["score"] == total
    assert qualification["breakdown"] == {key: factor["score"] for key, factor in zip(expected, factors)}

    assert isinstance(qualification["limitations"], list)
    assert qualification["limitations"]
    assert any("not a claim of purchase intent" in item.lower() or "not" in item.lower() for item in qualification["limitations"])
    assert qualification["confidence"]["level"] in {"low", "medium", "high"}
    assert isinstance(qualification["confidence"]["notes"], list)
    assert qualification["data_quality"]["completeness"] >= 0
    assert isinstance(qualification["data_quality"]["fields_present"], list)
    assert isinstance(qualification["data_quality"]["fields_missing"], list)

    # Top-level convenience fields.
    assert data["factors"] == factors
    assert data["limitations"] == qualification["limitations"]
    assert data["confidence"] == qualification["confidence"]
    assert data["data_quality"] == qualification["data_quality"]
    assert data["breakdown"] == qualification["breakdown"]

    # Persistence: the stored qualification row contains structured fields.
    db = client.app.state.db
    with db.session() as conn:
        row = fetch_one(
            conn,
            """
            SELECT score, mode, breakdown_json, limitations_json, confidence_json
            FROM qualifications WHERE lead_id = ? ORDER BY created_at DESC LIMIT 1
            """,
            (lead["id"],),
        )
    assert row is not None
    assert int(row["score"]) == qualification["score"]
    assert row["mode"] == "heuristic"
    stored_breakdown = json.loads(row["breakdown_json"])
    stored_limitations = json.loads(row["limitations_json"])
    stored_confidence = json.loads(row["confidence_json"])
    assert stored_breakdown == qualification["breakdown"]
    assert stored_limitations == qualification["limitations"]
    assert stored_confidence["factors"] == factors
    assert stored_confidence["confidence"] == qualification["confidence"]
    assert stored_confidence["data_quality"] == qualification["data_quality"]


def test_ai_qualification_falls_back_when_model_errors(client, fake_llm):
    lead = _make_lead(client, name="Fallback Industries", industry="Software")
    fake_llm.plan_error = LLMError("model is offline")

    response = client.post(
        f"/api/leads/{lead['id']}/qualify",
        json={"criteria": {"industries": ["software"]}, "use_ai": True},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["qualification"]["mode"] == "heuristic"
    assert "AI was unavailable" in data["note"]
    assert isinstance(data["qualification"]["score"], int)
    assert data["qualification"]["factors"]
    assert data["qualification"]["limitations"]
    assert data["qualification"]["confidence"]["level"] in {"low", "medium", "high"}


def test_ai_qualification_uses_valid_factor_response(client, fake_llm):
    lead = _make_lead(
        client,
        name="Northside Dental",
        industry="Dental",
        description="Family dental clinic with appointment booking.",
        website="https://northside.example",
        source_url="https://directory.example/northside",
    )
    fake_llm.plan_raw = json.dumps(
        {
            "summary": "Public profile matches the requested dental clinic criteria.",
            "factors": [
                {
                    "key": "industry_relevance",
                    "score": 25,
                    "rationale": "The lead is in the dental industry.",
                    "evidence": [{"field": "industry", "value": "Dental", "points": 25}],
                },
                {
                    "key": "potential_business_need",
                    "score": 18,
                    "rationale": "Public description shows appointment booking context.",
                    "evidence": [{"field": "description", "value": "appointment booking", "points": 18}],
                },
                {
                    "key": "business_activity",
                    "score": 14,
                    "rationale": "Website and description indicate an active public presence.",
                    "evidence": [{"field": "website", "value": "https://northside.example", "points": 14}],
                },
                {
                    "key": "service_compatibility",
                    "score": 16,
                    "rationale": "Dental clinics are compatible with the offered services.",
                    "evidence": [{"field": "industry", "value": "Dental", "points": 16}],
                },
                {
                    "key": "information_completeness",
                    "score": 7,
                    "rationale": "Core fields are present but contact details are missing.",
                    "evidence": [{"field": "fields", "value": ["name", "industry"], "points": 7}],
                },
            ],
            "limitations": ["No verified phone or email is stored."],
            "confidence": {"level": "medium", "notes": ["Key public fields are present."]},
        }
    )

    response = client.post(
        f"/api/leads/{lead['id']}/qualify",
        json={
            "criteria": {
                "industries": ["dental"],
                "services": ["website redesign"],
                "keywords": ["appointments"],
            },
            "use_ai": True,
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    qualification = data["qualification"]

    assert qualification["mode"] == "ai"
    assert qualification["score"] == 80
    assert qualification["breakdown"]["industry_relevance"] == 25
    assert qualification["breakdown"]["information_completeness"] == 7
    assert len(qualification["factors"]) == 5
    assert "No verified phone or email is stored." in qualification["limitations"]
    assert qualification["confidence"]["level"] == "medium"
    assert "not a claim of purchase intent" in " ".join(qualification["limitations"]).lower() or qualification["disclaimer"]
    assert "validated against fixed maximums" in data["note"]


def test_ai_qualification_invalid_json_falls_back_honestly(client, fake_llm):
    lead = _make_lead(client, name="Broken AI Co", industry="Software")
    fake_llm.plan_raw = "not json at all"

    response = client.post(
        f"/api/leads/{lead['id']}/qualify",
        json={"criteria": {"industries": ["software"]}, "use_ai": True},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["qualification"]["mode"] == "heuristic"
    assert "invalid qualification" in data["note"].lower()
    assert data["qualification"]["factors"]
    assert data["qualification"]["limitations"]


def test_discovery_provider_failure_returns_honest_error(
    client, monkeypatch
):
    monkeypatch.setenv("AGENTICS_ENABLE_PUBLIC_WEB_DISCOVERY", "true")

    async def failing_search(self, query, *, limit, settings=None):
        raise ProviderUnavailable("simulated provider outage")

    monkeypatch.setattr(DuckDuckGoHtmlDiscoveryProvider, "search", failing_search)

    response = client.post(
        "/api/leads/discover",
        json={
            "provider": "duckduckgo_html",
            "query": "dentists in austin",
            "limit": 5,
        },
    )
    assert response.status_code == 409, response.text
    assert "simulated provider outage" in response.json()["detail"]
    assert _count(client, "leads") == 0
    assert client.get("/api/leads").json()["total"] == 0


def test_discovery_stores_only_provider_fields(client, monkeypatch):
    monkeypatch.setenv("AGENTICS_ENABLE_PUBLIC_WEB_DISCOVERY", "true")

    async def fake_search(self, query, *, limit, settings=None):
        return [
            DiscoveredBusiness(
                name="Bright Smile Dental",
                domain="brightsmile.example",
                country="United States",
                city="Austin",
                description="General dentistry.",
                source_url="https://brightsmile.example/about",
            )
        ]

    monkeypatch.setattr(DuckDuckGoHtmlDiscoveryProvider, "search", fake_search)

    response = client.post(
        "/api/leads/discover",
        json={
            "provider": "duckduckgo_html",
            "query": "dentists in austin",
            "limit": 5,
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["created"] == 1
    assert data["sources"][0]["provider"] == "duckduckgo_html"
    assert data["sources"][0]["urls"] == ["https://brightsmile.example/about"]

    lead = data["leads"][0]
    assert lead["name"] == "Bright Smile Dental"
    assert lead["source_type"] == "discovery"
    assert lead["verification_status"] == "unverified"
    assert lead["source_url"] == "https://brightsmile.example/about"
    assert lead["contact_email"] is None
    assert lead["contact_phone"] is None
    assert lead["contact_name"] is None


def test_enrichment_noop_does_not_invent_fields(client):
    lead = _make_lead(client, name="No Contact Co")

    response = client.post(
        f"/api/leads/{lead['id']}/enrich", json={"provider": "none"}
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["enrichment"]["status"] == "not_configured"
    assert data["enrichment"]["fields"] == {}
    assert data["enrichment"]["evidence"] == []
    assert data["updated_fields"] == []
    assert data["lead"]["contact_email"] is None
    assert data["lead"]["contact_phone"] is None
    assert data["lead"]["description"] == ""
    assert _count(client, "enrichment_records") == 1


def test_campaign_add_lead_and_list(client):
    lead = _make_lead(client, name="Campaign Target")
    campaign = _make_campaign(client, name="Q1 Outreach")

    added = client.post(
        f"/api/campaigns/{campaign['id']}/leads",
        json={"lead_id": lead["id"], "stage": "targeted"},
    )
    assert added.status_code == 201, added.text
    assert added.json()["lead"]["id"] == lead["id"]

    linked = client.get(f"/api/campaigns/{campaign['id']}/leads")
    assert linked.status_code == 200
    assert linked.json()["total"] == 1
    assert linked.json()["leads"][0]["lead"]["name"] == "Campaign Target"

    detail = client.get(f"/api/campaigns/{campaign['id']}")
    assert detail.status_code == 200
    assert detail.json()["lead_count"] == 1

    duplicate = client.post(
        f"/api/campaigns/{campaign['id']}/leads",
        json={"lead_id": lead["id"]},
    )
    assert duplicate.status_code == 409


def test_outreach_draft_never_sends_and_decision_approves(client, fake_llm):
    lead = _make_lead(
        client,
        name="Harbor Logistics",
        industry="Logistics",
        country="United States",
    )
    campaign = _make_campaign(client, name="Logistics outreach")

    response = client.post(
        "/api/outreach",
        json={
            "lead_id": lead["id"],
            "campaign_id": campaign["id"],
            "tone": "professional",
            "use_ai": False,
        },
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["sent"] is False
    assert data["mode"] == "local"
    assert data["draft"]["status"] == "draft"
    assert data["draft"]["sent"] is False
    assert data["draft"]["body"].strip()
    assert "No message was sent" in data["message"]
    assert fake_llm.calls == []

    draft_id = data["draft"]["id"]
    decision = client.post(
        f"/api/outreach/{draft_id}/decision",
        json={"decision": "approved", "note": "Looks good.", "decided_by": "human"},
    )
    assert decision.status_code == 200, decision.text
    decided = decision.json()
    assert decided["sent"] is False
    assert decided["draft"]["status"] == "approved"
    assert decided["draft"]["approved_by"] == "human"
    assert decided["draft"]["approved_at"]
    assert "No message was sent" in decided["message"]

    db = client.app.state.db
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT status, approved_by FROM outreach_drafts WHERE id = ?",
            (draft_id,),
        )
    assert row == {"status": "approved", "approved_by": "human"}

    again = client.post(
        f"/api/outreach/{draft_id}/decision",
        json={"decision": "rejected"},
    )
    assert again.status_code == 409


def test_workspace_filtering_isolates_leads(client):
    visible = _make_lead(client, name="Default Workspace Lead")
    hidden_id = _insert_other_workspace_lead(client, "other-workspace", "Hidden Lead")

    listing = client.get("/api/leads")
    assert listing.status_code == 200
    names = [lead["name"] for lead in listing.json()["leads"]]
    assert names == ["Default Workspace Lead"]

    assert client.get(f"/api/leads/{hidden_id}").status_code == 404
    assert (
        client.patch(f"/api/leads/{hidden_id}", json={"notes": "nope"}).status_code
        == 404
    )
    assert client.delete(f"/api/leads/{hidden_id}").status_code == 404
    assert client.get(f"/api/leads/{visible['id']}").status_code == 200

    db = client.app.state.db
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT workspace_id FROM leads WHERE id = ?",
            (hidden_id,),
        )
    assert row == {"workspace_id": "other-workspace"}


def test_analytics_are_derived_from_stored_rows(client):
    software = _make_lead(
        client,
        name="Software Co",
        industry="Software",
        country="United States",
        domain="software.example",
    )
    _make_lead(
        client,
        name="Retail Co",
        industry="Retail",
        country="Canada",
        domain="retail.example",
    )
    qualification = client.post(
        f"/api/leads/{software['id']}/qualify",
        json={
            "criteria": {"industries": ["software"], "countries": ["united states"]},
            "use_ai": False,
        },
    )
    assert qualification.status_code == 200
    score = qualification.json()["qualification"]["score"]

    campaign = _make_campaign(client, name="Analytics campaign")
    client.post(
        f"/api/campaigns/{campaign['id']}/leads",
        json={"lead_id": software["id"]},
    )

    response = client.get("/api/leads/analytics")
    assert response.status_code == 200, response.text
    analytics = response.json()
    assert analytics["total_leads"] == 2
    assert analytics["by_stage"] == {"discovered": 2}
    assert analytics["by_status"] == {"new": 2}
    assert analytics["by_verification"] == {"unverified": 2}
    assert analytics["by_source_type"] == {"manual": 2}
    assert analytics["average_score"] == score
    assert analytics["qualifications"] == 1
    assert analytics["campaigns"]["total"] == 1
    assert analytics["campaigns"]["leads_linked"] == 1
    industries = {item["value"]: item["count"] for item in analytics["top_industries"]}
    assert industries == {"Software": 1, "Retail": 1}


def test_providers_metadata_reports_configuration(client, monkeypatch):
    for name in (
        "AGENTICS_ENABLE_PUBLIC_WEB_DISCOVERY",
        "AGENTICS_GOOGLE_PLACES_API_KEY",
        "AGENTICS_CLEARBIT_API_KEY",
        "AGENTICS_LEAD_SEARCH_URL",
        "AGENTICS_LEAD_DIRECTORY_URL",
    ):
        monkeypatch.delenv(name, raising=False)

    response = client.get("/api/leads/providers")
    assert response.status_code == 200, response.text
    payload = response.json()
    providers = {item["name"]: item for item in payload["providers"]}

    assert set(providers) == {
        "manual",
        "duckduckgo_html",
        "google_places",
        "search_api",
        "directory_api",
        "website_url",
        "none",
        "website",
        "clearbit",
    }
    assert payload["live_discovery_available"] is False
    assert "Live lead discovery is unavailable" in payload["message"]
    assert providers["manual"]["configured"] is True
    assert providers["manual"]["live"] is False
    assert providers["manual"]["requires_key"] is False
    assert providers["duckduckgo_html"]["configured"] is False
    assert providers["duckduckgo_html"]["live"] is True
    assert providers["duckduckgo_html"]["requires_key"] is False
    assert providers["google_places"]["configured"] is False
    assert providers["google_places"]["live"] is True
    assert providers["google_places"]["requires_key"] is True
    assert providers["search_api"]["configured"] is False
    assert providers["search_api"]["live"] is True
    assert providers["directory_api"]["configured"] is False
    assert providers["website_url"]["configured"] is False
    assert providers["none"]["configured"] is True
    assert providers["website"]["configured"] is False
    assert providers["clearbit"]["configured"] is False
    assert providers["clearbit"]["requires_key"] is True


def test_configured_search_provider_enforces_ssl_allowlist_and_ssrf(monkeypatch):
    from backend.leads.providers import ConfiguredHttpDiscoveryProvider

    provider = ConfiguredHttpDiscoveryProvider(
        "search_api",
        label="Test search API",
        url_env="AGENTICS_LEAD_SEARCH_URL",
        key_env="AGENTICS_LEAD_SEARCH_API_KEY",
        hosts_env="AGENTICS_LEAD_SEARCH_ALLOWED_HOSTS",
        terms_env="AGENTICS_LEAD_SEARCH_TERMS_URL",
        description="test",
    )

    # HTTPS is required unless explicitly opted in.
    monkeypatch.setenv("AGENTICS_LEAD_SEARCH_URL", "http://1.1.1.1/search")
    assert provider.configured({}) is False

    monkeypatch.setenv("AGENTICS_LEAD_SEARCH_URL", "https://127.0.0.1/search")
    assert provider.configured({}) is False

    monkeypatch.setenv("AGENTICS_LEAD_SEARCH_URL", "https://1.1.1.1/search")
    monkeypatch.setenv("AGENTICS_LEAD_SEARCH_ALLOWED_HOSTS", "api.example.com")
    assert provider.configured({}) is False

    monkeypatch.setenv("AGENTICS_LEAD_SEARCH_ALLOWED_HOSTS", "1.1.1.1")
    assert provider.configured({}) is True


def test_configured_search_provider_search_uses_key_and_maps_results(monkeypatch):
    from backend.leads.providers import ConfiguredHttpDiscoveryProvider
    import backend.leads.providers as provider_module

    provider = ConfiguredHttpDiscoveryProvider(
        "search_api",
        label="Test search API",
        url_env="AGENTICS_LEAD_SEARCH_URL",
        key_env="AGENTICS_LEAD_SEARCH_API_KEY",
        hosts_env="AGENTICS_LEAD_SEARCH_ALLOWED_HOSTS",
        terms_env="AGENTICS_LEAD_SEARCH_TERMS_URL",
        description="test",
    )
    captured: dict[str, object] = {}

    async def fake_fetch(url, *, label, params=None, headers=None, **kwargs):
        captured["url"] = url
        captured["params"] = params
        captured["headers"] = dict(headers or {})
        return (
            json.dumps(
                {
                    "results": [
                        {
                            "name": "Directory Dental",
                            "website": "https://directory-dental.example",
                            "source_url": "https://directory.example/dental",
                            "industry": "Dental",
                        }
                    ]
                }
            ).encode(),
            url,
        )

    monkeypatch.setattr(provider_module, "_fetch_limited", fake_fetch)
    monkeypatch.setenv("AGENTICS_LEAD_SEARCH_URL", "https://1.1.1.1/search")
    monkeypatch.setenv("AGENTICS_LEAD_SEARCH_API_KEY", "secret-token")
    monkeypatch.setenv("AGENTICS_LEAD_SEARCH_ALLOWED_HOSTS", "1.1.1.1")

    results = asyncio.run(provider.search("dentists", limit=5, settings={}))

    assert captured["url"] == "https://1.1.1.1/search"
    assert captured["params"] == {"q": "dentists", "limit": 5}
    assert captured["headers"]["Authorization"] == "Bearer secret-token"
    assert len(results) == 1
    assert results[0].name == "Directory Dental"
    assert results[0].source_url == "https://directory.example/dental"
    assert "secret-token" not in repr(results)


def test_configured_provider_maps_only_explicit_real_fields():
    from backend.leads.providers import _configured_business

    record = _configured_business(
        {
            "name": "Real Dental Group",
            "website": "https://realdental.example",
            "industry": "Dental",
            "description": "General dentistry.",
            "source_url": "https://directory.example/realdental",
            "email": "hello@realdental.example",
        },
        "search_api",
    )
    assert record is not None
    assert record.name == "Real Dental Group"
    assert record.website == "https://realdental.example"
    assert record.source_url == "https://directory.example/realdental"
    assert record.contact_email == "hello@realdental.example"
    assert record.contact_phone is None
    assert record.contact_name is None

    missing = _configured_business({"industry": "Dental"}, "search_api")
    assert missing is None


def test_discovery_provenance_is_stored(client, monkeypatch):
    monkeypatch.setenv("AGENTICS_ENABLE_PUBLIC_WEB_DISCOVERY", "true")

    async def fake_search(self, query, *, limit, settings=None):
        return [
            DiscoveredBusiness(
                name="Provenance Dental",
                description="Public directory record.",
                source_url="https://directory.example/provenance-dental",
            )
        ]

    monkeypatch.setattr(DuckDuckGoHtmlDiscoveryProvider, "search", fake_search)

    response = client.post(
        "/api/leads/discover",
        json={"provider": "duckduckgo_html", "query": "dentists", "limit": 1},
    )
    assert response.status_code == 200, response.text
    data = response.json()

    source = data["sources"][0]
    assert source["provider"] == "duckduckgo_html"
    assert source["verification_status"] == "unverified"
    assert source["retrieved_at"]
    assert source["raw_reference"]["verification_status"] == "unverified"

    lead = data["leads"][0]
    assert lead["source_type"] == "discovery"
    assert lead["source_id"] == source["id"]
    assert lead["source_url"] == "https://directory.example/provenance-dental"
    assert lead["verification_status"] == "unverified"
    assert lead["verified_at"] is None
