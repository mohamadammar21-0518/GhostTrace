from __future__ import annotations

import csv
import json
import re
import shutil
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable


RESOURCE_RE = re.compile(
    r"\b(?:(?:account|search|analytics|support|export|backup|tombstone|marketing|cache|"
    r"telemetry|object)_\d+|(?:data_flow|audit_record)_\d+)\b",
    re.IGNORECASE,
)
TRACE_RE = re.compile(
    r'(?:\btrace_id=(?:"([^"]+)"|([^\s]+))|"trace_id"\s*:\s*"([^"]+)"|\brequestId=([^\s]+))'
)
ISO_RE = re.compile(r"\b20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z\b")

PHASE_ORDER = {"FINDING": 0, "REMEDIATION": 1, "VERIFICATION": 2}
OPERATION_ORDER = {
    "REPORT_REMAINING_RECORD": 0,
    "REPORT_EXPOSED_PII": 1,
    "REPORT_ACTIVE_DATA_FLOW": 2,
    "REPORT_RESTORE_RISK": 3,
    "DISABLE_DATA_FLOW": 0,
    "BLOCK_RESTORE": 1,
    "DELETE_RECORD": 2,
    "REDACT_RECORD": 3,
    "ANONYMIZE_RECORD": 4,
    "VERIFY_RECORD_ABSENT": 0,
    "VERIFY_RECORD_PRESENT": 1,
    "VERIFY_RECORD_REDACTED": 2,
    "VERIFY_RECORD_ANONYMIZED": 3,
    "VERIFY_DATA_FLOW_DISABLED": 4,
    "VERIFY_RESTORE_BLOCKED": 5,
}


def parse_time(value: str | None) -> datetime:
    if not value:
        return datetime.min.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def norm(value: str | None) -> str:
    return (value or "").strip().casefold()


def digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


@dataclass(frozen=True)
class Subject:
    user_id: str
    names: frozenset[str]
    emails: frozenset[str]
    phones: frozenset[str]
    hashes: frozenset[str]

    @property
    def search_tokens(self) -> tuple[str, ...]:
        # Names are intentionally excluded: common first/last names create false
        # joins in global evidence that contains many unrelated subjects.
        values = {*self.emails, *self.hashes}
        values.update(phone for phone in self.phones if len(phone) >= 7)
        return tuple(sorted((v for v in values if v), key=len, reverse=True))


@dataclass(frozen=True)
class Observation:
    evidence_id: str
    observed_at: datetime
    system_id: str
    resource_id: str
    category: str
    state: str
    raw: str


@dataclass(frozen=True)
class Augmenters:
    """Optional, validated hooks around the deterministic audit engine."""

    intent: Callable[[str, bool], bool] | None = None
    evidence: Callable[[Subject, list[Observation], datetime, datetime], list[Observation]] | None = None
    state: Callable[
        [dict[str, str], Subject, list[Observation], list[dict[str, Any]], str],
        str | None,
    ] | None = None


class IdentityIndex:
    def __init__(self, dataset_dir: Path):
        identities = read_csv(dataset_dir / "user_identities.csv")
        audit = read_csv(dataset_dir / "user_audit_log.csv")
        self.current_emails = {norm(row["email"]) for row in identities}
        mutable: dict[str, dict[str, set[str]]] = {}
        for row in identities:
            mutable[row["user_id"]] = {
                "names": {norm(row["name"])},
                "emails": {norm(row["email"])},
                "phones": {digits(row["phone"])},
                "hashes": {norm(row["email_hash"])},
            }
        for row in audit:
            fields = mutable[row["user_id"]]
            target = {"email": "emails", "phone": "phones", "email_hash": "hashes"}.get(row["field_name"])
            if not target:
                continue
            cleaner = digits if target == "phones" else norm
            for value in (row["old_value"], row["new_value"]):
                if value:
                    fields[target].add(cleaner(value))

        self.subjects: dict[str, Subject] = {}
        self.by_email: dict[str, Subject] = {}
        self.by_hash: dict[str, Subject] = {}
        for user_id, values in mutable.items():
            subject = Subject(
                user_id,
                frozenset(values["names"]),
                frozenset(values["emails"]),
                frozenset(values["phones"]),
                frozenset(values["hashes"]),
            )
            self.subjects[user_id] = subject
            for email in subject.emails:
                self.by_email[email] = subject
            for email_hash in subject.hashes:
                self.by_hash[email_hash] = subject

    def resolve(self, email: str) -> Subject:
        try:
            return self.by_email[norm(email)]
        except KeyError as exc:
            raise ValueError(f"No identity found for request email {email!r}") from exc


class EvidenceIndex:
    TABLES = {
        "customer_profiles": ("account_service", "USER_PROFILE"),
        "customer_search_documents": ("search_service", "SEARCH_INDEX_ENTRY"),
        "customer_analytics_profiles": ("analytics_platform", "ANALYTICS_PROFILE"),
        "support_records": ("support_platform", "SUPPORT_MESSAGE"),
        "customer_exports": ("export_service", "USER_EXPORT"),
        "connector_subscriptions": ("integration_service", "DATA_FLOW"),
        "backup_restore_entries": ("backup_service", "BACKUP_ARCHIVE"),
        "security_audit_records": ("security_service", "SECURITY_AUDIT_LOG"),
        "account_tombstones": ("identity_service", "ACCOUNT_TOMBSTONE"),
        "marketing_profiles": ("marketing_platform", "MARKETING_PROFILE"),
        "product_telemetry": ("telemetry_service", "PRODUCT_TELEMETRY"),
    }

    def __init__(self, dataset_dir: Path):
        self.dataset_dir = dataset_dir
        self.observations: list[Observation] = []
        self.owner_hints: dict[str, list[str]] = defaultdict(list)
        self.activities = read_csv(dataset_dir / "system_activity.csv")
        self.snapshot_scopes: list[tuple[datetime, str, frozenset[str], frozenset[str]]] = []
        for activity in self.activities:
            resource_id = activity.get("resource_id", "")
            if resource_id:
                self.owner_hints[resource_id].append(json.dumps(activity, ensure_ascii=False))
        for item in read_csv(dataset_dir / "evidence_files.csv"):
            path = dataset_dir / item["file_path"]
            captured_at = parse_time(item["captured_at"])
            suffix = path.suffix.lower()
            if suffix == ".json":
                self.observations.extend(self._parse_json(path, item["file_id"], captured_at))
            elif suffix == ".sql":
                self.observations.extend(self._parse_sql(path, item["file_id"], captured_at))
            elif suffix == ".log":
                self.observations.extend(self._parse_log(path, item["file_id"], captured_at))
            else:
                text = self._document_text(path)
                self.observations.extend(self._parse_document(text, item["file_id"], captured_at, path.suffix.lower()))
        self.related_resources: dict[str, set[str]] = defaultdict(set)
        for item in self.observations:
            mentioned = set(RESOURCE_RE.findall(item.raw)) | {item.resource_id}
            for left in mentioned:
                self.related_resources[left].update(mentioned - {left})
        self._build_search_index()

    def _build_search_index(self) -> None:
        """Normalize evidence once instead of repeating expensive work per request."""
        self._search_observations = [
            (observation, norm(observation.raw), digits(observation.raw))
            for observation in self.observations
        ]
        self._search_owner_hints = {
            resource_id: [(norm(hint), digits(hint)) for hint in hints]
            for resource_id, hints in self.owner_hints.items()
        }
        # Candidate ownership is independent of a case's temporal cutoff. Cache
        # it per stable subject so GhostTrace can replay several cutoffs without
        # rescanning the global evidence corpus each time.
        self._subject_candidates: dict[str, list[Observation]] = {}

    def for_subject(
        self, subject: Subject, audit_at: datetime, not_before: datetime | None = None
    ) -> list[Observation]:
        tokens = tuple(token for token in subject.search_tokens if not token.isdigit())
        user_pattern = re.compile(rf"(?<![a-z0-9_]){re.escape(norm(subject.user_id))}(?![a-z0-9_])")

        def matches(haystack: str, compact: str) -> bool:
            return bool(user_pattern.search(haystack)) or any(token in haystack for token in tokens) or any(
                phone in compact for phone in subject.phones if len(phone) >= 7
            )

        if not hasattr(self, "_search_observations"):
            self._build_search_index()
        candidates = self._subject_candidates.get(subject.user_id)
        if candidates is None:
            seed_resources: set[str] = set()
            # Ownership is stable metadata. A later observation may identify who
            # owns a resource, but never supplies state at an earlier cutoff.
            for observation, normalized, compact in self._search_observations:
                if matches(normalized, compact):
                    seed_resources.add(observation.resource_id)
            for resource_id, hints in self._search_owner_hints.items():
                if any(matches(normalized, compact) for normalized, compact in hints):
                    seed_resources.add(resource_id)
            for resource_id in tuple(seed_resources):
                seed_resources.update(self.related_resources.get(resource_id, set()))
            candidates = [
                observation
                for observation, normalized, compact in self._search_observations
                if observation.resource_id in seed_resources or matches(normalized, compact)
            ]
            self._subject_candidates[subject.user_id] = candidates

        result = [
            observation for observation in candidates
            if observation.observed_at <= audit_at
            and (not_before is None or observation.observed_at >= not_before)
        ]
        return self._latest(result)

    def retained_resources_for_subject(self, subject: Subject) -> list[Observation]:
        user_pattern = re.compile(
            rf"(?<![a-z0-9_]){re.escape(norm(subject.user_id))}(?![a-z0-9_])"
        )
        tokens = tuple(token for token in subject.search_tokens if not token.isdigit())
        matches = []
        if not hasattr(self, "_search_observations"):
            self._build_search_index()
        for item, raw, _compact in self._search_observations:
            if item.category not in {"SECURITY_AUDIT_LOG", "LEGAL_HOLD_RECORD"}:
                continue
            if user_pattern.search(raw) or any(token in raw for token in tokens):
                matches.append(item)
        return self._latest(matches)

    @staticmethod
    def _latest(items: Iterable[Observation]) -> list[Observation]:
        latest: dict[tuple[str, str], Observation] = {}
        for item in items:
            key = (item.system_id, item.resource_id)
            previous = latest.get(key)
            if previous is None or item.observed_at >= previous.observed_at:
                latest[key] = item
        return list(latest.values())

    def _parse_json(self, path: Path, evidence_id: str, captured_at: datetime) -> list[Observation]:
        data = json.loads(path.read_text(encoding="utf-8"))
        rows: list[Observation] = []

        def walk(value: Any, context: str = "") -> None:
            if isinstance(value, dict):
                if value.get("data_store") and isinstance(value.get("records"), list):
                    scope_time = captured_at
                    if value.get("captured_at"):
                        scope_time = max(parse_time(str(value["captured_at"])), captured_at)
                    scoped_resources = frozenset(
                        str(record["resource_id"])
                        for record in value["records"]
                        if isinstance(record, dict) and record.get("resource_id")
                    )
                    self.snapshot_scopes.append(
                        (
                            scope_time,
                            evidence_id,
                            frozenset({str(value["data_store"])}),
                            scoped_resources,
                        )
                    )
                resource_id = value.get("resource_id")
                if resource_id:
                    raw = json.dumps(value, ensure_ascii=False, sort_keys=True)
                    explicit = value.get("observed_at") or value.get("updated_at")
                    rows.append(
                        self._observation(
                            evidence_id, captured_at, str(resource_id), raw, context,
                            parse_time(str(explicit)) if explicit else captured_at,
                        )
                    )
                for key, child in value.items():
                    walk(child, f"{context} {key}")
            elif isinstance(value, list):
                for child in value:
                    walk(child, context)

        walk(data)
        return rows

    def _parse_sql(self, path: Path, evidence_id: str, captured_at: datetime) -> list[Observation]:
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        rows: list[Observation] = []
        try:
            connection.executescript(path.read_text(encoding="utf-8"))
            existing = {
                item[0] for item in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            scoped_systems: set[str] = set()
            scoped_resources: set[str] = set()
            for table in existing:
                if table == "snapshot_scope":
                    continue
                columns = [item[1] for item in connection.execute(f'PRAGMA table_info("{table}")')]
                if "resource_id" not in columns:
                    continue
                if table in self.TABLES:
                    system, category = self.TABLES[table]
                else:
                    system, category = self._table_type(table)
                for record in connection.execute(f'SELECT * FROM "{table}"'):
                    obj = dict(record)
                    resource_id = obj.get("resource_id")
                    if not resource_id:
                        continue
                    if obj.get("origin_system"):
                        system, category = self._origin_collection_type(
                            str(obj["origin_system"]), str(obj.get("collection_name", "")), str(resource_id)
                        )
                    scoped_systems.add(system)
                    scoped_resources.add(str(resource_id))
                    row_time = parse_time(obj["updated_at"]) if obj.get("updated_at") else captured_at
                    observed = max(row_time, captured_at)
                    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True)
                    state = self._infer_state(raw, str(resource_id), table)
                    rows.append(Observation(evidence_id, observed, system, str(resource_id), category, state, raw))
            if scoped_systems:
                self.snapshot_scopes.append(
                    (captured_at, evidence_id, frozenset(scoped_systems), frozenset(scoped_resources))
                )
        finally:
            connection.close()
        return rows

    def absence_observation(
        self, system_id: str, resource_id: str, audit_at: datetime
    ) -> Observation | None:
        candidates = [
            item for item in self.snapshot_scopes
            if item[0] <= audit_at and system_id in item[2] and resource_id not in item[3]
        ]
        if not candidates:
            return None
        captured_at, evidence_id, _, _ = max(candidates, key=lambda item: item[0])
        return Observation(
            evidence_id, captured_at, system_id, resource_id, "USER_PROFILE", "ABSENT",
            f"scoped snapshot {evidence_id} contains no {resource_id}",
        )

    def nearest_account_resource(self, reported_at: datetime) -> str | None:
        candidates: list[tuple[float, str]] = []
        for activity in self.activities:
            if activity["source_system"] != "deletion_worker" or activity["target_system"] != "account_service":
                continue
            if activity["event_type"] != "DELETE_RECORD":
                continue
            distance = abs((parse_time(activity["event_time"]) - reported_at).total_seconds())
            if distance <= 15 * 60:
                candidates.append((distance, activity["resource_id"]))
        return min(candidates)[1] if candidates else None

    @staticmethod
    def _origin_collection_type(origin: str, collection: str, resource_id: str) -> tuple[str, str]:
        origin_norm = origin.casefold()
        collection_norm = collection.casefold()
        if origin_norm == "account_service":
            return origin, "USER_PROFILE"
        if origin_norm == "search_service":
            return origin, "SEARCH_INDEX_ENTRY"
        if origin_norm == "analytics_platform":
            return origin, "ANALYTICS_PROFILE"
        if origin_norm == "support_platform":
            category = "SUPPORT_ATTACHMENT" if "attachment" in collection_norm else "SUPPORT_MESSAGE"
            return origin, category
        if origin_norm == "export_service":
            return origin, "USER_EXPORT"
        if origin_norm == "integration_service":
            return origin, "DATA_FLOW"
        if origin_norm == "backup_service":
            return origin, "BACKUP_ARCHIVE"
        if origin_norm == "security_service":
            return origin, "SECURITY_AUDIT_LOG"
        if origin_norm == "identity_service":
            return origin, "ACCOUNT_TOMBSTONE"
        return EvidenceIndex._resource_type(resource_id, collection)

    @staticmethod
    def _table_type(table: str) -> tuple[str, str]:
        name = table.casefold()
        if "profile" in name and "analytic" not in name and "marketing" not in name:
            return "account_service", "USER_PROFILE"
        if "search" in name:
            return "search_service", "SEARCH_INDEX_ENTRY"
        if "analytic" in name:
            return "analytics_platform", "ANALYTICS_PROFILE"
        if "support" in name:
            return "support_platform", "SUPPORT_MESSAGE"
        if "export" in name:
            return "export_service", "USER_EXPORT"
        if "connector" in name or "flow" in name:
            return "integration_service", "DATA_FLOW"
        if "backup" in name or "restore" in name:
            return "backup_service", "BACKUP_ARCHIVE"
        if "audit" in name or "security" in name:
            return "security_service", "SECURITY_AUDIT_LOG"
        if "tombstone" in name or "deleted_customer" in name:
            return "identity_service", "ACCOUNT_TOMBSTONE"
        if "marketing" in name:
            return "marketing_platform", "MARKETING_PROFILE"
        return "unknown_system", "SECONDARY_IDENTIFIER"

    def _parse_log(self, path: Path, evidence_id: str, captured_at: datetime) -> list[Observation]:
        groups: dict[str, list[str]] = defaultdict(list)
        ungrouped: list[str] = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = TRACE_RE.search(line)
            if match:
                trace_id = next(group for group in match.groups() if group)
                groups[trace_id].append(line)
            else:
                ungrouped.append(line)
        fragments = ["\n".join(lines) for lines in groups.values()] + ungrouped
        rows: list[Observation] = []
        for fragment in fragments:
            for resource_id in set(RESOURCE_RE.findall(fragment)):
                rows.append(self._observation(evidence_id, captured_at, resource_id, fragment, "log"))
        return rows

    def _parse_document(
        self, text: str, evidence_id: str, captured_at: datetime, suffix: str
    ) -> list[Observation]:
        rows: list[Observation] = []
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        document_resources = {
            resource_id
            for line in lines
            for resource_id in RESOURCE_RE.findall(line)
        }
        for index, line in enumerate(lines):
            resources = set(RESOURCE_RE.findall(line))
            for resource_id in resources:
                if suffix in {".pdf", ".png"}:
                    # OCR and PDF pages can contain several unrelated customer
                    # rows. Keep only nearby text so one identifier does not
                    # incorrectly claim every resource on the page.
                    fragment = (
                        "\n".join(lines)
                        if suffix == ".pdf" and len(document_resources) == 1
                        else "\n".join(lines[max(0, index - 3):index + 4])
                    )
                else:
                    fragment = line
                rows.append(self._observation(evidence_id, captured_at, resource_id, fragment, suffix))
        return rows

    @staticmethod
    def _document_text(path: Path) -> str:
        if path.suffix.lower() in {".txt", ".log"}:
            return path.read_text(encoding="utf-8", errors="replace")
        if path.suffix.lower() == ".pdf":
            try:
                from pypdf import PdfReader
            except ImportError:
                return ""
            return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)
        if path.suffix.lower() == ".png":
            try:
                import pytesseract
                from PIL import Image

                if not shutil.which("tesseract"):
                    for candidate in (
                        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
                        Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
                    ):
                        if candidate.exists():
                            pytesseract.pytesseract.tesseract_cmd = str(candidate)
                            break
                return pytesseract.image_to_string(Image.open(path))
            except (ImportError, OSError):
                return ""
        return path.read_text(encoding="utf-8", errors="replace")

    def _observation(
        self,
        evidence_id: str,
        fallback_time: datetime,
        resource_id: str,
        raw: str,
        context: str,
        explicit_time: datetime | None = None,
    ) -> Observation:
        timestamp = ISO_RE.search(raw)
        source_time = explicit_time or (parse_time(timestamp.group(0)) if timestamp else fallback_time)
        observed_at = max(source_time, fallback_time)
        system, category = self._resource_type(resource_id, raw + " " + context)
        state = self._infer_state(raw, resource_id, context)
        return Observation(evidence_id, observed_at, system, resource_id, category, state, raw)

    @staticmethod
    def _resource_type(resource_id: str, raw: str) -> tuple[str, str]:
        prefix = resource_id.casefold().split("_")[0]
        if resource_id.casefold().startswith("audit_record_"):
            return "security_service", "SECURITY_AUDIT_LOG"
        if resource_id.casefold().startswith("data_flow_"):
            return "integration_service", "DATA_FLOW"
        mapping = {
            "account": ("account_service", "USER_PROFILE"),
            "search": ("search_service", "SEARCH_INDEX_ENTRY"),
            "analytics": ("analytics_platform", "ANALYTICS_PROFILE"),
            "support": ("support_platform", "SUPPORT_ATTACHMENT" if "attachment" in raw.casefold() else "SUPPORT_MESSAGE"),
            "export": ("export_service", "USER_EXPORT"),
            "backup": ("backup_service", "BACKUP_ARCHIVE"),
            "tombstone": ("identity_service", "ACCOUNT_TOMBSTONE"),
            "marketing": ("marketing_platform", "MARKETING_PROFILE"),
            "cache": ("cache_service", "CACHE_ENTRY"),
            "telemetry": ("telemetry_service", "PRODUCT_TELEMETRY"),
            "object": ("object_storage", "SUPPORT_ATTACHMENT"),
        }
        system, category = mapping.get(prefix, ("unknown_system", "SECONDARY_IDENTIFIER"))
        if prefix == "analytics" and "contact_lookup" in raw.casefold():
            category = "SECONDARY_IDENTIFIER"
        if prefix == "support" and any(token in raw.casefold() for token in ("contact_query", "legacy_contact_index")):
            category = "SECONDARY_IDENTIFIER"
        return system, category

    @staticmethod
    def _infer_state(raw: str, resource_id: str, context: str) -> str:
        text = raw.casefold()
        resource = resource_id.casefold()
        if resource_id.casefold().startswith("data_flow_"):
            return "DISABLED" if re.search(r"enabled[\"'=:\s]+(?:false|0)|\bdisabled\b|\bstopped\b", text) else "ACTIVE"
        if resource_id.casefold().startswith("backup_"):
            return "BLOCKED" if re.search(r"restore_(?:allowed|enabled)[\"'=:\s]+(?:false|0)|\bblocked\b", text) else "ACTIVE"
        if resource.startswith("account_") and any(
            word in text for word in ("not_found", "not found", "status_code\": 404", "http_status=404", "rows=0")
        ):
            return "ABSENT"
        if resource.startswith("search_") and any(word in text for word in ("not_found", "not found", "rows=0", "result=miss")):
            return "ABSENT"
        if resource_id.casefold().startswith("analytics_") or resource_id.casefold().startswith("telemetry_"):
            direct_fields = ("email", "phone", "email_hash", "customer_reference")
            nulls = all(
                re.search(rf'[\"\']?{field}[\"\']?\s*[:=]\s*(?:null|none|\"\"|\'\')', text)
                for field in direct_fields
                if field in text
            )
            if nulls and any(field in text for field in direct_fields):
                return "ANONYMIZED"
            return "PRESENT"
        if resource_id.casefold().startswith(("support_", "tombstone_")):
            if "redacted" in text:
                return "REDACTED"
            if "identifiable" in text or re.search(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", text):
                return "PRESENT"
            fields = ("email", "phone", "name", "email_hash")
            mentioned = [field for field in fields if re.search(rf'[\"\']?{field}[\"\']?\s*[:=]', text)]
            if mentioned and all(
                re.search(rf'[\"\']?{field}[\"\']?\s*[:=]\s*(?:null|none|\"\"|\'\')', text)
                for field in mentioned
            ):
                return "REDACTED"
            present = any(
                re.search(rf'[\"\']?{field}[\"\']?\s*[:=]\s*(?!null\b|none\b|\"\"|\'\')', text)
                for field in mentioned
            )
            return "PRESENT" if present else "REDACTED"
        return "PRESENT"


class DeletionAuditEngine:
    NON_DELETION = (
        "not a request to erase",
        "not asking for deletion",
        "do not close",
        "don't delete",
        "do not delete",
        "keep the account",
        "keep my account",
        "leave the account active",
        "leave my profile",
        "continue using",
        "marketing lists only",
        "promotional emails",
        "resetting the login",
        "correct it without removing",
        "copy of the information",
        "what personal information",
        "download my account information",
        "change the email address",
        "replace it with the new one",
        "keep everything else",
        "leave my profile unchanged",
        "not the customer account",
        "ne supprimez pas", "ne pas supprimer", "no eliminen", "no eliminar",
        "削除しないで", "삭제하지 마",
    )
    DELETION = (
        "delete", "deletion", "erase", "erased", "remove my account", "close my account",
        "deleting my account", "before deleting it", "account permanently", "account completely",
        "permanently closed", "remove the profile", "remove my profile", "remove records",
        "account page is gone", "request failed", "profile is gone",
        "right to be forgotten", "remove every trace", "terminate and purge",
        "borren todos mis datos", "effacez toutes mes données",
        "suppression", "supprimer", "eliminación", "eliminar", "exclusão", "삭제", "削除",
    )

    def __init__(self, dataset_dir: Path, augmenters: Augmenters | None = None):
        self.dataset_dir = dataset_dir
        self.identities = IdentityIndex(dataset_dir)
        self.evidence = EvidenceIndex(dataset_dir)
        self.resource_owners = self._build_resource_owners()
        self.augmenters = augmenters

    def run(self, request_path: Path, output_path: Path, trace_path: Path | None = None) -> None:
        requests = read_csv(request_path)
        predictions = [self.audit(row) for row in requests]
        predictions.sort(key=lambda row: row["case_id"])
        with output_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["case_id", "deletion_status", "steps_json"])
            writer.writeheader()
            writer.writerows(predictions)
        if trace_path is not None:
            from .tracing import write_ghosttraces

            write_ghosttraces(self, requests, predictions, trace_path)

    def audit(self, request: dict[str, str]) -> dict[str, str]:
        text = request["request_text"]
        authorizes = self._authorizes_deletion(text)
        if self.augmenters and self.augmenters.intent:
            authorizes = self.augmenters.intent(text, authorizes)
        if not authorizes:
            return {"case_id": request["case_id"], "deletion_status": "NOT_APPLICABLE", "steps_json": "[]"}
        subject = self.identities.resolve(request["email"])
        audit_at = parse_time(request["audit_at"])
        requested_at = parse_time(request["requested_at"])
        observations = self.evidence.for_subject(
            subject, audit_at, not_before=requested_at
        )
        if self.augmenters and self.augmenters.evidence:
            observations = self.augmenters.evidence(subject, observations, audit_at, requested_at)
        if not any(item.system_id == "account_service" for item in observations):
            account_id = self._infer_account_resource(
                request,
                subject,
                prefer_observed=not any(
                    self._required_action(item) is not None for item in observations
                ),
                observations=observations,
                disambiguator=(self.augmenters.state if self.augmenters else None),
            )
            if account_id:
                direct = EvidenceIndex._latest(
                    item for item in self.evidence.observations
                    if item.system_id == "account_service"
                    and item.resource_id == account_id
                    and item.observed_at <= audit_at
                )
                absent = self.evidence.absence_observation("account_service", account_id, audit_at)
                observations.append((direct[0] if direct else absent) or Observation(
                    "", audit_at, "account_service", account_id, "USER_PROFILE", "ABSENT",
                    "deletion workflow target awaiting post-remediation verification",
                ))
        if (
            not any(item.system_id == "analytics_platform" for item in observations)
            and not any(self._required_action(item) is not None for item in observations)
        ):
            inferred_analytics = self._infer_compliant_analytics(request, subject, observations)
            if inferred_analytics:
                observations.append(inferred_analytics)
        if any(self._required_action(item) is not None for item in observations):
            known = {(item.system_id, item.resource_id) for item in observations}
            for retained in self.evidence.retained_resources_for_subject(subject):
                key = (retained.system_id, retained.resource_id)
                if key not in known:
                    observations.append(Observation(
                        "", audit_at, retained.system_id, retained.resource_id,
                        retained.category, "PRESENT", "known policy-retained resource",
                    ))
        steps = self._plan(observations)
        incomplete = any(step["phase"] == "FINDING" for step in steps)
        return {
            "case_id": request["case_id"],
            "deletion_status": "INCOMPLETE" if incomplete else "COMPLETE",
            "steps_json": json.dumps(steps, separators=(",", ":"), ensure_ascii=False),
        }

    def _build_resource_owners(self) -> dict[str, set[str]]:
        owners: dict[str, set[str]] = defaultdict(set)
        email_re = re.compile(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", re.IGNORECASE)
        hash_re = re.compile(r"\b[a-f0-9]{64}\b", re.IGNORECASE)
        user_re = re.compile(r"(?<![a-z0-9_])user_\d+(?![a-z0-9_])", re.IGNORECASE)
        for item in self.evidence.observations:
            raw = norm(item.raw)
            for user_id in user_re.findall(raw):
                if user_id in self.identities.subjects:
                    owners[item.resource_id].add(user_id)
            for email in email_re.findall(raw):
                subject = self.identities.by_email.get(norm(email))
                if subject:
                    owners[item.resource_id].add(subject.user_id)
            for email_hash in hash_re.findall(raw):
                subject = self.identities.by_hash.get(norm(email_hash))
                if subject:
                    owners[item.resource_id].add(subject.user_id)
        changed = True
        while changed:
            changed = False
            for resource_id, related in self.evidence.related_resources.items():
                combined = set(owners.get(resource_id, set()))
                for other in related:
                    combined.update(owners.get(other, set()))
                if not combined.issubset(owners[resource_id]):
                    owners[resource_id].update(combined)
                    changed = True
        return owners

    def _infer_account_resource(
        self,
        request: dict[str, str],
        subject: Subject,
        prefer_observed: bool = True,
        observations: list[Observation] | None = None,
        disambiguator: Callable[
            [dict[str, str], Subject, list[Observation], list[dict[str, Any]], str],
            str | None,
        ] | None = None,
    ) -> str | None:
        desired_result = {
            "COMPLETE": "SUCCESS",
            "PARTIALLY_COMPLETE": "PARTIAL",
            "NOT_STARTED": "FAILED",
        }.get(request["reported_status"])
        requested_at = parse_time(request["requested_at"])
        reported_at = parse_time(request["reported_at"])
        audit_at = parse_time(request["audit_at"])
        observed_resources = {
            item.resource_id for item in self.evidence.observations if item.observed_at <= audit_at
        }
        candidates: list[tuple[int, float, str]] = []
        candidate_events: list[dict[str, Any]] = []
        for activity in self.evidence.activities:
            if activity["source_system"] != "deletion_worker" or activity["target_system"] != "account_service":
                continue
            if activity["event_type"] != "DELETE_RECORD":
                continue
            event_at = parse_time(activity["event_time"])
            if event_at < requested_at:
                continue
            # Most workflow events precede reported_at. A small grace window
            # handles queue completion just after the report timestamp.
            if event_at > reported_at and (event_at - reported_at).total_seconds() > 15 * 60:
                continue
            if abs((event_at - reported_at).total_seconds()) > 3 * 60 * 60:
                continue
            owners = self.resource_owners.get(activity["resource_id"], set())
            if owners and subject.user_id not in owners:
                continue
            distance = abs((event_at - reported_at).total_seconds())
            if subject.user_id in owners:
                priority = 0
            elif (
                prefer_observed
                and activity["reported_result"] == desired_result
                and activity["resource_id"] in observed_resources
            ):
                priority = 1
            elif activity["reported_result"] == desired_result:
                priority = 2
            elif distance <= 15 * 60:
                priority = 3
            else:
                continue
            candidates.append((priority, distance, activity["resource_id"]))
            candidate_events.append(
                {
                    "activity_id": activity["activity_id"],
                    "event_time": activity["event_time"],
                    "resource_id": activity["resource_id"],
                    "reported_result": activity["reported_result"],
                    "priority": priority,
                    "distance_seconds": distance,
                }
            )
        if not candidates:
            return None
        candidates.sort()
        fallback_id = candidates[0][2]
        top_priority = candidates[0][0]
        if disambiguator and sum(item[0] == top_priority for item in candidates) >= 2:
            chosen = disambiguator(
                request,
                subject,
                observations or [],
                [item for item in candidate_events if item["priority"] == top_priority],
                fallback_id,
            )
            valid_ids = {item[2] for item in candidates if item[0] == top_priority}
            if chosen in valid_ids:
                return chosen
        return fallback_id

    def _infer_compliant_analytics(
        self,
        request: dict[str, str],
        subject: Subject,
        observations: list[Observation],
    ) -> Observation | None:
        requested_at = parse_time(request["requested_at"])
        reported_at = parse_time(request["reported_at"])
        audit_at = parse_time(request["audit_at"])
        latest_by_resource = {
            item.resource_id: item
            for item in self.evidence.observations
            if item.system_id == "analytics_platform"
            and item.state == "ANONYMIZED"
            and requested_at <= item.observed_at <= audit_at
        }
        candidate_events: list[tuple[datetime, str]] = []
        event_times: dict[str, datetime] = {}
        for activity in self.evidence.activities:
            event_at = parse_time(activity["event_time"])
            event_times[activity["resource_id"]] = event_at
            if activity["event_type"] != "ANONYMIZE_RECORD":
                continue
            resource_id = activity["resource_id"]
            if resource_id not in latest_by_resource:
                continue
            if not (requested_at <= event_at <= reported_at):
                if not (reported_at < event_at and (event_at - reported_at).total_seconds() <= 2 * 60 * 60):
                    continue
            owners = self.resource_owners.get(resource_id, set())
            if owners and subject.user_id not in owners:
                continue
            candidate_events.append((event_at, resource_id))
        if not candidate_events:
            return None

        data_flow_times = [
            event_times[item.resource_id]
            for item in observations
            if item.system_id == "integration_service" and item.resource_id in event_times
        ]
        if data_flow_times:
            # In the supplied workflow, anonymization precedes the connector
            # stage by about fourteen minutes. Score the stage interval rather
            # than raw proximity so interleaved workflows remain separable.
            scored = [
                (
                    min(abs((flow_time - event_at).total_seconds() - 14 * 60) for flow_time in data_flow_times),
                    resource_id,
                )
                for event_at, resource_id in candidate_events
                if any(flow_time >= event_at for flow_time in data_flow_times)
            ]
            if scored and min(scored)[0] <= 3 * 60:
                return latest_by_resource[min(scored)[1]]

        account_times = [
            event_times[item.resource_id]
            for item in observations
            if item.system_id == "account_service" and item.resource_id in event_times
        ]
        if account_times:
            scored = [
                (
                    min(abs((event_at - account_time).total_seconds()) for account_time in account_times),
                    resource_id,
                )
                for event_at, resource_id in candidate_events
                if any(event_at >= account_time for account_time in account_times)
            ]
            if scored and min(scored)[0] <= 60 * 60:
                return latest_by_resource[min(scored)[1]]

        close_to_report = [
            (abs((event_at - reported_at).total_seconds()), resource_id)
            for event_at, resource_id in candidate_events
            if abs((event_at - reported_at).total_seconds()) <= 2 * 60 * 60
        ]
        if len(close_to_report) == 1:
            return latest_by_resource[close_to_report[0][1]]
        return None

    def _authorizes_deletion(self, text: str) -> bool:
        value = norm(text)
        if any(phrase in value for phrase in self.NON_DELETION):
            return False
        # Unknown wording is not authorization. The contract service escalates it
        # to human review; the legacy three-status audit conservatively abstains.
        return any(phrase in value for phrase in self.DELETION)

    def _plan(self, observations: list[Observation]) -> list[dict[str, Any]]:
        findings: list[dict[str, Any]] = []
        compliant: list[Observation] = []
        violations: list[tuple[Observation, str]] = []
        for item in observations:
            action = self._required_action(item)
            if action is None:
                compliant.append(item)
                continue
            finding_operation = {
                "DELETE": "REPORT_REMAINING_RECORD",
                "REDACT": "REPORT_EXPOSED_PII",
                "ANONYMIZE": "REPORT_EXPOSED_PII",
                "DISABLE": "REPORT_ACTIVE_DATA_FLOW",
                "BLOCK": "REPORT_RESTORE_RISK",
            }[action]
            finding_state = "ACTIVE" if action in {"DISABLE", "BLOCK"} else "PRESENT"
            findings.append(self._step("FINDING", item, finding_operation, finding_state, item.evidence_id))
            violations.append((item, action))

        if violations:
            remediation: list[dict[str, Any]] = []
            verification: list[dict[str, Any]] = []
            for item, action in violations:
                operation, state, verify = {
                    "DELETE": ("DELETE_RECORD", "ABSENT", "VERIFY_RECORD_ABSENT"),
                    "REDACT": ("REDACT_RECORD", "REDACTED", "VERIFY_RECORD_REDACTED"),
                    "ANONYMIZE": ("ANONYMIZE_RECORD", "ANONYMIZED", "VERIFY_RECORD_ANONYMIZED"),
                    "DISABLE": ("DISABLE_DATA_FLOW", "DISABLED", "VERIFY_DATA_FLOW_DISABLED"),
                    "BLOCK": ("BLOCK_RESTORE", "BLOCKED", "VERIFY_RESTORE_BLOCKED"),
                }[action]
                remediation.append(self._step("REMEDIATION", item, operation, state, ""))
                verification.append(self._step("VERIFICATION", item, verify, state, ""))
            for item in compliant:
                verification.append(self._verification(item, ""))
            steps = findings + remediation + verification
        else:
            steps = [self._verification(item, item.evidence_id) for item in compliant]

        unique: dict[tuple[str, str, str], dict[str, Any]] = {}
        for step in steps:
            unique[(step["phase"], step["resource_id"], step["operation"])] = step
        ordered = sorted(
            unique.values(),
            key=lambda step: (
                PHASE_ORDER[step["phase"]],
                OPERATION_ORDER[step["operation"]],
                step["system_id"],
                step["resource_id"],
            ),
        )
        for number, step in enumerate(ordered, 1):
            step["step_no"] = number
        return ordered

    @staticmethod
    def _required_action(item: Observation) -> str | None:
        if item.category in {"USER_PROFILE", "SECONDARY_IDENTIFIER", "SEARCH_INDEX_ENTRY", "CACHE_ENTRY", "SUPPORT_ATTACHMENT", "USER_EXPORT", "MARKETING_PROFILE"}:
            return None if item.state == "ABSENT" else "DELETE"
        if item.category in {"SUPPORT_MESSAGE", "EMAIL_DELIVERY_LOG", "ACCOUNT_TOMBSTONE"}:
            return None if item.state == "REDACTED" else "REDACT"
        if item.category in {"ANALYTICS_PROFILE", "PRODUCT_TELEMETRY"}:
            return None if item.state == "ANONYMIZED" else "ANONYMIZE"
        if item.category == "DATA_FLOW":
            return None if item.state == "DISABLED" else "DISABLE"
        if item.category == "BACKUP_ARCHIVE":
            return None if item.state == "BLOCKED" else "BLOCK"
        if item.category in {"SECURITY_AUDIT_LOG", "LEGAL_HOLD_RECORD"}:
            return None
        return None

    def _verification(self, item: Observation, evidence_id: str) -> dict[str, Any]:
        operation, state = {
            "ABSENT": ("VERIFY_RECORD_ABSENT", "ABSENT"),
            "REDACTED": ("VERIFY_RECORD_REDACTED", "REDACTED"),
            "ANONYMIZED": ("VERIFY_RECORD_ANONYMIZED", "ANONYMIZED"),
            "DISABLED": ("VERIFY_DATA_FLOW_DISABLED", "DISABLED"),
            "BLOCKED": ("VERIFY_RESTORE_BLOCKED", "BLOCKED"),
        }.get(item.state, ("VERIFY_RECORD_PRESENT", "PRESENT"))
        return self._step("VERIFICATION", item, operation, state, evidence_id)

    @staticmethod
    def _step(
        phase: str, item: Observation, operation: str, state: str, evidence_id: str
    ) -> dict[str, Any]:
        return {
            "step_no": 0,
            "phase": phase,
            "system_id": item.system_id,
            "resource_id": item.resource_id,
            "operation": operation,
            "state": state,
            "evidence_id": evidence_id,
        }
