from __future__ import annotations

from llm.base import LLMClient, Message
from llm.cache import ResponseCache

from .engine import DeletionAuditEngine, norm
from .llm_stage import llm_propose_and_validate


def intent_messages(text: str):
    return [Message("system",
        "Classify whether the request authorizes permanent deletion of the account or personal data. "
        "Access, correction, export, password reset, marketing opt-out, temporary deactivation, "
        "or removal of one field or attachment alone does not authorize account deletion. "
        'Return only JSON: {"authorizes_deletion": boolean}.'), Message("user", text)]


def valid_intent(value):
    return isinstance(value, dict) and set(value) == {"authorizes_deletion"} and type(value["authorizes_deletion"]) is bool


def explicit_deletion_intent(text: str) -> bool | None:
    value = norm(text)
    matched_negative = [phrase for phrase in DeletionAuditEngine.NON_DELETION if phrase in value]
    positive_context = value
    for phrase in matched_negative:
        positive_context = positive_context.replace(phrase, " ")
    negative = bool(matched_negative)
    positive = any(phrase in positive_context for phrase in DeletionAuditEngine.DELETION)
    if negative and positive:
        return None
    if negative:
        return False
    if positive:
        return True
    return None


def make_intent_augmenter(client: LLMClient, pipeline, cache: ResponseCache | None):
    def augment(text: str, rule_result: bool) -> bool:
        explicit = explicit_deletion_intent(text)
        if explicit is not None:
            return explicit
        messages = intent_messages(text)
        result = llm_propose_and_validate(
            client,
            pipeline,
            cache,
            messages,
            valid_intent,
            lambda: {"authorizes_deletion": rule_result},
            stage="intent",
        )
        return bool(result["authorizes_deletion"])

    return augment
