"""Discovery and enrichment provider interfaces.

Only real provider responses are mapped into :class:`DiscoveredBusiness` and
:class:`EnrichmentResult`. Providers never guess contact details, never bypass
site restrictions, and raise :class:`ProviderUnavailable` when an external
service is disabled, unconfigured, or unreachable. All external calls are
opt-in through environment variables (never hard-coded secrets).
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re
import socket
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import httpx

DUCKDUCKGO_URL = "https://html.duckduckgo.com/html/"
GOOGLE_PLACES_URL = "https://maps.googleapis.com/maps/api/place/textsearch/json"
CLEARBIT_URL = "https://api.clearbit.com/v2/companies/find"

PUBLIC_WEB_ENV = "AGENTICS_ENABLE_PUBLIC_WEB_DISCOVERY"
GOOGLE_PLACES_ENV = "AGENTICS_GOOGLE_PLACES_API_KEY"
CLEARBIT_ENV = "AGENTICS_CLEARBIT_API_KEY"

REQUEST_TIMEOUT = httpx.Timeout(15.0)
USER_AGENT = "AgenticsOS/0.2 (lead-research; contact: local-operator)"

# Configurable HTTP discovery providers. URLs and allowlists are non-secret and
# may come from runtime settings; API keys are read from the environment only.
CONFIGURED_SEARCH_URL_ENV = "AGENTICS_LEAD_SEARCH_URL"
CONFIGURED_SEARCH_KEY_ENV = "AGENTICS_LEAD_SEARCH_API_KEY"
CONFIGURED_SEARCH_HOSTS_ENV = "AGENTICS_LEAD_SEARCH_ALLOWED_HOSTS"
CONFIGURED_SEARCH_TERMS_ENV = "AGENTICS_LEAD_SEARCH_TERMS_URL"

CONFIGURED_DIRECTORY_URL_ENV = "AGENTICS_LEAD_DIRECTORY_URL"
CONFIGURED_DIRECTORY_KEY_ENV = "AGENTICS_LEAD_DIRECTORY_API_KEY"
CONFIGURED_DIRECTORY_HOSTS_ENV = "AGENTICS_LEAD_DIRECTORY_ALLOWED_HOSTS"
CONFIGURED_DIRECTORY_TERMS_ENV = "AGENTICS_LEAD_DIRECTORY_TERMS_URL"

CONFIGURED_QUERY_PARAM_ENV = "AGENTICS_LEAD_QUERY_PARAM"
CONFIGURED_LIMIT_PARAM_ENV = "AGENTICS_LEAD_LIMIT_PARAM"

INSECURE_HTTP_ENV = "AGENTICS_LEAD_ALLOW_INSECURE_HTTP"
HTTP_TIMEOUT_ENV = "AGENTICS_LEAD_HTTP_TIMEOUT_SECONDS"
HTTP_MAX_BYTES_ENV = "AGENTICS_LEAD_HTTP_MAX_BYTES"
HTTP_MIN_INTERVAL_ENV = "AGENTICS_LEAD_HTTP_MIN_INTERVAL_SECONDS"

DEFAULT_HTTP_TIMEOUT_SECONDS = 15.0
DEFAULT_HTTP_MAX_BYTES = 1_000_000
DEFAULT_HTTP_MIN_INTERVAL_SECONDS = 1.0
MAX_REDIRECTS = 3
BLOCKED_HOSTS = {"localhost", "localhost.localdomain"}
BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".corp")

_http_last_call: dict[str, float] = {}
_http_rate_lock = asyncio.Lock()


class ProviderUnavailable(RuntimeError):
    """An external provider is disabled, unconfigured, or unreachable."""


@dataclass
class DiscoveredBusiness:
    """A single business record parsed from a real provider response.

    ``name`` is the only required field. Every other field is left empty unless
    the provider actually returned it. Contact details in particular are never
    inferred from a website or a search snippet.
    """

    name: str
    legal_name: str | None = None
    domain: str | None = None
    website: str | None = None
    industry: str | None = None
    country: str | None = None
    region: str | None = None
    city: str | None = None
    description: str | None = None
    source_url: str | None = None
    external_id: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    contact_name: str | None = None
    contact_role: str | None = None


@dataclass
class EnrichmentResult:
    """Fields and evidence returned by an enrichment provider."""

    fields: dict[str, Any] = field(default_factory=dict)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    status: str = "not_configured"
    error: str | None = None


def _truthy(value: Any) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "on", "enabled")


def _setting(settings: dict[str, Any] | None, key: str, env_name: str) -> Any:
    """Read a runtime setting, falling back to the environment.

    Secrets are only ever read from the environment or an explicitly supplied
    settings mapping; they are never written to source or returned to clients.
    """

    if settings and key in settings and settings[key] not in (None, ""):
        return settings[key]
    return os.getenv(env_name)


def public_web_enabled(settings: dict[str, Any] | None) -> bool:
    return _truthy(
        _setting(settings, "enable_public_web_discovery", PUBLIC_WEB_ENV)
    )


def _api_key(settings: dict[str, Any] | None, key: str, env_name: str) -> str | None:
    value = _setting(settings, key, env_name)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _hostname(value: str | None) -> str | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    if "://" not in text:
        text = "https://" + text
    try:
        host = urlparse(text).hostname
    except ValueError:
        return None
    if not host:
        return None
    host = host.lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    return host or None


def _env_int(settings: dict[str, Any] | None, key: str, env_name: str, default: int) -> int:
    raw = _setting(settings, key, env_name)
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _env_float(
    settings: dict[str, Any] | None, key: str, env_name: str, default: float
) -> float:
    raw = _setting(settings, key, env_name)
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _allow_insecure_http(settings: dict[str, Any] | None) -> bool:
    return _truthy(_setting(settings, "lead_allow_insecure_http", INSECURE_HTTP_ENV))


def _http_timeout(settings: dict[str, Any] | None) -> float:
    value = _env_float(
        settings,
        "lead_http_timeout_seconds",
        HTTP_TIMEOUT_ENV,
        DEFAULT_HTTP_TIMEOUT_SECONDS,
    )
    return max(3.0, min(value, 60.0))


def _http_max_bytes(settings: dict[str, Any] | None) -> int:
    value = _env_int(
        settings,
        "lead_http_max_bytes",
        HTTP_MAX_BYTES_ENV,
        DEFAULT_HTTP_MAX_BYTES,
    )
    return max(10_000, min(value, 5_000_000))


def _http_min_interval(settings: dict[str, Any] | None) -> float:
    value = _env_float(
        settings,
        "lead_http_min_interval_seconds",
        HTTP_MIN_INTERVAL_ENV,
        DEFAULT_HTTP_MIN_INTERVAL_SECONDS,
    )
    return max(0.0, min(value, 60.0))


def _split_hosts(value: Any) -> list[str]:
    if value in (None, ""):
        return []
    if isinstance(value, (list, tuple, set)):
        raw_items = [str(item) for item in value]
    else:
        raw_items = re.split(r"[\s,]+", str(value))
    hosts: list[str] = []
    for item in raw_items:
        host = item.strip().lower().strip(".")
        if not host:
            continue
        if host.startswith("*."):
            host = "*." + host[2:].strip(".")
        hosts.append(host)
    return hosts


def _host_allowed(host: str, allowed_hosts: list[str]) -> bool:
    if not allowed_hosts:
        return True
    host = str(host or "").strip().lower().strip(".")
    for entry in allowed_hosts:
        if entry.startswith("*."):
            suffix = entry[2:]
            if host == suffix or host.endswith("." + suffix):
                return True
        elif host == entry:
            return True
    return False


def _is_public_host(host: str, *, resolve: bool = False) -> tuple[bool, str]:
    """Reject localhost, private networks, and non-public IP addresses.

    When ``resolve`` is true, every DNS answer must be globally routable. This
    is the SSRF gate used before any configured API or website request.
    """

    host = str(host or "").strip().lower().strip(".").strip("[]")
    if not host or host in BLOCKED_HOSTS:
        return False, "the host is localhost or empty"
    if any(host.endswith(suffix) for suffix in BLOCKED_HOST_SUFFIXES):
        return False, "the host is a local-only name"

    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        if not resolve:
            if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*[a-z0-9]", host):
                return False, "the host is not a valid public hostname"
            return True, ""
        try:
            infos = socket.getaddrinfo(host, None)
        except OSError:
            return False, "the host could not be resolved"
        addresses = []
        for info in infos:
            try:
                addresses.append(ipaddress.ip_address(info[4][0]))
            except (ValueError, IndexError):
                return False, "the host resolved to an invalid address"

    if not addresses:
        return False, "the host did not resolve to an address"
    for address in addresses:
        if not address.is_global:
            return False, "the host resolves to a non-public IP address"
    return True, ""


def _validate_http_url(
    url: str,
    *,
    allowed_hosts: list[str] | None = None,
    require_https: bool = True,
    resolve: bool = False,
) -> str:
    """Validate a URL before any outbound request. Raises on unsafe input."""

    text = str(url or "").strip()
    if not text:
        raise ProviderUnavailable("No provider URL is configured.")
    try:
        parsed = urlparse(text)
        host = parsed.hostname
    except ValueError as exc:
        raise ProviderUnavailable("The provider URL is not valid.") from exc

    if parsed.scheme not in ("http", "https"):
        raise ProviderUnavailable("Only http and https provider URLs are supported.")
    if require_https and parsed.scheme != "https":
        raise ProviderUnavailable(
            "The provider URL must use HTTPS. Set "
            f"{INSECURE_HTTP_ENV}=true only for a trusted local development endpoint."
        )
    if parsed.username or parsed.password:
        raise ProviderUnavailable(
            "Provider URLs with embedded credentials are not allowed; use an environment API key."
        )
    if not host:
        raise ProviderUnavailable("The provider URL has no host.")
    if not _host_allowed(host, list(allowed_hosts or [])):
        raise ProviderUnavailable(
            f"Provider host '{host}' is not in the configured host allowlist."
        )
    public, reason = _is_public_host(host, resolve=resolve)
    if not public:
        raise ProviderUnavailable(f"Refusing provider host '{host}': {reason}.")
    return text


async def _respect_rate_limit(host: str, min_interval: float) -> None:
    if min_interval <= 0:
        return
    async with _http_rate_lock:
        previous = _http_last_call.get(host, 0.0)
        wait = min_interval - (time.monotonic() - previous)
        if wait > 0:
            await asyncio.sleep(wait)
        _http_last_call[host] = time.monotonic()


async def _fetch_limited(
    url: str,
    *,
    label: str,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    allowed_hosts: list[str] | None = None,
    require_https: bool = True,
    accept: str = "",
    timeout: float = DEFAULT_HTTP_TIMEOUT_SECONDS,
    max_bytes: int = DEFAULT_HTTP_MAX_BYTES,
    min_interval: float = 0.0,
    resolve: bool = True,
) -> tuple[bytes, str]:
    """Fetch a URL with redirect, SSRF, timeout, and response-size limits."""

    current = url
    request_params = dict(params or {})
    request_headers = {"User-Agent": USER_AGENT, "Accept": accept or "*/*"}
    request_headers.update(headers or {})

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(timeout),
        follow_redirects=False,
        headers=request_headers,
    ) as client:
        for redirect_count in range(MAX_REDIRECTS + 1):
            current = _validate_http_url(
                current,
                allowed_hosts=allowed_hosts,
                require_https=require_https,
                resolve=resolve,
            )
            parsed = urlparse(current)
            await _respect_rate_limit(parsed.hostname or "", min_interval)
            async with client.stream(
                "GET", current, params=request_params or None
            ) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("location")
                    if not location:
                        raise ProviderUnavailable(
                            f"{label} returned a redirect without a Location header."
                        )
                    if redirect_count >= MAX_REDIRECTS:
                        raise ProviderUnavailable(
                            f"{label} redirected more than {MAX_REDIRECTS} times."
                        )
                    current = urljoin(current, location)
                    request_params = {}
                    continue

                if response.status_code == 429:
                    retry_after = (response.headers.get("retry-after") or "").strip()
                    suffix = (
                        f" Retry after {retry_after} seconds."
                        if retry_after
                        else " Try again later."
                    )
                    raise ProviderUnavailable(
                        f"{label} rate limit reached (HTTP 429).{suffix}"
                    )
                if response.status_code >= 400:
                    raise ProviderUnavailable(
                        f"{label} returned HTTP {response.status_code}."
                    )

                content_type = (response.headers.get("content-type") or "").lower()
                if accept and content_type and accept not in content_type:
                    raise ProviderUnavailable(
                        f"{label} returned unexpected content type "
                        f"'{content_type.split(';')[0]}'."
                    )

                payload = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(payload) + len(chunk) > max_bytes:
                        raise ProviderUnavailable(
                            f"{label} response exceeded the {max_bytes}-byte limit."
                        )
                    payload.extend(chunk)
                return bytes(payload), current

    raise ProviderUnavailable(f"{label} did not return a response.")


def _first(item: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = item.get(key)
        if value not in (None, "", []):
            return value
    return None


def _clean_url(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = urlparse(text)
    except ValueError:
        return None
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return text
    return None


def _configured_business(item: dict[str, Any], provider_id: str) -> DiscoveredBusiness | None:
    """Map one external record without inventing or inferring any field."""

    if not isinstance(item, dict):
        return None
    name = _first(item, "name", "business_name", "company_name", "legal_name")
    if not name:
        return None
    website = _clean_url(_first(item, "website", "site", "url"))
    website_raw = _first(item, "website", "site", "url")
    domain = _first(item, "domain")
    if not domain and website_raw:
        domain = _hostname(str(website_raw))
    source_url = _clean_url(
        _first(item, "source_url", "profile_url", "url", "website")
    )
    return DiscoveredBusiness(
        name=str(name).strip(),
        legal_name=_first(item, "legal_name", "legalName"),
        domain=str(domain).strip() if domain else None,
        website=website,
        industry=_first(item, "industry", "sector", "category"),
        country=_first(item, "country", "country_name"),
        region=_first(item, "region", "state", "province"),
        city=_first(item, "city", "locality", "town"),
        description=_first(item, "description", "summary", "about", "snippet"),
        source_url=source_url,
        external_id=_first(item, "id", "external_id", "place_id"),
        contact_email=_first(item, "contact_email", "email", "business_email"),
        contact_phone=_first(item, "contact_phone", "phone", "telephone"),
        contact_name=_first(item, "contact_name", "contact_person"),
        contact_role=_first(item, "contact_role", "role", "job_title"),
    )


# ---------------------------------------------------------------------------
# Discovery providers
# ---------------------------------------------------------------------------


class DiscoveryProvider(ABC):
    name = "base"
    requires_key = False

    @abstractmethod
    def configured(self, settings: dict[str, Any] | None) -> bool:
        ...

    @abstractmethod
    async def search(
        self,
        query: str,
        *,
        limit: int,
        settings: dict[str, Any] | None = None,
    ) -> list[DiscoveredBusiness]:
        ...


class ManualDiscoveryProvider(DiscoveryProvider):
    """No external discovery. Leads are added by hand or through CSV."""

    name = "manual"
    requires_key = False

    def configured(self, settings: dict[str, Any] | None) -> bool:
        return True

    async def search(
        self,
        query: str,
        *,
        limit: int,
        settings: dict[str, Any] | None = None,
    ) -> list[DiscoveredBusiness]:
        return []


class _DuckDuckGoParser(HTMLParser):
    """Extract result titles, links, and snippets from DuckDuckGo HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._in_link = False
        self._link_href = ""
        self._link_text: list[str] = []
        self._in_snippet = False
        self._snippet_tag = ""
        self._snippet_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {key: (value or "") for key, value in attrs}
        classes = attributes.get("class", "").split()
        if tag == "a" and "result__a" in classes:
            self._in_link = True
            self._link_href = attributes.get("href", "")
            self._link_text = []
            return
        if "result__snippet" in classes and not self._in_snippet:
            self._in_snippet = True
            self._snippet_tag = tag
            self._snippet_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_link:
            title = " ".join("".join(self._link_text).split())
            href = self._link_href.strip()
            if title and href:
                self.results.append({"title": title, "href": href, "snippet": ""})
            self._in_link = False
            self._link_href = ""
            self._link_text = []
        if self._in_snippet and tag == self._snippet_tag:
            snippet = " ".join("".join(self._snippet_text).split())
            if self.results and snippet and not self.results[-1]["snippet"]:
                self.results[-1]["snippet"] = snippet
            self._in_snippet = False
            self._snippet_tag = ""
            self._snippet_text = []

    def handle_data(self, data: str) -> None:
        if self._in_link:
            self._link_text.append(data)
        if self._in_snippet:
            self._snippet_text.append(data)


def _decode_duckduckgo_href(href: str) -> str:
    """Resolve DuckDuckGo's redirect wrapper to the real destination URL.

    This only follows the ``uddg`` parameter already present in the response;
    it does not fetch extra pages or bypass any site restriction.
    """

    if href.startswith("//"):
        href = "https:" + href
    try:
        parsed = urlparse(href)
    except ValueError:
        return href
    if parsed.netloc.endswith("duckduckgo.com") and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg", [None])[0]
        if target:
            return unquote(target)
    return href


class DuckDuckGoHtmlDiscoveryProvider(DiscoveryProvider):
    """Opt-in public web search using DuckDuckGo's HTML endpoint.

    The provider returns only parsed result evidence: a title, the result URL,
    and the snippet. Contact details are never guessed. A failed request raises
    :class:`ProviderUnavailable` and produces no leads.
    """

    name = "duckduckgo_html"
    requires_key = False
    live = True

    def configured(self, settings: dict[str, Any] | None) -> bool:
        return public_web_enabled(settings)

    async def search(
        self,
        query: str,
        *,
        limit: int,
        settings: dict[str, Any] | None = None,
    ) -> list[DiscoveredBusiness]:
        if not self.configured(settings):
            raise ProviderUnavailable(
                "Public web discovery is disabled. Set "
                f"{PUBLIC_WEB_ENV}=true to enable the DuckDuckGo HTML provider."
            )

        try:
            async with httpx.AsyncClient(
                timeout=REQUEST_TIMEOUT,
                follow_redirects=True,
                headers={"User-Agent": USER_AGENT},
            ) as client:
                response = await client.get(DUCKDUCKGO_URL, params={"q": query})
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(
                f"DuckDuckGo request failed: {type(exc).__name__}."
            ) from exc

        if response.status_code >= 400:
            raise ProviderUnavailable(
                f"DuckDuckGo returned HTTP {response.status_code}."
            )

        parser = _DuckDuckGoParser()
        try:
            parser.feed(response.text)
        except Exception as exc:  # pragma: no cover - defensive parser guard
            raise ProviderUnavailable(
                f"DuckDuckGo HTML could not be parsed: {type(exc).__name__}."
            ) from exc

        businesses: list[DiscoveredBusiness] = []
        seen: set[str] = set()
        for result in parser.results:
            if len(businesses) >= max(1, limit):
                break
            url = _decode_duckduckgo_href(result["href"])
            if not url.startswith(("http://", "https://")) or url in seen:
                continue
            seen.add(url)
            businesses.append(
                DiscoveredBusiness(
                    name=result["title"],
                    website=None,
                    domain=_hostname(url),
                    description=result["snippet"] or None,
                    source_url=url,
                )
            )
        return businesses


def _google_address_component(components: list[dict[str, Any]], wanted: str) -> str | None:
    for component in components:
        if wanted in (component.get("types") or []):
            value = component.get("long_name") or component.get("short_name")
            if value:
                return str(value)
    return None


class GooglePlacesDiscoveryProvider(DiscoveryProvider):
    """Google Places Text Search provider (requires an API key)."""

    name = "google_places"
    requires_key = True
    live = True

    def configured(self, settings: dict[str, Any] | None) -> bool:
        return _api_key(settings, "google_places_api_key", GOOGLE_PLACES_ENV) is not None

    async def search(
        self,
        query: str,
        *,
        limit: int,
        settings: dict[str, Any] | None = None,
    ) -> list[DiscoveredBusiness]:
        key = _api_key(settings, "google_places_api_key", GOOGLE_PLACES_ENV)
        if not key:
            raise ProviderUnavailable(
                "Google Places is not configured. Set "
                f"{GOOGLE_PLACES_ENV} to enable it."
            )

        try:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
                response = await client.get(
                    GOOGLE_PLACES_URL,
                    params={"query": query, "key": key},
                )
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(
                f"Google Places request failed: {type(exc).__name__}."
            ) from exc

        if response.status_code >= 400:
            raise ProviderUnavailable(
                f"Google Places returned HTTP {response.status_code}."
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise ProviderUnavailable("Google Places returned invalid JSON.") from exc

        status = str(data.get("status", ""))
        if status == "ZERO_RESULTS":
            return []
        if status != "OK":
            detail = data.get("error_message") or status or "unknown error"
            raise ProviderUnavailable(f"Google Places returned status: {detail}.")

        businesses: list[DiscoveredBusiness] = []
        for result in data.get("results", []) or []:
            if len(businesses) >= max(1, limit):
                break
            name = result.get("name")
            if not name:
                continue
            components = result.get("address_components") or []
            place_id = result.get("place_id")
            source_url = result.get("url")
            if not source_url and place_id:
                source_url = f"https://www.google.com/maps/place/?q=place_id:{place_id}"
            businesses.append(
                DiscoveredBusiness(
                    name=str(name),
                    domain=_hostname(result.get("website")),
                    website=result.get("website") or None,
                    country=_google_address_component(components, "country"),
                    region=_google_address_component(
                        components, "administrative_area_level_1"
                    ),
                    city=_google_address_component(components, "locality")
                    or _google_address_component(components, "postal_town"),
                    source_url=source_url,
                    external_id=place_id,
                    contact_phone=result.get("formatted_phone_number")
                    or result.get("international_phone_number"),
                )
            )
        return businesses


class ConfiguredHttpDiscoveryProvider(DiscoveryProvider):
    """Generic JSON API adapter for an operator-configured search or directory.

    The endpoint must be explicitly configured, must use HTTPS by default, and
    is protected by a host allowlist, DNS/IP SSRF checks, redirect validation,
    a timeout, and a response-size limit. Credentials are sent only as an
    Authorization header and are never returned in errors or provider metadata.
    """

    live = True

    def __init__(
        self,
        provider_id: str,
        *,
        label: str,
        url_env: str,
        key_env: str,
        hosts_env: str,
        terms_env: str,
        description: str,
    ) -> None:
        self.name = provider_id
        self.label = label
        self.url_env = url_env
        self.key_env = key_env
        self.hosts_env = hosts_env
        self.terms_env = terms_env
        self.description = description
        self.requires_key = False

    def _url(self, settings: dict[str, Any] | None) -> str | None:
        value = _setting(settings, f"lead_{self.name}_url", self.url_env)
        text = str(value or "").strip()
        return text or None

    def _api_key(self, settings: dict[str, Any] | None) -> str | None:
        value = _setting(
            settings, f"lead_{self.name}_api_key", self.key_env
        )
        text = str(value or "").strip()
        return text or None

    def _allowed_hosts(self, settings: dict[str, Any] | None) -> list[str]:
        value = _setting(
            settings, f"lead_{self.name}_allowed_hosts", self.hosts_env
        )
        return _split_hosts(value)

    def terms_url(self, settings: dict[str, Any] | None) -> str | None:
        value = _setting(settings, f"lead_{self.name}_terms_url", self.terms_env)
        return _clean_url(value)

    def configured(self, settings: dict[str, Any] | None) -> bool:
        url = self._url(settings)
        if not url:
            return False
        try:
            _validate_http_url(
                url,
                allowed_hosts=self._allowed_hosts(settings) or None,
                require_https=not _allow_insecure_http(settings),
                resolve=False,
            )
        except ProviderUnavailable:
            return False
        return True

    async def search(
        self,
        query: str,
        *,
        limit: int,
        settings: dict[str, Any] | None = None,
    ) -> list[DiscoveredBusiness]:
        url = self._url(settings)
        if not url:
            raise ProviderUnavailable(
                f"{self.label} is not configured. Set {self.url_env} to enable it."
            )
        allowed_hosts = self._allowed_hosts(settings)
        if not allowed_hosts:
            parsed = urlparse(url)
            allowed_hosts = [parsed.hostname] if parsed.hostname else []
        headers = {"Accept": "application/json"}
        key = self._api_key(settings)
        if key:
            headers["Authorization"] = f"Bearer {key}"

        timeout = _http_timeout(settings)
        max_bytes = _http_max_bytes(settings)
        params = {
            str(
                _setting(
                    settings,
                    f"lead_{self.name}_query_param",
                    CONFIGURED_QUERY_PARAM_ENV,
                )
                or "q"
            ): query,
            str(
                _setting(
                    settings,
                    f"lead_{self.name}_limit_param",
                    CONFIGURED_LIMIT_PARAM_ENV,
                )
                or "limit"
            ): max(1, min(int(limit or 1), 100)),
        }
        try:
            payload, _ = await _fetch_limited(
                url,
                label=self.label,
                params=params,
                headers=headers,
                allowed_hosts=allowed_hosts,
                require_https=not _allow_insecure_http(settings),
                accept="application/json",
                timeout=timeout,
                max_bytes=max_bytes,
                min_interval=_http_min_interval(settings),
            )
        except ProviderUnavailable:
            raise
        except Exception as exc:  # defensive: never leak credentials or raw payloads
            raise ProviderUnavailable(
                f"{self.label} request failed: {type(exc).__name__}."
            ) from exc

        try:
            data = json.loads(payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProviderUnavailable(
                f"{self.label} returned invalid JSON."
            ) from exc

        items: list[Any] | None = None
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            for key_name in ("results", "data", "businesses", "items", "records"):
                candidate = data.get(key_name)
                if isinstance(candidate, list):
                    items = candidate
                    break
            if items is None and any(
                data.get(key) for key in ("name", "business_name", "company_name")
            ):
                items = [data]
        if items is None:
            raise ProviderUnavailable(
                f"{self.label} response must be a list or contain a 'results' list."
            )

        businesses: list[DiscoveredBusiness] = []
        for item in items:
            if len(businesses) >= max(1, limit):
                break
            record = _configured_business(item, self.name)
            if record is not None:
                businesses.append(record)
        return businesses


class WebsiteUrlDiscoveryProvider(DiscoveryProvider):
    """Discover one business from a public company website URL.

    This is not a crawler. It fetches exactly the supplied public URL (plus any
    public redirect) and returns only the page title and meta description. It
    applies the same SSRF, timeout, and response-size protections as the
    configured API providers.
    """

    name = "website_url"
    requires_key = False
    live = True

    def configured(self, settings: dict[str, Any] | None) -> bool:
        return public_web_enabled(settings)

    async def search(
        self,
        query: str,
        *,
        limit: int,
        settings: dict[str, Any] | None = None,
    ) -> list[DiscoveredBusiness]:
        if not self.configured(settings):
            raise ProviderUnavailable(
                "Public website discovery is disabled. Set "
                f"{PUBLIC_WEB_ENV}=true to enable the website URL provider."
            )
        raw = str(query or "").strip()
        if not raw:
            return []
        if "://" not in raw:
            raw = "https://" + raw
        try:
            payload, final_url = await _fetch_limited(
                raw,
                label="Public website",
                require_https=False,
                accept="text/html",
                timeout=_http_timeout(settings),
                max_bytes=_http_max_bytes(settings),
                min_interval=_http_min_interval(settings),
            )
        except ProviderUnavailable:
            raise
        except Exception as exc:  # defensive: never expose raw request details
            raise ProviderUnavailable(
                f"Public website request failed: {type(exc).__name__}."
            ) from exc

        parser = _WebsiteMetaParser()
        try:
            parser.feed(payload.decode("utf-8", errors="replace"))
        except Exception as exc:  # pragma: no cover - defensive parser guard
            raise ProviderUnavailable(
                f"Public website HTML could not be parsed: {type(exc).__name__}."
            ) from exc

        host = _hostname(final_url) or urlparse(final_url).hostname or final_url
        name = parser.title or host
        return [
            DiscoveredBusiness(
                name=name,
                website=final_url,
                domain=_hostname(final_url),
                description=parser.description,
                source_url=final_url,
            )
        ]


# ---------------------------------------------------------------------------
# Enrichment providers
# ---------------------------------------------------------------------------


class EnrichmentProvider(ABC):
    name = "base"
    requires_key = False

    @abstractmethod
    def configured(self, settings: dict[str, Any] | None) -> bool:
        ...

    @abstractmethod
    async def enrich(
        self,
        lead: dict[str, Any],
        settings: dict[str, Any] | None = None,
    ) -> EnrichmentResult:
        ...


class NoOpEnrichmentProvider(EnrichmentProvider):
    """Returns no fields. Useful to record that enrichment was not requested."""

    name = "none"
    requires_key = False

    def configured(self, settings: dict[str, Any] | None) -> bool:
        return True

    async def enrich(
        self,
        lead: dict[str, Any],
        settings: dict[str, Any] | None = None,
    ) -> EnrichmentResult:
        return EnrichmentResult(fields={}, evidence=[], status="not_configured")


class _WebsiteMetaParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title: str | None = None
        self.description: str | None = None
        self._in_title = False
        self._title_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {key: (value or "") for key, value in attrs}
        if tag == "title":
            self._in_title = True
            self._title_parts = []
        elif tag == "meta" and not self.description:
            name = attributes.get("name", "").strip().lower()
            if name == "description":
                content = attributes.get("content", "").strip()
                if content:
                    self.description = content

    def handle_endtag(self, tag: str) -> None:
        if tag == "title" and self._in_title:
            title = " ".join("".join(self._title_parts).split())
            self.title = title or None
            self._in_title = False
            self._title_parts = []

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)


class WebsiteEnrichmentProvider(EnrichmentProvider):
    """Opt-in website metadata extraction.

    Fetches the lead's stored website and extracts only ``<title>`` and
    ``<meta name="description">``. Every extracted value is returned with the
    URL it came from; no other fields are inferred.
    """

    name = "website"
    requires_key = False

    def configured(self, settings: dict[str, Any] | None) -> bool:
        return public_web_enabled(settings)

    async def enrich(
        self,
        lead: dict[str, Any],
        settings: dict[str, Any] | None = None,
    ) -> EnrichmentResult:
        if not self.configured(settings):
            raise ProviderUnavailable(
                "Website enrichment is disabled. Set "
                f"{PUBLIC_WEB_ENV}=true to enable it."
            )

        url = (lead.get("website") or "").strip()
        if not url:
            return EnrichmentResult(
                fields={},
                evidence=[],
                status="failed",
                error="Lead has no website URL; nothing was fetched.",
            )
        if "://" not in url:
            url = "https://" + url
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return EnrichmentResult(
                fields={},
                evidence=[],
                status="failed",
                error="Lead website is not a valid http(s) URL.",
            )

        try:
            async with httpx.AsyncClient(
                timeout=REQUEST_TIMEOUT,
                follow_redirects=True,
                headers={"User-Agent": USER_AGENT},
            ) as client:
                response = await client.get(url)
        except httpx.HTTPError as exc:
            return EnrichmentResult(
                fields={},
                evidence=[],
                status="failed",
                error=f"Website request failed: {type(exc).__name__}.",
            )

        final_url = str(response.url)
        if response.status_code >= 400:
            return EnrichmentResult(
                fields={},
                evidence=[],
                status="failed",
                error=f"Website returned HTTP {response.status_code}.",
            )

        content_type = response.headers.get("content-type", "").lower()
        if content_type and "html" not in content_type:
            return EnrichmentResult(
                fields={},
                evidence=[],
                status="failed",
                error=f"Website did not return HTML ({content_type.split(';')[0]}).",
            )

        parser = _WebsiteMetaParser()
        try:
            parser.feed(response.text)
        except Exception as exc:  # pragma: no cover - defensive parser guard
            return EnrichmentResult(
                fields={},
                evidence=[],
                status="failed",
                error=f"Website HTML could not be parsed: {type(exc).__name__}.",
            )

        fields: dict[str, Any] = {}
        evidence: list[dict[str, Any]] = []
        if parser.title:
            evidence.append(
                {
                    "provider": self.name,
                    "url": final_url,
                    "field": "page_title",
                    "value": parser.title,
                }
            )
        if parser.description:
            fields["description"] = parser.description
            evidence.append(
                {
                    "provider": self.name,
                    "url": final_url,
                    "field": "description",
                    "value": parser.description,
                }
            )
        if not evidence:
            evidence.append(
                {
                    "provider": self.name,
                    "url": final_url,
                    "field": None,
                    "value": None,
                    "note": "No <title> or meta description was found.",
                }
            )
        return EnrichmentResult(fields=fields, evidence=evidence, status="ok")


class ClearbitEnrichmentProvider(EnrichmentProvider):
    """Clearbit company lookup (requires an API key)."""

    name = "clearbit"
    requires_key = True

    def configured(self, settings: dict[str, Any] | None) -> bool:
        return _api_key(settings, "clearbit_api_key", CLEARBIT_ENV) is not None

    async def enrich(
        self,
        lead: dict[str, Any],
        settings: dict[str, Any] | None = None,
    ) -> EnrichmentResult:
        key = _api_key(settings, "clearbit_api_key", CLEARBIT_ENV)
        if not key:
            raise ProviderUnavailable(
                f"Clearbit is not configured. Set {CLEARBIT_ENV} to enable it."
            )

        domain = _hostname(lead.get("domain")) or _hostname(lead.get("website"))
        if not domain:
            return EnrichmentResult(
                fields={},
                evidence=[],
                status="failed",
                error="Lead has no domain or website to look up.",
            )

        request_url = f"{CLEARBIT_URL}?domain={domain}"
        try:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
                response = await client.get(
                    CLEARBIT_URL,
                    params={"domain": domain},
                    headers={"Authorization": f"Bearer {key}"},
                )
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(
                f"Clearbit request failed: {type(exc).__name__}."
            ) from exc

        if response.status_code == 404:
            return EnrichmentResult(
                fields={},
                evidence=[],
                status="not_found",
                error="Clearbit has no company record for this domain.",
            )
        if response.status_code >= 400:
            raise ProviderUnavailable(
                f"Clearbit returned HTTP {response.status_code}."
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise ProviderUnavailable("Clearbit returned invalid JSON.") from exc
        if not isinstance(data, dict):
            raise ProviderUnavailable("Clearbit returned an unexpected response shape.")

        category = data.get("category") or {}
        geo = data.get("geo") or {}
        site = data.get("site") or {}
        mapped: dict[str, Any] = {
            "legal_name": data.get("legalName"),
            "description": data.get("description"),
            "industry": category.get("industry") if isinstance(category, dict) else None,
            "country": geo.get("country") if isinstance(geo, dict) else None,
            "region": geo.get("state") if isinstance(geo, dict) else None,
            "city": geo.get("city") if isinstance(geo, dict) else None,
            "domain": data.get("domain"),
            "website": site.get("url") if isinstance(site, dict) else None,
        }
        fields: dict[str, Any] = {}
        evidence: list[dict[str, Any]] = []
        for name, value in mapped.items():
            if value in (None, ""):
                continue
            fields[name] = value
            evidence.append(
                {
                    "provider": self.name,
                    "url": request_url,
                    "field": name,
                    "value": value,
                }
            )
        return EnrichmentResult(fields=fields, evidence=evidence, status="ok")


# ---------------------------------------------------------------------------
# Provider lookup
# ---------------------------------------------------------------------------


def _normalize_provider_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")


def get_discovery_provider(
    name: str, settings: dict[str, Any] | None = None
) -> DiscoveryProvider:
    key = _normalize_provider_name(name)
    if key in ("manual", "none", ""):
        return ManualDiscoveryProvider()
    if key in ("duckduckgo", "duckduckgo_html", "ddg", "public_web"):
        return DuckDuckGoHtmlDiscoveryProvider()
    if key in ("google", "google_places", "places"):
        return GooglePlacesDiscoveryProvider()
    if key in ("search_api", "configured_search", "configured_search_api"):
        return ConfiguredHttpDiscoveryProvider(
            "search_api",
            label="Configured search API",
            url_env=CONFIGURED_SEARCH_URL_ENV,
            key_env=CONFIGURED_SEARCH_KEY_ENV,
            hosts_env=CONFIGURED_SEARCH_HOSTS_ENV,
            terms_env=CONFIGURED_SEARCH_TERMS_ENV,
            description="Calls a JSON search API configured by the operator.",
        )
    if key in ("directory_api", "configured_directory", "configured_directory_api"):
        return ConfiguredHttpDiscoveryProvider(
            "directory_api",
            label="Configured directory API",
            url_env=CONFIGURED_DIRECTORY_URL_ENV,
            key_env=CONFIGURED_DIRECTORY_KEY_ENV,
            hosts_env=CONFIGURED_DIRECTORY_HOSTS_ENV,
            terms_env=CONFIGURED_DIRECTORY_TERMS_ENV,
            description="Calls a permitted business-directory API configured by the operator.",
        )
    if key in ("website_url", "public_website", "company_website"):
        return WebsiteUrlDiscoveryProvider()
    raise ProviderUnavailable(f"Unknown discovery provider '{name}'.")


def get_enrichment_provider(
    name: str, settings: dict[str, Any] | None = None
) -> EnrichmentProvider:
    key = _normalize_provider_name(name)
    if key in ("none", "noop", "no_op", ""):
        return NoOpEnrichmentProvider()
    if key in ("website", "web", "website_meta"):
        return WebsiteEnrichmentProvider()
    if key in ("clearbit",):
        return ClearbitEnrichmentProvider()
    raise ProviderUnavailable(f"Unknown enrichment provider '{name}'.")


def available_providers(settings: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Describe every provider without exposing credentials."""

    discovery = [
        ManualDiscoveryProvider(),
        DuckDuckGoHtmlDiscoveryProvider(),
        GooglePlacesDiscoveryProvider(),
        ConfiguredHttpDiscoveryProvider(
            "search_api",
            label="Configured search API",
            url_env=CONFIGURED_SEARCH_URL_ENV,
            key_env=CONFIGURED_SEARCH_KEY_ENV,
            hosts_env=CONFIGURED_SEARCH_HOSTS_ENV,
            terms_env=CONFIGURED_SEARCH_TERMS_ENV,
            description="Calls a JSON search API configured by the operator.",
        ),
        ConfiguredHttpDiscoveryProvider(
            "directory_api",
            label="Configured directory API",
            url_env=CONFIGURED_DIRECTORY_URL_ENV,
            key_env=CONFIGURED_DIRECTORY_KEY_ENV,
            hosts_env=CONFIGURED_DIRECTORY_HOSTS_ENV,
            terms_env=CONFIGURED_DIRECTORY_TERMS_ENV,
            description="Calls a permitted business-directory API configured by the operator.",
        ),
        WebsiteUrlDiscoveryProvider(),
    ]
    enrichment = [
        NoOpEnrichmentProvider(),
        WebsiteEnrichmentProvider(),
        ClearbitEnrichmentProvider(),
    ]
    notes = {
        "manual": "No external calls; add leads by hand or with CSV import.",
        "duckduckgo_html": (
            "Opt-in public HTML search. Returns titles, URLs, and snippets only; "
            f"set {PUBLIC_WEB_ENV}=true to enable."
        ),
        "google_places": (
            f"Google Places Text Search. Requires {GOOGLE_PLACES_ENV}."
        ),
        "search_api": (
            "Calls a JSON search API configured with "
            f"{CONFIGURED_SEARCH_URL_ENV}. HTTPS, host allowlist, SSRF, timeout "
            "and response-size limits apply. No credentials are returned."
        ),
        "directory_api": (
            "Calls a permitted business-directory API configured with "
            f"{CONFIGURED_DIRECTORY_URL_ENV}. Confirm the provider's terms and "
            "rate limits before enabling it."
        ),
        "website_url": (
            "Fetches exactly one public company website URL (plus public "
            "redirects) and returns only its title and meta description. Set "
            f"{PUBLIC_WEB_ENV}=true to enable."
        ),
        "none": "Records that no enrichment was requested; never changes a lead.",
        "website": (
            "Fetches the lead's website and extracts only <title> and meta "
            f"description. Set {PUBLIC_WEB_ENV}=true to enable."
        ),
        "clearbit": f"Clearbit company lookup. Requires {CLEARBIT_ENV}.",
    }
    result: list[dict[str, Any]] = []
    for provider in discovery + enrichment:
        kind = "discovery" if isinstance(provider, DiscoveryProvider) else "enrichment"
        item = {
            "name": provider.name,
            "kind": kind,
            "configured": bool(provider.configured(settings)),
            "live": bool(getattr(provider, "live", False)),
            "requires_key": provider.requires_key,
            "note": notes.get(provider.name, ""),
        }
        if isinstance(provider, ConfiguredHttpDiscoveryProvider):
            terms = provider.terms_url(settings)
            if terms:
                item["terms_url"] = terms
        result.append(item)
    return result


def discovery_availability(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return provider status plus an explicit live-discovery availability flag."""

    providers = available_providers(settings)
    live = any(
        item["kind"] == "discovery" and item.get("live") and item["configured"]
        for item in providers
    )
    message = (
        "At least one live discovery provider is configured."
        if live
        else (
            "Live lead discovery is unavailable: no search, directory, or public "
            "website provider is configured. Use manual entry or CSV import, or "
            f"configure {CONFIGURED_SEARCH_URL_ENV}, {CONFIGURED_DIRECTORY_URL_ENV}, "
            f"or {PUBLIC_WEB_ENV}=true."
        )
    )
    return {
        "providers": providers,
        "live_discovery_available": live,
        "message": message,
    }
