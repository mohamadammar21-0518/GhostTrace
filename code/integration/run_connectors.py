"""Real disposable PostgreSQL + emulated S3; never accepts production DSNs.

Starts fresh randomly named containers with loopback-only random ports and no
host mounts. Removes only the exact container IDs it started, even on failure.
"""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from service.connectors import PostgresConnector, S3Connector
from service.contracts import Contracts
from service.database import database, initialize
from service.models import ContractInput, Target
from service.security import Principal


def docker(*args):
    result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=240)
    if result.returncode:
        raise RuntimeError("Docker command failed: " + args[0])
    return result.stdout.strip()


def wait_ready(fn):
    for _ in range(40):
        try:
            return fn()
        except Exception:
            time.sleep(1)
    raise RuntimeError("Disposable integration dependency did not become ready")


def main():
    import boto3
    import psycopg
    from moto import mock_aws
    from botocore.config import Config
    ids = []
    engine = None
    mock = mock_aws()
    mock.start()
    password = secrets.token_hex(24)
    prefix = "ghosttrace-it-" + uuid.uuid4().hex[:12]
    try:
        print("Starting disposable PostgreSQL", flush=True)
        pg = docker("run", "--detach", "--rm", "--name", prefix + "-pg", "-p", "127.0.0.1::5432",
                    "-e", "POSTGRES_USER=ghosttrace", "-e", "POSTGRES_DB=ghosttrace", "-e", "POSTGRES_PASSWORD=" + password,
                    "postgres:16")
        ids.append(pg)
        port = docker("port", pg, "5432/tcp").split(":")[-1]
        dsn = f"postgresql://ghosttrace:{password}@127.0.0.1:{port}/ghosttrace"
        def ping():
            with psycopg.connect(dsn, connect_timeout=2) as connection:
                connection.execute("SELECT 1")
        wait_ready(ping)
        print("Testing S3 API using Moto emulation (not live AWS)", flush=True)
        client = boto3.client("s3", aws_access_key_id="ghosttrace",
                              aws_secret_access_key=password, region_name="us-east-1",
                              config=Config(connect_timeout=2, read_timeout=3, retries={"max_attempts": 1}))
        wait_ready(client.list_buckets)
        client.create_bucket(Bucket="ghosttrace-test")
        with psycopg.connect(dsn) as connection:
            connection.execute("CREATE TABLE records (tenant_id text, subject_ref text, resource_id text, email text, PRIMARY KEY (tenant_id, subject_ref, resource_id))")
            for row in [("alpha", "s1", "r1", "synthetic"), ("beta", "s1", "r1", "unrelated"), ("alpha", "s1", "r2", "redact-me")]:
                connection.execute("INSERT INTO records VALUES (%s,%s,%s,%s)", row)
        engine = database(dsn.replace("postgresql://", "postgresql+psycopg://"))
        initialize(engine)
        source = PostgresConnector(dsn, "records", ["email"])
        objects = S3Connector("ghosttrace-test", client=client)
        target = Target(connector="objects", resource="attachment.json", treatment="DELETE")
        object_key = objects._key("alpha", "s1", target)
        client.put_object(Bucket="ghosttrace-test", Key=object_key, Body=b"synthetic attachment")
        service = Contracts(engine, secrets.token_bytes(32), {"source": source, "objects": objects}, execution_enabled=True)
        actors = {role: Principal("alpha", role, role) for role in ["requester", "reviewer", "operator", "verifier"]}
        contract = service.create(actors["requester"], ContractInput(
            subject_ref="s1", request_text="Delete my data", authorization_ref="synthetic-ticket", policy_version="policy-v1",
            targets=[target, Target(connector="source", resource="r1", treatment="DELETE", depends_on=[0]),
                     Target(connector="source", resource="r2", treatment="REDACT", fields=["email"])],
        ))
        identifier = contract["id"]
        service.approve(actors["reviewer"], identifier, contract["plan_digest"])
        service.enqueue(actors["operator"], identifier, "EXECUTE", "exec")
        service.run_one()
        assert service.get("alpha", identifier)["status"] == "AWAITING_VERIFICATION"
        service.enqueue(actors["verifier"], identifier, "VERIFY", "verify")
        service.run_one()
        assert service.get("alpha", identifier)["status"] == "COMPLETE"
        with psycopg.connect(dsn) as connection:
            assert connection.execute("SELECT email FROM records WHERE tenant_id='beta'").fetchone()[0] == "unrelated"
            assert connection.execute("SELECT email FROM records WHERE tenant_id='alpha' AND resource_id='r2'").fetchone()[0] is None
            connection.execute("INSERT INTO records VALUES ('alpha','s1','r1','synthetically-restored')")
        service.restore_event(actors["operator"], "source", "restore-1")
        service.run_one()
        assert service.get("alpha", identifier)["status"] == "REOPENED"
        assert service.verify_log("alpha", identifier)["valid"]
        client.put_bucket_versioning(Bucket="ghosttrace-test", VersioningConfiguration={"Status": "Enabled"})
        try:
            objects.inspect("alpha", "s1", target)
        except ValueError:
            pass
        else:
            raise AssertionError("Versioned bucket must be rejected")
        print(json.dumps({"postgres_deletion": "passed", "tenant_isolation": "passed", "redaction": "passed",
                          "s3_deletion": "passed", "independent_verification": "passed", "restore_reopening": "passed",
                          "hmac_integrity": "passed", "versioned_bucket_rejected": "passed"}), flush=True)
    finally:
        if engine:
            engine.dispose()
        mock.stop()
        for identifier in reversed(ids):
            docker("rm", "--force", identifier)
        print("Disposable test containers removed", flush=True)


if __name__ == "__main__":
    main()
