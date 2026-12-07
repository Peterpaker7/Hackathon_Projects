import types

import pytest

import agent.llm as llm


def test_llm_missing_api_key_raises_runtime_error(monkeypatch):
    monkeypatch.delenv("ADAPTION_API_KEY", raising=False)
    monkeypatch.setattr(llm, "_client", None)

    with pytest.raises(RuntimeError, match="ADAPTION_API_KEY is missing"):
        llm.chat_completion([{"role": "user", "content": "hello"}])


def test_llm_falls_back_when_primary_model_fails(monkeypatch):
    calls = []

    class FakeCompletions:
        @staticmethod
        def create(**kwargs):
            calls.append(kwargs["model"])
            if kwargs["model"] == "primary-model":
                raise RuntimeError("primary failed")
            return types.SimpleNamespace(
                choices=[types.SimpleNamespace(message=types.SimpleNamespace(content="ok"))]
            )

    fake_client = types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=FakeCompletions())
    )
    monkeypatch.setenv("ADAPTION_API_KEY", "test-key")
    monkeypatch.setenv("LLM_PRIMARY_MODEL", "primary-model")
    monkeypatch.setenv("LLM_FALLBACK_MODEL", "fallback-model")
    monkeypatch.setattr(llm, "_client", fake_client)

    message, model = llm.chat_completion([{"role": "user", "content": "hello"}])

    assert calls == ["primary-model", "fallback-model"]
    assert model == "fallback-model"
    assert message.content == "ok"


def test_llm_prefer_fast_and_latency_defaults(monkeypatch):
    seen_kwargs = []

    class FakeCompletions:
        @staticmethod
        def create(**kwargs):
            seen_kwargs.append(kwargs)
            return types.SimpleNamespace(
                choices=[types.SimpleNamespace(message=types.SimpleNamespace(content='{"ok":true}'))]
            )

    fake_client = types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=FakeCompletions())
    )
    monkeypatch.setenv("ADAPTION_API_KEY", "test-key")
    monkeypatch.setenv("LLM_PRIMARY_MODEL", "heavy-model")
    monkeypatch.setenv("LLM_FALLBACK_MODEL", "fast-model")
    monkeypatch.delenv("LLM_FAST_MODEL", raising=False)
    monkeypatch.delenv("LLM_REASONING_EFFORT", raising=False)
    monkeypatch.setattr(llm, "_client", fake_client)

    _, fast_used = llm.chat_completion(
        [{"role": "user", "content": "scan"}],
        reasoning_effort="none",
        max_completion_tokens=1600,
        prefer_fast=True,
    )
    _, std_used = llm.chat_completion([{"role": "user", "content": "investigate"}])

    assert fast_used == "fast-model"
    assert std_used == "heavy-model"
    assert seen_kwargs[0]["reasoning_effort"] == "none"
    assert seen_kwargs[0]["max_completion_tokens"] == 1600
    assert seen_kwargs[1]["reasoning_effort"] == "low"
    assert seen_kwargs[1]["max_completion_tokens"] == 3072


if __name__ == "__main__":
    print("Checking available models...")
    print(llm.list_available_models())

    print("\nTesting primary model...")
    message, model = llm.chat_completion([
        {"role": "system", "content": "You are a concise technical assistant."},
        {"role": "user", "content": "Explain CPU monitoring in one sentence."},
    ])
    print("Model:", model)
    print("Response:", message.content)
