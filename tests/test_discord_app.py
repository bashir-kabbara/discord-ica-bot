from bot.config import Settings
from bot.discord_app import ProfitBuddyBot, build_intents

from tests.helpers import make_handler


def test_message_content_intent_is_requested():
    intents = build_intents()
    assert intents.message_content is True


def test_slash_commands_are_self_service_only():
    handler, _client, _audit = make_handler()
    settings = Settings(
        discord_bot_token="test-discord-token",
        channel_id="123",
        profitbuddy_api_key="test-api-key",
        current_creators_path="current_creators.example.json",
    )
    bot = ProfitBuddyBot(settings, handler)
    names = sorted(command.name for command in bot.tree.get_commands())
    assert names == ["access", "recreate", "remove", "report"]
    assert "invite" not in names
    assert bot.intents.message_content is True
