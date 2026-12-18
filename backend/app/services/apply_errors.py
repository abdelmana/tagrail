"""Classify AWS tagging failures into actionable causes (pure, no I/O)."""
from __future__ import annotations

import re

_MISSING_ACTION = re.compile(r"not authorized to perform:?\s*([a-z0-9-]+:[A-Za-z0-9*]+)", re.I)
# Checked first: a credentials / SSO / network failure is about the connection to the account, never about the resource.
_RULES: tuple[tuple[str, re.Pattern], ...] = (
    ("ReadOnly", re.compile(r"ReadOnlyAccount:")),  # write disabled on the account in Tagrail: no AWS call was made
    ("AssumeRole", re.compile(r"ExpiredToken|InvalidClientTokenId|UnrecognizedClient|security token included in the request|"
                              r"sts:AssumeRole|AssumeRole operation|Error when retrieving credentials|Unable to locate credentials|"
                              r"NoCredentials|SSO session|SSOToken|UnauthorizedSSOTokenError|Token has expired|refresh failed|"
                              r"RequestExpired|SignatureDoesNotMatch|AuthFailure|The AWS account of this resource is no longer", re.I)),
    ("Network", re.compile(r"EndpointConnectionError|Could not connect to the endpoint|ConnectTimeout|Connect timeout|"
                           r"ReadTimeout|Read timeout|ConnectionClosedError|Connection reset|Connection refused|"
                           r"ProxyConnectionError|SSLError|certificate verify failed|Max retries exceeded|"
                           r"Temporary failure in name resolution|Name or service not known", re.I)),
    ("AccessDenied", re.compile(r"AccessDenied|not authorized|UnauthorizedOperation|Forbidden", re.I)),
    ("NotFound", re.compile(r"NotFound|not found|does not exist|Cannot find|Unknown user|is not a valid file share|"
                            r"Editor id '[^']+' is not valid|No such", re.I)),
    ("Unsupported", re.compile(r"Invalid input resource arn|Invalid ARN specified|Unrecognized service or resource type|"
                               r"ManagedRuleException|Tag related operations on the managed|does not support tagging", re.I)),
    ("InvalidState", re.compile(r"DELETE_FAILED|CREATE_FAILED|ROLLBACK_|pending deletion|InvalidState|"
                                r"Rebuild or Terminate", re.I)),
    ("Throttling", re.compile(r"Throttl|Rate exceeded|TooManyRequests|SlowDown", re.I)),
)

CONNECTION_CAUSES = frozenset({"AssumeRole", "Network"})
# Account-wide refusals: the proposal stays open and the resource is never waived.
ACCOUNT_CAUSES = CONNECTION_CAUSES | {"ReadOnly"}


def is_connection(message: str) -> bool:
    return classify(message)["cause"] in CONNECTION_CAUSES


def classify(message: str) -> dict:
    """{cause, action}: action = the IAM action AWS reports as missing (AccessDenied only)."""
    msg = message or ""
    cause = next((name for name, rx in _RULES if rx.search(msg)), "Other")
    m = _MISSING_ACTION.search(msg) if cause == "AccessDenied" else None
    resource_policy = cause == "AccessDenied" and "resource-based policy" in msg
    return {"cause": cause, "action": m.group(1) if m else None, "resource_policy": resource_policy}


_PRINCIPAL = re.compile(r"User: (arn:aws[a-z-]*:(?:sts|iam)::\d{12}:\S+?) is not authorized")
_ASSUMED = re.compile(r"^arn:(aws[a-z-]*):sts::(\d{12}):assumed-role/([^/]+)/")
_POLICY_ARN = re.compile(r"policy:\s*(arn:aws[a-z-]*:(?:organizations|iam)::[^\s,;]+?)\.?(?:\s|$)")
_POLICIES = (("resource", "resource-based policy"), ("scp", "service control policy"),
             ("boundary", "permissions boundary"), ("session", "session policy"), ("identity", "identity-based policy"))
RETRYABLE_CAUSES = frozenset({"AccessDenied", "InvalidState", "Throttling", "Other", "Unexpected"}) | ACCOUNT_CAUSES


def details(message: str) -> dict:
    """{policy, principal, policy_arn} of an AccessDenied: which policy refused, for whom (IAM role ARN, not the session)."""
    msg = (message or "")[:4000]
    policy = next((name for name, text in _POLICIES if text in msg), None)
    principal = None
    if m := _PRINCIPAL.search(msg):
        principal = m.group(1)
        if a := _ASSUMED.match(principal):
            principal = f"arn:{a.group(1)}:iam::{a.group(2)}:role/{a.group(3)}"
    m = _POLICY_ARN.search(msg) if policy in ("scp", "boundary", "session") else None
    return {"policy": policy, "principal": principal, "policy_arn": m.group(1) if m else None}
