"""Fresh observations for the explicitly declared contract scope."""
from datetime import datetime, timezone

from .connectors import complies
from .models import Target


def inspect_coverage(service, tenant, identifier):
    row = service.get(tenant, identifier)
    resources = []
    for data in row["plan"]["targets"]:
        target = Target(**data)
        result = dict(connector=target.connector, resource=target.resource,
                      checked_at=datetime.now(timezone.utc).isoformat())
        try:
            adapter = service.connectors.get(target.connector)
            if adapter is None:
                raise LookupError("Connector unavailable")
            observed = adapter.inspect(tenant, row["plan"]["subject_ref"], target)
            result.update(status="COMPLIANT" if complies(observed, target) else "VIOLATION",
                          observation=observed)
        except Exception as exc:
            result.update(status="UNVERIFIED", error_code=type(exc).__name__)
        resources.append(result)
    verified = sum(item["status"] != "UNVERIFIED" for item in resources)
    return dict(contract_id=identifier, scope="declared_contract_targets_only",
                discovery_complete=False, stored_contract_status=row["status"],
                verification_status="INCOMPLETE" if verified != len(resources) else
                    "VIOLATIONS_FOUND" if any(r["status"] == "VIOLATION" for r in resources) else "VERIFIED_IN_SCOPE",
                target_count=len(resources), observed_count=verified, resources=resources)
