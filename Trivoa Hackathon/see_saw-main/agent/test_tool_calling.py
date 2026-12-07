import json
import types

import agent.orchestrator as orchestrator


def test_investigate_incident_executes_tools_and_parses_fenced_json(monkeypatch):
    responses = [
        (
            types.SimpleNamespace(
                content=None,
                tool_calls=[
                    types.SimpleNamespace(
                        id="call-1",
                        function=types.SimpleNamespace(
                            name="get_recent_metrics",
                            arguments='{"limit": 2}',
                        ),
                    )
                ],
            ),
            "glm-5.2",
        ),
        (
            types.SimpleNamespace(
                content=(
                    "```json\n"
                    + json.dumps({
                        "summary": "Latency spike observed",
                        "root_cause": "High database wait time",
                        "confidence": 0.8,
                        "severity": "high",
                        "evidence": [],
                        "hypotheses": [],
                        "recommended_action": {"action": "investigate_logs", "risk": "low", "requires_approval": False},
                        "limitations": [],
                    })
                    + "\n```"
                ),
                tool_calls=None,
            ),
            "glm-5.2",
        ),
    ]

    monkeypatch.setattr(
        orchestrator,
        "chat_completion",
        lambda messages, tools=None: responses.pop(0),
    )
    monkeypatch.setitem(
        orchestrator.AVAILABLE_TOOLS,
        "get_recent_metrics",
        lambda limit=10: [{"cpu_percent": 40, "limit_seen": limit}],
    )

    report = orchestrator.investigate_incident({"id": "inc-1", "severity": "high"})

    assert report["summary"] == "Latency spike observed"
    assert report["model_used"] == "glm-5.2"
    assert report["tools_used"] == ["get_recent_metrics"]


def test_parse_report_recovers_json_with_preamble_and_truncation():
    messy = (
        "Now I have a complete picture.\n\n## Investigation Analysis\n"
        "1. Metrics spiked.\n\n```json\n"
        '{"summary": "Chaos latency active", '
        '"root_cause": "CHAOS_ENABLED=true added drift delay.", '
        '"confidence": 0.9, '
        '"severity": "high", '
        '"evidence": [{"source": "render", "observation": "CHAOS_ENABLED=true", "relevance": "Direct trigger"}], '
        '"hypotheses": ["Chaos middleware active"], '
        '"recommended_action": {\n'
        '    "action": "render_update_env_var",\n'
    )
    parsed = orchestrator._parse_report_json(messy)
    normalized = orchestrator.normalize_investigation_report(parsed)
    assert normalized["summary"] == "Chaos latency active"
    assert normalized["root_cause"] == "CHAOS_ENABLED=true added drift delay."
    assert normalized["recommended_action"]["action"] == "render_update_env_var"
    assert len(normalized["evidence"]) == 1
    assert normalized["limitations"] == []


def test_investigator_retries_once_when_first_completion_is_prose_only(monkeypatch):
    responses = [
        (types.SimpleNamespace(content="Here is my markdown summary without json.", tool_calls=None), "glm-5.2"),
        (
            types.SimpleNamespace(
                content=json.dumps({
                    "summary": "Retried cleanly",
                    "root_cause": "DB slow query",
                    "confidence": 0.75,
                    "severity": "medium",
                    "evidence": [],
                    "hypotheses": [],
                    "recommended_action": {"action": "monitor", "reason": "Watch latency", "risk": "low", "requires_approval": False},
                    "limitations": [],
                }),
                tool_calls=None,
            ),
            "glm-5.2",
        ),
    ]
    monkeypatch.setattr(orchestrator, "chat_completion", lambda messages, tools=None: responses.pop(0))
    report = orchestrator.investigate_incident({"id": "inc-2", "severity": "medium"})
    assert report["summary"] == "Retried cleanly"
    assert report["recommended_action"]["action"] == "monitor"


if __name__ == "__main__":
    from agent.llm import chat_completion
    from agent.tools import TOOL_DEFINITIONS

    messages = [
        {
            "role": "system",
            "content": (
                "You are a monitoring assistant. "
                "When asked about application metrics, "
                "you MUST call get_recent_metrics."
            ),
        },
        {
            "role": "user",
            "content": "Retrieve the latest 5 application metrics.",
        },
    ]

    message, model = chat_completion(messages, tools=TOOL_DEFINITIONS)
    print("Model:", model)
    print("Response:", message)
    if message.tool_calls:
        for call in message.tool_calls:
            print("Requested tool:", call.function.name)
            print("Arguments:", call.function.arguments)
    else:
        print("No tool call received.")
