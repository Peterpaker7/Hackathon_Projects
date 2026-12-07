import asyncio
import sys
import types

import pytest

from agent.action_policy import validate_action
import agent.autonomous_orchestrator as autonomous_orchestrator
from agent.autonomous_orchestrator import run_autonomous_agent
from agent.decision_engine import evaluate_recommendation
import config_store


@pytest.fixture(autouse=True)
def isolated_config(monkeypatch, tmp_path):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "sentinel_config.json")


def test_autonomous_agent_requires_a_live_incident_id():
    with pytest.raises(ValueError, match="live incident with an id"):
        asyncio.run(run_autonomous_agent({}))


def test_investigate_logs_recommendation_does_not_call_recovery(monkeypatch):
    orchestrator = types.ModuleType("agent.orchestrator")
    orchestrator.investigate_incident = lambda incident: {
        "recommended_action": {"action": "investigate_logs"}
    }
    monkeypatch.setitem(sys.modules, "agent.orchestrator", orchestrator)

    result = asyncio.run(run_autonomous_agent({"id": "live-incident-1"}))

    assert result["decision"]["allowed"] is True
    assert result["decision"]["action"] == "investigate_logs"
    assert result["recovery"] is None


def test_restart_recommendation_waits_for_approval(monkeypatch):
    orchestrator = types.ModuleType("agent.orchestrator")
    orchestrator.investigate_incident = lambda incident: {
        "recommended_action": {"action": "restart_service"}
    }
    monkeypatch.setitem(sys.modules, "agent.orchestrator", orchestrator)
    monkeypatch.setattr(
        autonomous_orchestrator,
        "execute_recovery",
        lambda *args, **kwargs: pytest.fail("Recovery must wait for human approval."),
    )

    result = asyncio.run(run_autonomous_agent({"id": "live-incident-2"}))

    assert result["decision"]["requires_approval"] is True
    assert result["recovery"]["status"] == "awaiting_approval"


def test_auto_heal_executes_and_verifies_when_policy_is_auto(monkeypatch):
    orchestrator = types.ModuleType("agent.orchestrator")
    orchestrator.investigate_incident = lambda incident: {
        "recommended_action": {
            "action": "reduce_cpu_load",
            "reason": "High CPU spike",
        }
    }
    monkeypatch.setitem(sys.modules, "agent.orchestrator", orchestrator)

    async def fake_execute(action, incident_id, reason=None, service_name=None, report=None):
        return {"success": True, "action": action, "result": {"ok": True}}

    async def fake_verify(service_name=None, action=None, execution_result=None):
        return {"verified": True, "attempt": 1, "health": {"status": "healthy"}}

    monkeypatch.setattr(autonomous_orchestrator, "execute_recovery", fake_execute)
    monkeypatch.setattr(autonomous_orchestrator, "verify_recovery", fake_verify)

    result = asyncio.run(run_autonomous_agent({"id": "live-incident-3", "service_name": "api"}))

    assert result["decision"]["status"] == "auto_approved"
    assert result["recovery"]["auto_executed"] is True
    assert result["recovery"]["success"] is True
    assert result["verification"]["verified"] is True
    assert result["investigation"]["recovery_execution"]["auto_executed"] is True


def test_action_policy_and_decision_engine_agree_on_reduce_cpu_load():
    report = {"recommended_action": {"action": "reduce_cpu_load"}}
    policy_decision = validate_action(report)
    engine_decision = evaluate_recommendation(report)

    assert policy_decision["allowed"] is True
    assert policy_decision["requires_approval"] is False
    assert policy_decision["status"] == "auto_approved"
    assert policy_decision["action"] == "reduce_cpu_load"
    assert engine_decision == policy_decision


def test_github_pr_requires_file_changes_for_auto_approval():
    without_patch = validate_action({"recommended_action": {"action": "github_create_pr"}})
    assert without_patch["requires_approval"] is True

    with_patch = validate_action({
        "recommended_action": {
            "action": "github_create_pr",
            "fix_patch": {
                "title": "Fix bug",
                "file_changes": [{"path": "app.py", "content": "print('fixed')"}],
            },
        }
    })
    assert with_patch["allowed"] is True
    assert with_patch["requires_approval"] is False
    assert with_patch["status"] == "auto_approved"
