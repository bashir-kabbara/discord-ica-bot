import logging

import pytest

from bot.__main__ import _RedactFilter
from bot.config import (
    BOT_MODE_AFFILIATE,
    BOT_MODE_BROADCAST,
    BOT_MODE_PROFITBUDDY,
    BOT_MODE_SIDECHAT,
    DEFAULT_AFFILIATE_CHANNEL_ID,
    DEFAULT_SIDESHIFT_API_BASE_URL,
    DEFAULT_ANTHROPIC_MODEL,
    DEFAULT_BROADCAST_CHANNEL_ID,
    DEFAULT_BROADCAST_BATCH_JITTER_SECONDS,
    DEFAULT_BROADCAST_BATCH_PAUSE_SECONDS,
    DEFAULT_BROADCAST_BATCH_SIZE,
    DEFAULT_BROADCAST_DM_DELAY_SECONDS,
    DEFAULT_BROADCAST_DM_JITTER_SECONDS,
    DEFAULT_BROADCAST_EXCLUDED_ROLE_IDS,
    DEFAULT_BROADCAST_GUILD_ID,
    DEFAULT_BROADCAST_POSTER_ID,
    ConfigError,
    load_dotenv,
    load_settings,
    resolve_broadcast_log_path,
    resolve_broadcast_optins_path,
    resolve_broadcast_pending_path,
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


def test_broadcast_mode_is_a_separate_config():
    settings = load_settings(
        {
            "BOT_MODE": "Broadcast",
            "DISCORD_BOT_TOKEN": "test-discord-token",
            "PROFITBUDDY_API_KEY": "/tmp/not-the-key",
            "ANTHROPIC_API_KEY": "test-anthropic-key",
            "AFFILIATE_LOOKUP_URL": "https://script.example/exec?key=super-secret-key",
            "DISCORD_CHANNEL_ID": "general",
            "CURRENT_CREATORS_PATH": "",
            "BROADCAST_LOG_PATH": "logs/broadcast_log.jsonl",
        }
    )
    assert settings.bot_mode == BOT_MODE_BROADCAST
    assert settings.profitbuddy_api_key == ""
    assert settings.channel_id == ""
    assert settings.current_creators_path == ""
    assert settings.anthropic_api_key is None
    assert settings.affiliate_lookup_url is None
    assert "test-anthropic-key" not in settings.secrets
    assert "/tmp/not-the-key" not in settings.secrets
    assert "super-secret-key" not in settings.secrets
    assert settings.broadcast_test_mode is True
    assert settings.broadcast_channel_id == DEFAULT_BROADCAST_CHANNEL_ID == "1583525192737751242"
    assert settings.broadcast_guild_id == DEFAULT_BROADCAST_GUILD_ID == "1577755767942029432"
    assert settings.broadcast_poster_ids == (DEFAULT_BROADCAST_POSTER_ID,)
    assert settings.broadcast_test_recipient_ids == (DEFAULT_BROADCAST_POSTER_ID,)
    assert settings.broadcast_excluded_role_ids == DEFAULT_BROADCAST_EXCLUDED_ROLE_IDS
    assert DEFAULT_BROADCAST_EXCLUDED_ROLE_IDS == (
        "1579886919616041061",
        "1582439061954498640",
    )
    assert settings.broadcast_dm_delay_seconds == DEFAULT_BROADCAST_DM_DELAY_SECONDS == 15.0
    assert settings.broadcast_dm_jitter_seconds == DEFAULT_BROADCAST_DM_JITTER_SECONDS == 10.0
    assert settings.broadcast_batch_size == DEFAULT_BROADCAST_BATCH_SIZE == 10
    assert settings.broadcast_batch_pause_seconds == DEFAULT_BROADCAST_BATCH_PAUSE_SECONDS == 75.0
    assert settings.broadcast_batch_jitter_seconds == DEFAULT_BROADCAST_BATCH_JITTER_SECONDS == 30.0
    assert settings.broadcast_log_path == "logs/broadcast_log.jsonl"
    assert settings.broadcast_pending_path == "logs/broadcast_pending.json"
    assert settings.broadcast_optins_path == "logs/broadcast_optins.json"
    assert settings.broadcast_optin_channel_id is None
    assert settings.broadcast_log_channel_id is None

    live = load_settings(
        {
            "BOT_MODE": "broadcast",
            "DISCORD_BOT_TOKEN": "test-discord-token",
            "BROADCAST_TEST_MODE": "false",
            "BROADCAST_POSTER_IDS": "1481074752406814810, 1579574759614845080, 1481074752406814810",
            "BROADCAST_TEST_RECIPIENT_IDS": "42",
            "BROADCAST_EXCLUDED_ROLE_IDS": "7",
            "BROADCAST_DM_DELAY_SECONDS": "0",
            "BROADCAST_GUILD_ID": "11",
            "DISCORD_GUILD_ID": "22",
            "BROADCAST_CHANNEL_ID": "33",
            "DISCORD_CHANNEL_ID": "44",
            "BROADCAST_LOG_CHANNEL_ID": "55",
            "BROADCAST_LOG_PATH": "custom.jsonl",
            "BROADCAST_PENDING_PATH": "custom-pending.json",
            "BROADCAST_OPTINS_PATH": "custom-optins.json",
            "BROADCAST_OPTIN_CHANNEL_ID": "66",
        }
    )
    assert live.broadcast_test_mode is False
    assert live.broadcast_poster_ids == ("1481074752406814810", "1579574759614845080")
    assert live.broadcast_test_recipient_ids == ("42",)
    assert live.broadcast_excluded_role_ids == ("7",)
    assert live.broadcast_dm_delay_seconds == 0
    assert live.broadcast_guild_id == "11"
    assert live.broadcast_channel_id == "33"
    assert live.channel_id == ""
    assert live.broadcast_log_channel_id == "55"
    assert live.broadcast_pending_path == "custom-pending.json"
    assert live.broadcast_optins_path == "custom-optins.json"
    assert live.broadcast_optin_channel_id == "66"

    from_guild = load_settings(
        {
            "BOT_MODE": "broadcast",
            "DISCORD_BOT_TOKEN": "test-discord-token",
            "DISCORD_GUILD_ID": "1577755767942029432",
            "BROADCAST_LOG_PATH": "custom.jsonl",
        }
    )
    assert from_guild.broadcast_guild_id == "1577755767942029432"

    with pytest.raises(ConfigError) as bad_posters:
        load_settings(
            {
                "BOT_MODE": "broadcast",
                "DISCORD_BOT_TOKEN": "test-discord-token",
                "BROADCAST_POSTER_IDS": "luke",
                "BROADCAST_LOG_PATH": "custom.jsonl",
            }
        )
    assert "BROADCAST_POSTER_IDS" in str(bad_posters.value)
    with pytest.raises(ConfigError):
        load_settings(
            {
                "BOT_MODE": "broadcast",
                "DISCORD_BOT_TOKEN": "test-discord-token",
                "BROADCAST_TEST_MODE": "maybe",
                "BROADCAST_LOG_PATH": "custom.jsonl",
            }
        )
    with pytest.raises(ConfigError):
        load_settings(
            {
                "BOT_MODE": "broadcast",
                "DISCORD_BOT_TOKEN": "test-discord-token",
                "BROADCAST_DM_DELAY_SECONDS": "-1",
                "BROADCAST_LOG_PATH": "custom.jsonl",
            }
        )
    with pytest.raises(ConfigError) as missing_token:
        load_settings({"BOT_MODE": "broadcast", "BROADCAST_LOG_PATH": "custom.jsonl"})
    assert "DISCORD_BOT_TOKEN" in str(missing_token.value)
    with pytest.raises(ConfigError) as bad_optin_channel:
        load_settings(
            {
                "BOT_MODE": "broadcast",
                "DISCORD_BOT_TOKEN": "test-discord-token",
                "BROADCAST_OPTIN_CHANNEL_ID": "alerts",
                "BROADCAST_LOG_PATH": "custom.jsonl",
            }
        )
    assert "BROADCAST_OPTIN_CHANNEL_ID" in str(bad_optin_channel.value)


def test_other_modes_ignore_broadcast_settings():
    settings = load_settings(
        _env(
            BROADCAST_POSTER_IDS="nope",
            BROADCAST_TEST_MODE="definitely-not-a-bool",
            BROADCAST_CHANNEL_ID="content-breakdowns",
        )
    )
    assert settings.bot_mode == BOT_MODE_PROFITBUDDY
    assert settings.channel_id == "123"
    assert settings.broadcast_poster_ids == ()

    affiliate = load_settings(
        _affiliate_env(
            BROADCAST_TEST_MODE="nope",
            BROADCAST_DM_DELAY_SECONDS="-5",
            BROADCAST_POSTER_IDS="luke",
        )
    )
    assert affiliate.bot_mode == BOT_MODE_AFFILIATE
    assert affiliate.affiliate_channel_id == DEFAULT_AFFILIATE_CHANNEL_ID


def test_broadcast_log_path_defaults(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    assert resolve_broadcast_log_path({}, data_dir=str(data)) == str(data / "broadcast_log.jsonl")
    assert resolve_broadcast_log_path({}, data_dir=str(tmp_path / "missing")) == "broadcast_log.jsonl"
    assert resolve_broadcast_log_path({"BROADCAST_LOG_PATH": "  custom.jsonl  "}) == "custom.jsonl"
    assert resolve_broadcast_pending_path({}, "logs/broadcast_log.jsonl") == "logs/broadcast_pending.json"
    assert resolve_broadcast_pending_path({}, "broadcast_log.jsonl") == "broadcast_pending.json"
    assert resolve_broadcast_pending_path({"BROADCAST_PENDING_PATH": "pending.json"}, "logs/x.jsonl") == "pending.json"
    assert resolve_broadcast_optins_path({}, "logs/broadcast_log.jsonl") == "logs/broadcast_optins.json"
    assert resolve_broadcast_optins_path({}, "broadcast_log.jsonl") == "broadcast_optins.json"
    assert resolve_broadcast_optins_path({"BROADCAST_OPTINS_PATH": "optins.json"}, "logs/x.jsonl") == "optins.json"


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
