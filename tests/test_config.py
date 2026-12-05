import logging

import pytest

from bot.__main__ import _RedactFilter
from bot.config import DEFAULT_ANTHROPIC_MODEL, ConfigError, load_dotenv, load_settings


def _env(**overrides):
    base = {
        "DISCORD_BOT_TOKEN": "test-discord-token",
        "DISCORD_CHANNEL_ID": "123",
        "PROFITBUDDY_API_KEY": "test-api-key",
        "CURRENT_CREATORS_PATH": "/data/current_creators.json",
    }
    base.update(overrides)
    return base


def test_load_settings_reads_required_and_optional():
    settings = load_settings(
        _env(
            DISCORD_LOG_CHANNEL_ID="456",
            DISCORD_GUILD_ID="789",
            AUDIT_LOG_PATH="/data/audit.jsonl",
            RATE_LIMIT_MAX="4",
            RATE_LIMIT_WINDOW_SECONDS="120",
        )
    )
    assert settings.channel_id == "123"
    assert settings.log_channel_id == "456"
    assert settings.guild_id == "789"
    assert settings.audit_log_path == "/data/audit.jsonl"
    assert settings.rate_limit_max == 4
    assert settings.rate_limit_window_seconds == 120
    assert settings.profitbuddy_api_key == "test-api-key"
    assert "python-urllib" not in settings.user_agent.lower()


def test_missing_variable_names_the_variable_only():
    env = _env()
    del env["DISCORD_BOT_TOKEN"]
    with pytest.raises(ConfigError) as caught:
        load_settings(env)
    assert "DISCORD_BOT_TOKEN" in str(caught.value)
    assert "test-api-key" not in str(caught.value)


def test_api_key_must_not_be_a_file_path():
    with pytest.raises(ConfigError) as caught:
        load_settings(_env(PROFITBUDDY_API_KEY="/tmp/not-the-key"))
    message = str(caught.value)
    assert "file path" in message
    assert "/tmp/not-the-key" not in message
    assert ("profitbuddy_" + "key") not in message


def test_channel_id_must_be_numeric():
    with pytest.raises(ConfigError):
        load_settings(_env(DISCORD_CHANNEL_ID="general"))


def test_default_urllib_user_agent_is_rejected():
    with pytest.raises(ConfigError):
        load_settings(_env(PROFITBUDDY_USER_AGENT="Python-urllib/3.12"))


def test_log_filter_strips_secrets_from_messages_and_tracebacks(caplog):
    logger = logging.getLogger("redact-test")
    redact = _RedactFilter(("super-secret-key",))
    logger.addFilter(redact)
    try:
        with caplog.at_level(logging.INFO, logger="redact-test"):
            try:
                raise RuntimeError("super-secret-key")
            except RuntimeError:
                logger.exception("boom")
            logger.info("header super-secret-key tail")
    finally:
        logger.removeFilter(redact)
    assert "super-secret-key" not in caplog.text
    assert "***" in caplog.text


def test_anthropic_settings_are_optional_and_redacted():
    settings = load_settings(_env())
    assert settings.anthropic_api_key is None
    assert settings.anthropic_model == DEFAULT_ANTHROPIC_MODEL
    configured = load_settings(
        _env(ANTHROPIC_API_KEY="test-anthropic-key", ANTHROPIC_MODEL="  claude-haiku-4-5  ")
    )
    assert configured.anthropic_api_key == "test-anthropic-key"
    assert configured.anthropic_model == "claude-haiku-4-5"
    assert "test-anthropic-key" in configured.secrets
    blank = load_settings(_env(ANTHROPIC_API_KEY="  ", ANTHROPIC_MODEL=""))
    assert blank.anthropic_api_key is None
    assert blank.anthropic_model == DEFAULT_ANTHROPIC_MODEL


def test_dotenv_does_not_override_real_environment(tmp_path):
    path = tmp_path / ".env"
    path.write_text(
        'DISCORD_BOT_TOKEN=from-file\nOTHER_KEY="from-file"\n# comment\nexport EXTRA=1\n',
        encoding="utf-8",
    )
    env = {"DISCORD_BOT_TOKEN": "already"}
    load_dotenv(str(path), env)
    assert env["DISCORD_BOT_TOKEN"] == "already"
    assert env["OTHER_KEY"] == "from-file"
    assert env["EXTRA"] == "1"
