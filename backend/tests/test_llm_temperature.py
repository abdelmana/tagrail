"""Temperature probe: models that reject `temperature` get it dropped, other failures are not cached."""
from app.ai import llm


class _Client:
    def __init__(self, error: Exception | None):
        self.error, self.calls = error, 0

    def converse(self, **kw):
        self.calls += 1
        assert kw["inferenceConfig"]["maxTokens"] == 1
        if self.error:
            raise self.error
        return {}


def test_temperature_probe(monkeypatch):
    monkeypatch.setattr(llm, "_TEMPERATURE_OK", {})
    ok = _Client(None)
    assert llm._accepts_temperature(ok, "m-old") is True
    assert llm._accepts_temperature(ok, "m-old") is True
    assert ok.calls == 1  # cached

    rejected = _Client(Exception("ValidationException: temperature is deprecated for this model"))
    assert llm._accepts_temperature(rejected, "m-new") is False
    assert llm._accepts_temperature(rejected, "m-new") is False
    assert rejected.calls == 1

    flaky = _Client(Exception("ThrottlingException"))
    assert llm._accepts_temperature(flaky, "m-x") is True
    assert llm._accepts_temperature(flaky, "m-x") is True
    assert flaky.calls == 2  # not cached
