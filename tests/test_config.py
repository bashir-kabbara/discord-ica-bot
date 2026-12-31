import logging

import pytest

from bot.__main__ import _RedactFilter
from bot.config import (
    BOT_MODE_AFFILIATE,
    BOT_MODE_PROFITBUDDY,
    BOT_MODE_SIDECHAT,
    DEFAULT_AFFILIATE_CHANNEL_ID,
    DEFAULT_SIDESHIFT_API_BASE_URL,
    DEFAULT_ANTHROPIC_MODEL,
    ConfigError,
    load_dotenv,
    load_settings,
)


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


def _affiliate_env(**overrides):
    base = {
        "BOT_MODE": "affiliate",
        "DISCORD_BOT_TOKEN": "test-discord-token",
        "CURRENT_CREATORS_PATH": "/data/current_creators.json",
    }
    base.update(overrides)
    return base


def test_default_mode_is_profitbuddy_and_ignores_affiliate_settings():
    settings = load_settings(_env())
    assert settings.bot_mode == BOT_MODE_PROFITBUDDY
    url = "https://script.example/macros/s/deploy/exec?key=super-secret-key"
    explicit = load_settings(
        _env(
            BOT_MODE="ProfitBuddy",
            AFFILIATE_CHANNEL_ID="not-a-channel",
            AFFILIATE_LOOKUP_URL=url,
        )
    )
    assert explicit.bot_mode == BOT_MODE_PROFITBUDDY
    assert explicit.affiliate_lookup_url is None
    assert explicit.channel_id == "123"
    assert url not in explicit.secrets
    assert "super-secret-key" not in explicit.secrets


def test_affiliate_mode_does_not_need_profitbuddy_or_anthropic_keys():
    url = "https://script.example/macros/s/deploy/exec?key=super-secret-key"
    settings = load_settings(
        _affiliate_env(
            BOT_MODE="Affiliate",
            AFFILIATE_LOOKUP_URL=f"  {url}  ",
            AFFILIATE_CHANNEL_ID=" 42 ",
            DISCORD_GUILD_ID="1577755767942029432",
            PROFITBUDDY_API_KEY="/tmp/not-the-key",
            ANTHROPIC_API_KEY="test-anthropic-key",
            DISCORD_CHANNEL_ID="general",
            RATE_LIMIT_MAX="0",
        )
    )
    assert settings.bot_mode == BOT_MODE_AFFILIATE
    assert settings.profitbuddy_api_key == ""
    assert settings.channel_id == ""
    assert settings.anthropic_api_key is None
    assert settings.affiliate_channel_id == "42"
    assert settings.affiliate_lookup_url == url
    assert settings.guild_id == "1577755767942029432"
    assert url in settings.secrets
    assert "test-anthropic-key" not in settings.secrets
    assert "/tmp/not-the-key" not in settings.secrets

    defaults = load_settings(_affiliate_env())
    assert defaults.affiliate_channel_id == DEFAULT_AFFILIATE_CHANNEL_ID
    assert defaults.affiliate_channel_id == "1582419838486188032"
    assert defaults.affiliate_lookup_url is None

    blank = load_settings(_affiliate_env(AFFILIATE_LOOKUP_URL="  "))
    assert blank.affiliate_lookup_url is None

    with pytest.raises(ConfigError) as caught:
        load_settings(_affiliate_env(AFFILIATE_CHANNEL_ID="get-personal-affiliate-link"))
    assert "AFFILIATE_CHANNEL_ID" in str(caught.value)
    assert "get-personal-affiliate-link" not in str(caught.value)

    with pytest.raises(ConfigError) as missing_token:
        load_settings(_affiliate_env(DISCORD_BOT_TOKEN=""))
    assert "DISCORD_BOT_TOKEN" in str(missing_token.value)
    with pytest.raises(ConfigError) as missing_list:
        env = _affiliate_env()
        del env["CURRENT_CREATORS_PATH"]
        load_settings(env)
    assert "CURRENT_CREATORS_PATH" in str(missing_list.value)
    with pytest.raises(ConfigError) as bad_mode:
        load_settings(_env(BOT_MODE="both"))
    assert "BOT_MODE" in str(bad_mode.value)


def _sidechat_env(**overrides):
    base = {
        "BOT_MODE": "sidechat",
        "DISCORD_BOT_TOKEN": "test-discord-token",
        "CURRENT_CREATORS_PATH": "/data/current_creators.json",
        "SIDECHAT_CHANNEL_ID": "222333444555666777",
        "SIDESHIFT_API_KEY": "sspk_live_test_key_not_real",
    }
    base.update(overrides)
    return base


def test_sidechat_mode_does_not_need_profitbuddy_or_affiliate_keys():
    settings = load_settings(
        _sidechat_env(
            BOT_MODE="Sidechat",
            PROFITBUDDY_API_KEY="/tmp/not-the-key",
            AFFILIATE_LOOKUP_URL="https://script.example/exec?key=super-secret-key",
            ANTHROPIC_API_KEY="test-anthropic-key",
            DISCORD_CHANNEL_ID="general",
        )
    )
    assert settings.bot_mode == BOT_MODE_SIDECHAT
    assert settings.profitbuddy_api_key == ""
    assert settings.affiliate_lookup_url is None
    assert settings.sidechat_channel_id == "222333444555666777"
    assert settings.sideshift_api_key == "sspk_live_test_key_not_real"
    assert settings.sideshift_api_base_url == DEFAULT_SIDESHIFT_API_BASE_URL
    assert settings.sidechat_skip_allowlist is False
    assert "sspk_live_test_key_not_real" in settings.secrets
    assert "super-secret-key" not in settings.secrets

    skipped = load_settings(
        _sidechat_env(
            SIDECHAT_SKIP_ALLOWLIST="true",
            CURRENT_CREATORS_PATH="",
            DISCORD_GUILD_ID="1585055835351031840",
            SIDECHAT_BANNER="assets/rbc_sidechat_banner.jpg",
            REPORT_BUTTON="false",
            SIDECHAT_CONTACT_CHANNEL_ID="1585334636119199875",
        )
    )
    assert skipped.sidechat_skip_allowlist is True

    with pytest.raises(ConfigError) as missing_key:
        load_settings(_sidechat_env(SIDESHIFT_API_KEY=""))
    assert "SIDESHIFT_API_KEY" in str(missing_key.value)
    with pytest.raises(ConfigError) as path_key:
        load_settings(_sidechat_env(SIDESHIFT_API_KEY="/tmp/not-the-key"))
    assert "file path" in str(path_key.value)
    assert "/tmp/not-the-key" not in str(path_key.value)
    with pytest.raises(ConfigError) as missing_channel:
        env = _sidechat_env()
        del env["SIDECHAT_CHANNEL_ID"]
        load_settings(env)
    assert "SIDECHAT_CHANNEL_ID" in str(missing_channel.value)
    with pytest.raises(ConfigError) as bad_channel:
        load_settings(_sidechat_env(SIDECHAT_CHANNEL_ID="sidechat"))
    assert "SIDECHAT_CHANNEL_ID" in str(bad_channel.value)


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
