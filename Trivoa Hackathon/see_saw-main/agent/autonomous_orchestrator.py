import asyncio
from datetime import datetime, timezone

from agent.action_policy import OBSERVE_ONLY_ACTIONS, validate_action
from recovery.executor import execute_recovery
from recovery.verifier import verify_recovery


async def run_autonomous_agent(incident: dict):
    if not isinstance(incident, dict) or not incident.get("id"):
        raise ValueError("A live incident with an id is required.")

    incident_id = str(incident["id"])

    result = {
        "incident_id": incident_id,
        "investigation": None,
        "decision": None,
        "recovery": None,
        "verification": None,
    }

    # 1. INVESTIGATE
    from agent.orchestrator import investigate_incident

    report = await asyncio.to_thread(investigate_incident, incident)
    result["investigation"] = report

    # 2. DECIDE
    decision = validate_action(report)
    result["decision"] = decision
    report["decision"] = decision

    if not decision["allowed"]:
        return result

    action = decision["action"]

    if action in OBSERVE_ONLY_ACTIONS:
        return result

    # 3. ENFORCE APPROVAL POLICY
    if decision["requires_approval"]:
        result["recovery"] = {
            "executed": False,
            "status": "awaiting_approval",
            "action": action,
        }
        return result

    # 4. AUTO-EXECUTE
    reason = (report.get("recommended_action") or {}).get("reason")
    recovery = await execute_recovery(
        action,
        incident_id,
        reason=reason,
        service_name=incident.get("service_name"),
        report=report,
    )
    recovery_record = {
        **recovery,
        "approved": True,
        "approved_by": "sentinel-auto-heal",
        "auto_executed": True,
        "executed_at": datetime.now(timezone.utc).isoformat(),
    }
    result["recovery"] = recovery_record
    report["recovery_execution"] = recovery_record

    if not recovery.get("success"):
        return result

    # 5. VERIFY
    verification = await verify_recovery(
        service_name=incident.get("service_name"),
        action=action,
        execution_result=recovery,
    )
    result["verification"] = verification
    report["recovery_verification"] = verification

    return result
