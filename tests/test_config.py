import pytest

from agent.config import ConfigError, Settings

NAMES = ("MAX_USD_PER_INCIDENT", "MAX_FIX_ATTEMPTS", "GRAFANA_URL", "GRAFANA_SERVICE_ACCOUNT_TOKEN", "POLL_SECONDS")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)


def test_default_limits():
    settings = Settings.from_env()
    assert (settings.max_usd_per_incident, settings.max_fix_attempts) == (5, 3)


def test_limits_can_be_changed(monkeypatch):
    monkeypatch.setenv("MAX_USD_PER_INCIDENT", "2.50")
    monkeypatch.setenv("MAX_FIX_ATTEMPTS", "1")
    settings = Settings.from_env()
    assert (settings.max_usd_per_incident, settings.max_fix_attempts) == (2.5, 1)


@pytest.mark.parametrize("name", ["MAX_USD_PER_INCIDENT", "MAX_FIX_ATTEMPTS", "POLL_SECONDS"])
@pytest.mark.parametrize("value", ["0", "-1", "lots", "nan", "inf", "$5"])
def test_a_bad_limit_stops_the_program(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError, match=name):
        Settings.from_env()


def test_the_token_is_never_printed(monkeypatch):
    monkeypatch.setenv("GRAFANA_SERVICE_ACCOUNT_TOKEN", "example-token")
    assert "example-token" not in repr(Settings.from_env())
