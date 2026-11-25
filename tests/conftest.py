"""Tests never reach the real model and never touch the local review store.

- agent.llm loads .env when it is first imported, so removing the key from the environment is not enough:
  get_llm itself is replaced. Tests that need a model pass a fake one explicitly.
- The review store (and the model-call counter kept in it) goes to a temporary file, not store/reviews.sqlite.
- The daily model-call cap is lifted, except in the test that checks the cap.
- Logs are at INFO, so the observability tests can read step lines.
"""
import os
import tempfile

os.environ["REVIEW_DB"] = os.path.join(tempfile.mkdtemp(prefix="claims_desk_tests_"), "reviews.sqlite")
os.environ.setdefault("MODEL_CALLS_PER_DAY", "100000")
os.environ["LOG_LEVEL"] = "INFO"           # observability tests read info lines, whatever the shell sets

import pytest  # noqa: E402

import agent.llm  # noqa: E402


def _no_model(*args, **kwargs):
    raise ValueError("OPENROUTER_API_KEY is not set (tests never call the real model).")


@pytest.fixture(autouse=True)
def block_real_model(monkeypatch):
    monkeypatch.setattr(agent.llm, "get_llm", _no_model)
