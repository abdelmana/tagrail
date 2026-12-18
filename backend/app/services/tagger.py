"""Apply / remove tags on AWS through the Resource Groups Tagging API (universal, ARN-based)."""
from __future__ import annotations

import boto3

from ..models.account import Account
from .aws_service import aws_client
from .rules_engine import AWS_MAX_TAGS, AWS_MAX_VALUE_LEN, validate_tag_key


class TagError(Exception):
    pass


def read_only_error(account: Account | None) -> str | None:
    """Message (cause ReadOnlyAccount) when Tagrail must not write on this account, else None."""
    if account is not None and not account.write_enabled:
        return f"ReadOnlyAccount: account '{account.name}' is read-only in Tagrail; tag writes are disabled."
    return None


def _rgta(session: boto3.Session, account: Account | None, region: str):
    return aws_client(session, account, "resourcegroupstaggingapi", region or session.region_name or "us-east-1")


def get_current_tags(session: boto3.Session, account: Account | None, region: str, arn: str) -> dict[str, str]:
    resp = _rgta(session, account, region).get_resources(ResourceARNList=[arn])
    for item in resp.get("ResourceTagMappingList", []):
        if item.get("ResourceARN") == arn:
            return {t["Key"]: t["Value"] for t in item.get("Tags", [])}
    return {}


def _check_failed(resp: dict, arn: str) -> None:
    failed = resp.get("FailedResourcesMap") or {}
    if failed:
        info = failed.get(arn) or next(iter(failed.values()))
        raise TagError(f"{info.get('ErrorCode', 'Error')}: {info.get('ErrorMessage', '')}".strip())


def apply(
    session: boto3.Session,
    account: Account | None,
    region: str,
    arn: str,
    set_tags: dict[str, str],
    remove_keys: list[str],
    current: dict[str, str] | None = None,
) -> None:
    if account is None:
        raise TagError("No AWS account configured for this resource: nothing written.")
    if msg := read_only_error(account):
        raise TagError(msg)
    for k, v in set_tags.items():
        if not validate_tag_key(k):
            raise TagError(f"Invalid tag key '{k}'.")
        if v is None or len(v) > AWS_MAX_VALUE_LEN:
            raise TagError(f"Invalid value for '{k}'.")
    if current is not None:
        final_count = len({**{k: v for k, v in current.items() if k not in remove_keys}, **set_tags})
        if final_count > AWS_MAX_TAGS + sum(1 for k in current if k.startswith("aws:")):
            raise TagError(f"AWS limit of {AWS_MAX_TAGS} tags per resource would be exceeded.")
    client = _rgta(session, account, region)
    if set_tags:
        _check_failed(client.tag_resources(ResourceARNList=[arn], Tags=set_tags), arn)
    keys = [k for k in remove_keys if validate_tag_key(k)]
    if keys:
        _check_failed(client.untag_resources(ResourceARNList=[arn], TagKeys=keys), arn)
