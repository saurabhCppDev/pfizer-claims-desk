"""Tests never reach the real model: no key needed, no credit spent.

agent.llm loads .env when it is first imported, so removing the key from the environment is not enough.
Instead get_llm itself is replaced; tests that need a model pass a fake one explicitly.
"""
import pytest

import agent.llm


def _no_model(*args, **kwargs):
    raise ValueError("OPENROUTER_API_KEY is not set (tests never call the real model).")


@pytest.fixture(autouse=True)
def block_real_model(monkeypatch):
    monkeypatch.setattr(agent.llm, "get_llm", _no_model)
