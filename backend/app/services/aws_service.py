"""services/aws_service.py — Authenticated boto3 sessions and clients per AWS account."""
from __future__ import annotations

import os
import threading

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, NoCredentialsError, ProfileNotFound

from ..core.security import decrypt_secret
from ..models.account import Account

# The user-agent suffix lets CloudTrail attribution recognise Tagrail's own changes.
TAGRAIL_UA = "tagrail/1.0"
_CLIENT_CONFIG = Config(
    user_agent_extra=TAGRAIL_UA,
    retries={"max_attempts": 8, "mode": "adaptive"},
    connect_timeout=10,
    read_timeout=60,
    max_pool_connections=20,
)
# boto3 Sessions are not thread-safe; clients are. Scans and bulk applies create clients from shared sessions.
_CLIENT_LOCK = threading.Lock()


def aws_client(session: boto3.Session, account: Account | None, service: str, region: str | None = None):
    """Create a boto3 client honouring the account's TLS setting (never disables TLS globally)."""
    # None lets botocore use AWS_CA_BUNDLE / ca_bundle (corporate TLS-inspecting proxies).
    verify = None if account is None or account.ssl_verify else False
    with _CLIENT_LOCK:
        return session.client(
            service,
            region_name=region or session.region_name,
            verify=verify,
            config=_CLIENT_CONFIG,
        )


def build_session(account: Account) -> boto3.Session:
    """
    Build a boto3 session from an Account ORM object.
    Decrypts the secret_access_key if present.
    """
    region = account.region or "us-east-1"

    if account.type == "local_profile":
        profile = account.profile_name
        if not profile:
            raise ValueError("profile_name is required for type 'local_profile'.")
        try:
            return boto3.Session(profile_name=profile, region_name=region)
        except ProfileNotFound:
            raise ValueError(f"AWS profile '{profile}' not found in ~/.aws/credentials.")

    if account.type == "access_key":
        key    = account.access_key_id
        secret = decrypt_secret(account.secret_access_key_enc) if account.secret_access_key_enc else None
        if not key or not secret:
            raise ValueError("access_key_id and secret_access_key are required.")
        return boto3.Session(aws_access_key_id=key, aws_secret_access_key=secret, region_name=region)

    if account.type == "assume_role":
        role_arn = account.role_arn
        if not role_arn:
            raise ValueError("role_arn is required for type 'assume_role'.")

        # Build the source session for STS AssumeRole
        if account.source_type == "access_key":
            # Explicit static credentials as source
            key    = account.access_key_id
            secret = decrypt_secret(account.secret_access_key_enc) if account.secret_access_key_enc else None
            if not key or not secret:
                raise ValueError("access_key_id and secret_access_key are required as source.")
            source = boto3.Session(aws_access_key_id=key, aws_secret_access_key=secret, region_name=region)
        else:
            # source_type == "local_profile" → build a clean source session.
            #
            # Problem: Cloud Custodian sets AWS_ACCESS_KEY_ID/SECRET/SESSION_TOKEN in the
            # process env after each policy run. If we just do boto3.Session() here, botocore
            # will pick up those stale assumed-role credentials and try to AssumeRole from
            # an already-assumed role → "self-assume" error.
            #
            # Fix: temporarily pop the static AWS credential env vars so that botocore
            # falls through to the IRSA web-identity provider (token file on disk).
            # We restore them afterwards so nothing else in the process is affected.
            _AWS_CRED_KEYS = [
                "AWS_ACCESS_KEY_ID",
                "AWS_SECRET_ACCESS_KEY",
                "AWS_SESSION_TOKEN",
                "AWS_SECURITY_TOKEN",
            ]
            _saved: dict[str, str] = {}
            for _k in _AWS_CRED_KEYS:
                _v = os.environ.pop(_k, None)
                if _v is not None:
                    _saved[_k] = _v
            try:
                source = boto3.Session(region_name=region)
                # Force credential resolution now (while env vars are cleared)
                source.get_credentials()
            finally:
                # Restore whatever was there before
                os.environ.update(_saved)

        sts_kwargs: dict = {} if account.ssl_verify else {"verify": False}
        sts = source.client("sts", **sts_kwargs)

        assume_kwargs: dict = {
            "RoleArn":         role_arn,
            "RoleSessionName": account.session_name or "tagrail",
        }
        if account.external_id:
            assume_kwargs["ExternalId"] = account.external_id

        try:
            creds = sts.assume_role(**assume_kwargs)["Credentials"]
        except ClientError as e:
            raise ValueError(f"AssumeRole failed: {e.response['Error']['Message']}")

        return boto3.Session(
            aws_access_key_id=creds["AccessKeyId"],
            aws_secret_access_key=creds["SecretAccessKey"],
            aws_session_token=creds["SessionToken"],
            region_name=region,
        )

    raise ValueError(f"Unknown account type: {account.type}")


# ─── Session cache ────────────────────────────────────────────────────────────
#
# build_session() is expensive for assume_role accounts: every call performs an
# STS AssumeRole round-trip (network + TLS, slow behind corporate proxies). The
# UI calls it once per "apply tags" click, which is why tagging felt ~10s slow.
#
# get_cached_session() memoises the boto3.Session per account and reuses it
# until it is about to expire. Thread-safe (apply-tags can run in parallel).

import threading
import time as _time

_SESSION_CACHE: dict[str, tuple[boto3.Session, float, str]] = {}  # id -> (session, expiry_epoch, fingerprint)
_SESSION_LOCK = threading.Lock()

# Assumed-role credentials last 1h by default; refresh a bit early. Static
# profiles/keys don't expire but we still re-validate periodically.
_ASSUME_ROLE_TTL = 45 * 60     # 45 min
_STATIC_TTL = 30 * 60          # 30 min


def _account_fingerprint(account: Account) -> str:
    """Cache key invalidation: if any auth-relevant field changes, rebuild."""
    return "|".join(str(x) for x in (
        account.type, account.region, account.profile_name, account.role_arn,
        account.source_type, account.access_key_id, account.external_id,
        account.session_name, account.ssl_verify,
    ))


def get_cached_session(account: Account) -> boto3.Session:
    """
    Return a cached boto3.Session for the account, building (and caching) a new
    one only when missing, expired, or when the account config changed.
    """
    key = str(account.id)
    fp = _account_fingerprint(account)
    now = _time.time()

    with _SESSION_LOCK:
        cached = _SESSION_CACHE.get(key)
        if cached:
            session, expiry, old_fp = cached
            if old_fp == fp and now < expiry:
                return session

    # Build outside the lock (STS AssumeRole can be slow) so we don't block
    # other accounts; a brief duplicate build under contention is acceptable.
    session = build_session(account)
    ttl = _ASSUME_ROLE_TTL if account.type == "assume_role" else _STATIC_TTL

    with _SESSION_LOCK:
        _SESSION_CACHE[key] = (session, now + ttl, fp)
    return session


def invalidate_session_cache(account_id: str | None = None) -> None:
    """Drop one (or all) cached sessions, e.g. after editing an account."""
    with _SESSION_LOCK:
        if account_id is None:
            _SESSION_CACHE.clear()
        else:
            _SESSION_CACHE.pop(str(account_id), None)


def test_connection(account: Account) -> dict:
    """
    Verify credentials by calling STS GetCallerIdentity.
    Returns identity dict or raises ValueError / ClientError.
    """
    session  = build_session(account)
    identity = aws_client(session, account, "sts").get_caller_identity()
    return {
        "account_id": identity["Account"],
        "arn":        identity["Arn"],
        "user_id":    identity["UserId"],
        "region":     session.region_name,
    }
