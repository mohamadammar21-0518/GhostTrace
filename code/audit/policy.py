"""Authoritative deterministic policy mapping."""

from .engine import Observation


def required_action(item: Observation) -> str | None:
    if item.category in {
        "USER_PROFILE", "SECONDARY_IDENTIFIER", "SEARCH_INDEX_ENTRY", "CACHE_ENTRY",
        "SUPPORT_ATTACHMENT", "USER_EXPORT", "MARKETING_PROFILE",
    }:
        return None if item.state == "ABSENT" else "DELETE"
    if item.category in {"SUPPORT_MESSAGE", "EMAIL_DELIVERY_LOG", "ACCOUNT_TOMBSTONE"}:
        return None if item.state == "REDACTED" else "REDACT"
    if item.category in {"ANALYTICS_PROFILE", "PRODUCT_TELEMETRY"}:
        return None if item.state == "ANONYMIZED" else "ANONYMIZE"
    if item.category == "DATA_FLOW":
        return None if item.state == "DISABLED" else "DISABLE"
    if item.category == "BACKUP_ARCHIVE":
        return None if item.state == "BLOCKED" else "BLOCK"
    return None
