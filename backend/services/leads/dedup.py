"""Deterministic lead identity normalization and duplicate detection.

We never invent identifiers. A lead only receives an identity when the
corresponding public field is present. Identity precedence is:

1. normalized website domain
2. normalized contact email
3. normalized phone number
4. normalized company name + country
5. normalized company name (only when the incoming record has no stronger id)

Name-only matching is deliberately conservative: it is not used when either
record already has a domain, email, or phone identity.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from ...database import utc_now

LEGAL_SUFFIXES = {
    "ag",
    "bv",
    "co",
    "company",
    "corp",
    "corporation",
    "gmbh",
    "group",
    "holding",
    "holdings",
    "inc",
    "incorporated",
    "limited",
    "llc",
    "llp",
    "ltd",
    "nv",
    "oy",
    "plc",
    "pte",
    "pvt",
    "sa",
    "sas",
    "srl",
    "ug",
}

STRONG_IDENTITIES = ("domain", "email", "phone")


class DuplicateLead(ValueError):
    def __init__(self, lead_id: str, identity_type: str, identity_value: str) -> None:
        self.lead_id = lead_id
        self.identity_type = identity_type
        self.identity_value = identity_value
        super().__init__(
            f"A lead with the same {identity_type.replace('_', ' ')} already exists ({identity_value})."
        )


def clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def normalize_domain(value: str | None) -> str | None:
    """Return a lower-case host without ``www.`` or a path.

    ``https://www.Acme.com/about`` -> ``acme.com``. Invalid or non-public
    looking inputs return ``None`` instead of a guessed domain.
    """

    raw = clean_text(value)
    if not raw:
        return None
    candidate = raw if "://" in raw else f"http://{raw}"
    try:
        parts = urlsplit(candidate)
    except ValueError:
        return None
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        return None
    if host.startswith("www."):
        host = host[4:]
    if "." not in host or " " in host:
        return None
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    return host


def normalize_website(value: str | None) -> str | None:
    """Return a canonical ``https://host/path`` URL, or ``None``."""

    raw = clean_text(value)
    if not raw:
        return None
    candidate = raw if "://" in raw else f"https://{raw}"
    try:
        parts = urlsplit(candidate)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname.lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if "." not in host:
        return None
    netloc = host
    if parts.port and parts.port not in (80, 443):
        netloc = f"{host}:{parts.port}"
    path = parts.path or "/"
    return urlunsplit((parts.scheme, netloc, path, parts.query, ""))


def normalize_email(value: str | None) -> str | None:
    raw = clean_text(value)
    if not raw:
        return None
    email = raw.lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return None
    return email


def normalize_phone(value: str | None) -> str | None:
    raw = clean_text(value)
    if not raw:
        return None
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 7 or len(digits) > 18:
        return None
    return digits


def normalize_name(value: str | None) -> str | None:
    raw = clean_text(value)
    if not raw:
        return None
    text = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii")
    text = text.lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    tokens = [token for token in text.split() if token]
    while tokens and tokens[-1] in LEGAL_SUFFIXES:
        tokens.pop()
    if not tokens:
        return None
    return " ".join(tokens)


def normalize_country(value: str | None) -> str | None:
    raw = clean_text(value)
    if not raw:
        return None
    text = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
    return text or None


@dataclass(frozen=True)
class Identity:
    type: str
    value: str


def identities_for(data: dict[str, Any]) -> list[Identity]:
    """Build present, normalized identities in precedence order."""

    domain = normalize_domain(data.get("website") or data.get("normalized_domain"))
    email = normalize_email(data.get("email"))
    phone = normalize_phone(data.get("phone"))
    name = normalize_name(data.get("company_name") or data.get("normalized_name"))
    country = normalize_country(data.get("country"))

    result: list[Identity] = []
    if domain:
        result.append(Identity("domain", domain))
    if email:
        result.append(Identity("email", email))
    if phone:
        result.append(Identity("phone", phone))
    if name and country:
        result.append(Identity("name_country", f"{name}|{country}"))
    if name and not country:
        result.append(Identity("name", name))
    return result


def find_duplicate(conn, data: dict[str, Any], workspace_id: str) -> dict[str, Any] | None:
    """Find an existing lead sharing a normalized identity.

    Returns a dict with ``lead_id``, ``identity_type`` and ``identity_value``.
    """

    identities = identities_for(data)
    if not identities:
        return None

    incoming = {identity.type for identity in identities}
    for identity in identities:
        # Name matching is only used when no stronger identifier is present on
        # either side. This prevents two unrelated companies called "Acme"
        # from colliding just because they share a normalized name.
        if identity.type in ("name", "name_country"):
            if incoming & set(STRONG_IDENTITIES):
                continue
            row = conn.execute(
                """
                SELECT li.lead_id
                FROM lead_identities li
                JOIN leads l ON l.id = li.lead_id AND l.workspace_id = li.workspace_id
                WHERE li.workspace_id = ? AND li.identity_type = ? AND li.identity_value = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM lead_identities strong
                      WHERE strong.workspace_id = li.workspace_id
                        AND strong.lead_id = li.lead_id
                        AND strong.identity_type IN ('domain', 'email', 'phone')
                  )
                LIMIT 1
                """,
                (workspace_id, identity.type, identity.value),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT lead_id FROM lead_identities
                WHERE workspace_id = ? AND identity_type = ? AND identity_value = ?
                LIMIT 1
                """,
                (workspace_id, identity.type, identity.value),
            ).fetchone()
        if row:
            return {
                "lead_id": row[0],
                "identity_type": identity.type,
                "identity_value": identity.value,
            }
    return None


def register_identities(conn, lead_id: str, data: dict[str, Any], workspace_id: str) -> None:
    now = utc_now()
    for identity in identities_for(data):
        row = conn.execute(
            """
            SELECT lead_id FROM lead_identities
            WHERE workspace_id = ? AND identity_type = ? AND identity_value = ?
            """,
            (workspace_id, identity.type, identity.value),
        ).fetchone()
        if row and row[0] != lead_id:
            raise DuplicateLead(row[0], identity.type, identity.value)
        conn.execute(
            """
            INSERT OR IGNORE INTO lead_identities
                (workspace_id, identity_type, identity_value, lead_id, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (workspace_id, identity.type, identity.value, lead_id, now),
        )


def refresh_identities(conn, lead_id: str, data: dict[str, Any], workspace_id: str) -> None:
    conn.execute(
        "DELETE FROM lead_identities WHERE workspace_id = ? AND lead_id = ?",
        (workspace_id, lead_id),
    )
    register_identities(conn, lead_id, data, workspace_id)
