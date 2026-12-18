"""Masking applied to every piece of data before it reaches the LLM."""
from __future__ import annotations

import re

MASK = "[masked]"

_SECRET_KEY = re.compile(r"pass(word|wd)?|secret|token|api[-_]?key|private[-_]?key|credential|auth|signature|session", re.I)
_SECRET_VALUES = [
    re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"),                               # AWS access key id
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"),  # JWT
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(password|pwd|secret|token)\s*[=:]\s*\S+"),
    re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@"),              # credentials in URL
    re.compile(r"\b(ghp|gho|github_pat|xox[abprs]|sk|rk)_[A-Za-z0-9_]{16,}"),   # common API tokens
]
_HIGH_ENTROPY = re.compile(r"(?<![A-Za-z0-9/+=])(?=[A-Za-z0-9/+]*[A-Z])(?=[A-Za-z0-9/+]*[a-z])(?=[A-Za-z0-9/+]*\d)[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+=])")
_LONG_HEX = re.compile(r"(?<![A-Za-z0-9])[a-fA-F0-9]{32,}(?![A-Za-z0-9])")
_ACCOUNT_IN_ARN = re.compile(r"(arn:aws[a-z-]*:[a-z0-9-]*:[a-z0-9-]*:)(\d{8})(\d{4})")
_ACCOUNT_ID = re.compile(r"(?<!\d)\d{8}(\d{4})(?!\d)")


def is_secret_key(key: str) -> bool:
    return bool(_SECRET_KEY.search(key or ""))


def secrets(text: str) -> str:
    """Remove secret-looking substrings only: AWS error messages keep their ARNs (principal, SCP of the fix snippets)."""
    if not text:
        return text
    for rx in _SECRET_VALUES:
        text = rx.sub(MASK, text)
    return _LONG_HEX.sub(MASK, _HIGH_ENTROPY.sub(MASK, text))


def scrub(text: str) -> str:
    """Remove secret-looking substrings and AWS account numbers from free text."""
    if not text:
        return text
    text = secrets(text)
    text = _ACCOUNT_IN_ARN.sub(lambda m: f"{m.group(1)}****{m.group(3)}", text)
    return _ACCOUNT_ID.sub(lambda m: f"****{m.group(1)}", text)


def fence(text: str) -> str:
    """Untrusted data placed between <data> tags must not be able to close the fence."""
    return (text or "").replace("<", "‹").replace(">", "›")


def tag_value(key: str, value: str | None, sensitive: set[str]) -> str | None:
    if value is None:
        return None
    if key.lower() in sensitive or is_secret_key(key):
        return MASK
    return scrub(str(value))[:256]


def tags(raw: dict, sensitive: set[str], ignored_prefixes: tuple[str, ...] = ()) -> dict:
    """Tags safe for the LLM: sensitive / secret-like values masked, AWS-internal keys optional."""
    out = {}
    for k, v in (raw or {}).items():
        if ignored_prefixes and k.startswith(ignored_prefixes) and k != "aws:cloudformation:stack-name":
            continue
        out[k] = tag_value(k, v, sensitive)
    return out


def arn(value: str | None) -> str | None:
    """Mask the AWS account number inside an ARN (arn:aws:iam::****1234:role/x)."""
    if not value:
        return value
    return _ACCOUNT_IN_ARN.sub(lambda m: f"{m.group(1)}****{m.group(3)}", value)


def account_id(value: str | None) -> str | None:
    return f"****{value[-4:]}" if value and len(value) >= 4 else value


def text(value: str | None) -> str | None:
    """Free text that may contain ARNs / account ids / secrets (actors, CloudTrail principals)."""
    return scrub(value) if value else value
