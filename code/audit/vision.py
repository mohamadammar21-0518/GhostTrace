from __future__ import annotations

import json
import mimetypes
from datetime import datetime
from pathlib import Path

from llm.base import LLMClient, Message
from llm.cache import ResponseCache

from .engine import EvidenceIndex, Observation, RESOURCE_RE, Subject, digits, norm, parse_time, read_csv
from .llm_stage import llm_propose_and_validate


def _matches_subject(text: str, subject: Subject) -> bool:
    lowered = norm(text)
    compact = digits(text)
    return (
        norm(subject.user_id) in lowered
        or any(value and value in lowered for value in (*subject.emails, *subject.hashes))
        or any(value and len(value) >= 7 and value in compact for value in subject.phones)
    )


def make_evidence_augmenter(
    client: LLMClient,
    pipeline,
    cache: ResponseCache | None,
    evidence_index: EvidenceIndex,
):
    manifest = read_csv(evidence_index.dataset_dir / "evidence_files.csv")
    source_text: dict[str, str] = {}
    for observation in evidence_index.observations:
        source_text.setdefault(observation.evidence_id, "")
        source_text[observation.evidence_id] += "\n" + observation.raw

    def augment(
        subject: Subject,
        observations: list[Observation],
        audit_at: datetime,
        requested_at: datetime,
    ) -> list[Observation]:
        if not client.supports_vision:
            return observations
        extra: list[Observation] = []
        for item in manifest:
            captured_at = parse_time(item["captured_at"])
            if captured_at < requested_at or captured_at > audit_at:
                continue
            path = evidence_index.dataset_dir / item["file_path"]
            if path.suffix.casefold() not in {".png", ".pdf"}:
                continue
            grounded_text = source_text.get(item["file_id"], "")
            if not grounded_text or not _matches_subject(grounded_text, subject):
                continue
            grounded_resources = set(RESOURCE_RE.findall(grounded_text))
            messages = [
                Message(
                    "system",
                    "Extract only records visibly present in this business artifact. Return JSON with shape "
                    "{\"items\":[{\"resource_id\":string,\"identifiers\":[string],\"notes\":string}]}. "
                    "Do not invent resource IDs. Describe whether each record is present, absent, redacted, "
                    "anonymized, active, disabled, blocked, or restore-enabled when the artifact shows it.",
                ),
                Message("user", f"Origin: {item['origin']}\nOCR/extracted context:\n{grounded_text}"),
            ]

            def valid(value) -> bool:
                if not isinstance(value, dict) or not isinstance(value.get("items"), list):
                    return False
                return all(
                    isinstance(record, dict)
                    and isinstance(record.get("resource_id"), str)
                    and isinstance(record.get("identifiers"), list)
                    and all(isinstance(identifier, str) for identifier in record["identifiers"])
                    and isinstance(record.get("notes"), str)
                    for record in value["items"]
                )

            try:
                data = path.read_bytes()
            except OSError:
                continue
            mime_type = mimetypes.guess_type(path.name)[0] or (
                "application/pdf" if path.suffix.casefold() == ".pdf" else "image/png"
            )
            result = llm_propose_and_validate(
                client,
                pipeline,
                cache,
                messages,
                valid,
                lambda: None,
                vision=(data, mime_type),
                stage="evidence_vision",
            )
            if not result:
                continue
            for record in result["items"]:
                resource_id = record["resource_id"]
                if not RESOURCE_RE.fullmatch(resource_id) or resource_id not in grounded_resources:
                    continue
                notes = record["notes"]
                system_id, category = EvidenceIndex._resource_type(
                    resource_id, f"{notes} {item['origin']}"
                )
                state = EvidenceIndex._infer_state(notes, resource_id, item["origin"])
                extra.append(
                    Observation(
                        item["file_id"], captured_at, system_id, resource_id,
                        category, state, notes,
                    )
                )
        return EvidenceIndex._latest([*observations, *extra])

    return augment
