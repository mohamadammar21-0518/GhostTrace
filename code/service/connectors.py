from __future__ import annotations

from typing import Protocol

from .models import Target, digest


class Connector(Protocol):
    def inspect(self, tenant: str, subject: str, target: Target) -> dict: ...
    def apply(self, tenant: str, subject: str, target: Target) -> None: ...


def complies(observation, target):
    if observation.get("state") == "SCOPE_MISMATCH":
        return False
    if target.treatment == "DELETE":
        return observation["state"] == "ABSENT"
    if target.treatment == "RETAIN":
        return observation["state"] == "PRESENT"
    return observation["state"] == "PRESENT" and not observation["exposed_fields"]


class MemoryConnector:
    """Explicit synthetic test adapter; never a substitute for a real deployment connector."""
    def __init__(self):
        self.records = {}

    def inspect(self, tenant, subject, target):
        item = self.records.get((tenant, subject, target.resource))
        return {
            "state": "PRESENT" if item is not None else "ABSENT",
            "exposed_fields": [f for f in target.fields if item and item.get(f) not in (None, "")],
        }

    def apply(self, tenant, subject, target):
        key = (tenant, subject, target.resource)
        if target.treatment == "DELETE":
            self.records.pop(key, None)
        elif target.treatment == "REDACT" and key in self.records:
            for name in target.fields:
                self.records[key][name] = None


class PostgresConnector:
    """One configured table, composite tenant/subject/resource scope, SQL identifier quoting."""
    def __init__(self, dsn, table, redaction_fields):
        self.dsn = dsn
        self.table = table
        self.redaction_fields = frozenset(redaction_fields)

    def _validate(self, target):
        if not set(target.fields) <= self.redaction_fields:
            raise ValueError("Redaction exceeds the connector field allowlist")

    def inspect(self, tenant, subject, target):
        import psycopg
        from psycopg import sql
        self._validate(target)
        columns = ["resource_id", *target.fields]
        query = sql.SQL("SELECT {} FROM {} WHERE tenant_id=%s AND subject_ref=%s AND resource_id=%s").format(
            sql.SQL(",").join(sql.Identifier(name) for name in columns), sql.Identifier(self.table)
        )
        with psycopg.connect(self.dsn, connect_timeout=5, options="-c statement_timeout=10000") as connection:
            rows = connection.execute(query, (tenant, subject, target.resource)).fetchall()
        if len(rows) > 1:
            raise ValueError("Resource scope is not unique")
        return {
            "state": "PRESENT" if rows else "ABSENT",
            "exposed_fields": [name for name, value in zip(target.fields, rows[0][1:]) if value not in (None, "")] if rows else [],
        }

    def apply(self, tenant, subject, target):
        import psycopg
        from psycopg import sql
        self._validate(target)
        if target.treatment == "RETAIN":
            return
        table = sql.Identifier(self.table)
        where = sql.SQL(" WHERE tenant_id=%s AND subject_ref=%s AND resource_id=%s")
        query = sql.SQL("DELETE FROM {} ").format(table) if target.treatment == "DELETE" else sql.SQL(
            "UPDATE {} SET {}"
        ).format(table, sql.SQL(",").join(sql.SQL("{}=NULL").format(sql.Identifier(f)) for f in target.fields))
        with psycopg.connect(self.dsn, connect_timeout=5, options="-c statement_timeout=10000") as connection:
            cursor = connection.execute(query + where, (tenant, subject, target.resource))
            if cursor.rowcount > 1:
                raise ValueError("Resource scope is not unique; mutation rolled back")


class S3Connector:
    """Tenant/subject namespaces in a configured unversioned bucket only.

    Versioned buckets are rejected: a delete marker would falsely claim erasure.
    Server credentials and bucket are configured by an operator, never by API clients.
    """
    def __init__(self, bucket, client=None, endpoint_url=None):
        if client is None:
            import boto3
            from botocore.config import Config
            client = boto3.client("s3", endpoint_url=endpoint_url,
                                  config=Config(connect_timeout=5, read_timeout=10, retries={"max_attempts": 2}))
        self.client = client
        self.bucket = bucket

    def _key(self, tenant, subject, target):
        if target.treatment == "REDACT":
            raise ValueError("S3 redaction is unsupported; review an application-specific transformation")
        # Hash tenant and subject independently to avoid ambiguous prefix/path separators.
        return f"ghosttrace/{digest(tenant)}/{digest(subject)}/{target.resource}"

    def _version_check(self):
        status = self.client.get_bucket_versioning(Bucket=self.bucket).get("Status")
        if status in {"Enabled", "Suspended"}:
            raise ValueError("Versioned S3 buckets require a version-aware retention adapter")

    def inspect(self, tenant, subject, target):
        from botocore.exceptions import ClientError
        self._version_check()
        key = self._key(tenant, subject, target)
        try:
            result = self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if str(exc.response.get("Error", {}).get("Code")) in {"404", "NoSuchKey", "NotFound"}:
                return {"state": "ABSENT", "exposed_fields": []}
            raise
        return {"state": "PRESENT", "exposed_fields": [], "etag": result["ETag"]}

    def apply(self, tenant, subject, target):
        self._version_check()
        key = self._key(tenant, subject, target)
        if target.treatment == "DELETE":
            self.client.delete_object(Bucket=self.bucket, Key=key)


def configured_connectors():
    import json
    import os
    result = {}
    for name, config in json.loads(os.environ.get("GHOSTTRACE_CONNECTORS", "{}")).items():
        if config["type"] == "postgres":
            result[name] = PostgresConnector(os.environ[config["dsn_env"]], config["table"], config.get("redaction_fields", []))
        elif config["type"] == "s3":
            result[name] = S3Connector(config["bucket"], endpoint_url=config.get("endpoint_url"))
        else:
            raise ValueError("Unsupported connector type")
    return result
