"""
core/idp.py — Identity Provider connectors.

Supports:
  - OIDC (Okta, Azure AD, Keycloak, Google, any compliant server), authorization code + PKCE + nonce
  - LDAP / Active Directory (ldap3)

The auth router calls these functions after verifying the IdP response,
then issues a local JWT.
"""
from __future__ import annotations

import base64
import hashlib
import logging
from typing import Optional
from urllib.parse import urlencode

import httpx

log = logging.getLogger(__name__)


# ─── Group → role mapping ────────────────────────────────────────────────

def _group_names(group: str, dn: bool) -> set[str]:
    """A group matches by its full value or, for an LDAP DN (``CN=x,OU=…``), by its first RDN value. Case-insensitive."""
    g = group.strip()
    names = {g.casefold()}
    first = g.split(",", 1)[0]
    if dn and "=" in first:
        names.add(first.split("=", 1)[1].strip().casefold())
    return names


def map_groups_to_role(groups: list[str], admin_group: str | None, operator_group: str | None,
                       auditor_group: str | None, default_role: str = "viewer", dn: bool = False) -> str:
    """Exact (case-insensitive) group match; empty configured groups never match. Never yields super_admin."""
    names: set[str] = set()
    for g in groups:
        names |= _group_names(str(g), dn)
    for role, wanted in (("admin", admin_group), ("operator", operator_group), ("auditor", auditor_group)):
        if wanted and wanted.strip() and wanted.strip().casefold() in names:
            return role
    return default_role


# ─── OIDC ────────────────────────────────────────────────────────────────

def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


class OIDCClient:
    """
    OIDC client built from the effective config (DB first, env fallback).

    Flow:
      1. Frontend redirects user to `authorization_url`
      2. IdP redirects back to `redirect_uri?code=xxx&state=yyy`
      3. Backend calls `exchange_code(code, verifier)` → gets id_token + access_token
      4. Backend calls `get_userinfo(access_token)` → gets email, name, sub
    """

    def __init__(
        self,
        issuer: str | None,
        client_id: str | None,
        client_secret: str | None,
        scopes: str | None,
        redirect_uri: str | None,
    ) -> None:
        self.issuer        = issuer
        self.client_id     = client_id
        self.client_secret = client_secret
        self.scopes        = scopes or "openid email profile"
        self.redirect_uri  = redirect_uri
        self._discovery: dict = {}

    async def _discover(self) -> dict:
        if self._discovery:
            return self._discovery
        if not self.issuer:
            raise RuntimeError("OIDC issuer is not configured.")
        url = self.issuer.rstrip("/") + "/.well-known/openid-configuration"
        async with httpx.AsyncClient(verify=True) as client:
            resp = await client.get(url, timeout=10)
            resp.raise_for_status()
            self._discovery = resp.json()
        return self._discovery

    async def authorization_url(self, state: str, nonce: str, code_verifier: str) -> str:
        doc = await self._discover()
        params = {
            "response_type":         "code",
            "client_id":             self.client_id,
            "redirect_uri":          self.redirect_uri,
            "scope":                 self.scopes,
            "state":                 state,
            "nonce":                 nonce,
            "code_challenge":        pkce_challenge(code_verifier),
            "code_challenge_method": "S256",
        }
        return f"{doc['authorization_endpoint']}?{urlencode(params)}"

    async def exchange_code(self, code: str, code_verifier: str) -> dict:
        doc = await self._discover()
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                doc["token_endpoint"],
                data={
                    "grant_type":    "authorization_code",
                    "code":          code,
                    "redirect_uri":  self.redirect_uri,
                    "client_id":     self.client_id,
                    "client_secret": self.client_secret,
                    "code_verifier": code_verifier,
                },
                timeout=15,
            )
            resp.raise_for_status()
            return resp.json()

    async def get_userinfo(self, access_token: str) -> dict:
        doc = await self._discover()
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                doc["userinfo_endpoint"],
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=10,
            )
            resp.raise_for_status()
            return resp.json()


def check_id_token(id_token: str | None, issuer: str, client_id: str, nonce: str) -> dict:
    """
    Check the id_token claims (iss, aud, nonce). The token comes straight from the token endpoint over TLS,
    so the signature check is optional per OIDC Core §3.1.3.7; the claims still bind it to this login.
    """
    from jose import jwt

    if not id_token:
        raise ValueError("missing id_token")
    claims = jwt.get_unverified_claims(id_token)
    if str(claims.get("iss", "")).rstrip("/") != issuer.rstrip("/"):
        raise ValueError("id_token issuer mismatch")
    aud = claims.get("aud")
    if client_id not in (aud if isinstance(aud, list) else [aud]):
        raise ValueError("id_token audience mismatch")
    if claims.get("nonce") != nonce:
        raise ValueError("id_token nonce mismatch")
    return claims


# ─── LDAP ────────────────────────────────────────────────────────────────

def ldap_authenticate_with_config(
    username: str,
    password: str,
    ldap_url: str,
    bind_dn: str | None,
    bind_password: str | None,
    base_dn: str,
    user_filter: str,
    admin_group: str,
    operator_group: str,
    auditor_group: str,
) -> Optional[dict]:
    """Bind to LDAP with the user's credentials; return a user dict or None on failure."""
    # An empty password makes most directories accept an unauthenticated bind: refuse it up front.
    if not username or not username.strip() or not password:
        return None
    try:
        import ldap3
        from ldap3.utils.conv import escape_filter_chars
    except ImportError:
        log.error("ldap3 not installed. Run: pip install ldap3")
        return None

    server = ldap3.Server(ldap_url, get_info=ldap3.ALL)

    # Step 1: bind with the service account to find the user DN
    try:
        conn = ldap3.Connection(
            server,
            user=bind_dn,
            password=bind_password,
            auto_bind=True,
        )
    except ldap3.core.exceptions.LDAPException as e:
        log.error("LDAP service bind failed: %s", e)
        return None

    conn.search(
        search_base=base_dn,
        search_filter=user_filter.format(username=escape_filter_chars(username)),
        attributes=["cn", "mail", "memberOf"],
    )
    if len(conn.entries) != 1:
        return None

    user_entry = conn.entries[0]
    user_dn    = user_entry.entry_dn

    # Step 2: re-bind as the user to verify their password
    try:
        user_conn = ldap3.Connection(server, user=user_dn, password=password, auto_bind=True)
        user_conn.unbind()
    except ldap3.core.exceptions.LDAPException:
        return None

    email     = str(user_entry.mail)      if hasattr(user_entry, "mail")     else f"{username}@ldap"
    full_name = str(user_entry.cn)        if hasattr(user_entry, "cn")       else username
    groups    = list(user_entry.memberOf) if hasattr(user_entry, "memberOf") else []

    return {
        "email":     email,
        "full_name": full_name,
        "username":  username,
        "role":      map_groups_to_role(groups, admin_group, operator_group, auditor_group, dn=True),
        "groups":    groups,
        "dn":        user_dn,
    }
