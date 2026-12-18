import discord

from bot.discord_app import _is_welcome
from bot.pending import PendingStore
from bot.presentation import (
    BOT_NAME,
    COLOR_ACCENT,
    COLOR_DARK,
    COLOR_ERROR,
    COLOR_GREEN,
    COLOR_WARNING,
    FOOTER,
    NAP_TEXT,
    WELCOME_CONTENT,
    WELCOME_MARKER,
    apply_avatar,
    embed_for_reply,
    nap_embed,
    welcome_embed,
)
from bot.views import AccessView, ConfirmView


class _Child:
    def __init__(self, custom_id):
        self.custom_id = custom_id


class _Row:
    def __init__(self, custom_ids):
        self.children = [_Child(custom_id) for custom_id in custom_ids]


class _Message:
    def __init__(self, custom_ids=(), content=""):
        self.components = [_Row(custom_ids)] if custom_ids else []
        self.content = content


def test_nap_and_welcome_embeds_use_the_brand():
    nap = nap_embed()
    welcome = welcome_embed()
    assert nap.description == NAP_TEXT
    assert "taking a quick nap" in nap.description.lower()
    assert "Just type your issue below, or tap a button 👇" in welcome.description
    assert "Can't log in, or the invite never arrived" in welcome.description
    assert "start fresh" in welcome.description
    assert "account removed" in welcome.description
    assert nap.footer.text == FOOTER
    assert welcome.footer.text == FOOTER
    assert FOOTER == "ProfitBuddy Access Helper • Inner Circle Academy"
    assert nap.author.name == BOT_NAME
    assert welcome.author.name == BOT_NAME
    assert welcome.color.value == COLOR_GREEN
    assert nap.color.value == COLOR_WARNING
    assert embed_for_reply("I resent the ProfitBuddy invite. Check your inbox.").color.value == COLOR_ACCENT
    assert embed_for_reply("Something hiccuped on our side.").color.value == COLOR_ERROR
    assert COLOR_DARK == 0x181C1F


def test_avatar_is_the_bot_avatar_passed_in():
    embed = welcome_embed()
    assert not embed.author.icon_url
    assert embed.thumbnail is None or not embed.thumbnail.url
    url = "https://cdn.discordapp.com/embed/avatars/0.png"
    apply_avatar(embed, url)
    assert embed.author.name == "ProfitBuddy Access Helper"
    assert embed.author.icon_url == url
    assert embed.thumbnail.url == url


def test_access_buttons_are_persistent_and_named():
    view = AccessView()
    assert view.timeout is None
    labels = [child.label for child in view.children]
    custom_ids = [child.custom_id for child in view.children]
    assert labels == ["Fix my access", "Recreate account", "Remove account", "Report a problem"]
    assert custom_ids == ["pb:fix", "pb:recreate", "pb:remove", "pb:report"]
    assert view.children[0].style == discord.ButtonStyle.success
    assert view.children[0].emoji.name == "🔑"
    assert view.children[1].emoji.name == "🔄"
    assert view.children[2].emoji.name == "🗑️"
    assert view.children[3].emoji.name == "🛠️"
    assert view.children[3].row == 1
    assert view.is_persistent()


def test_welcome_marker_matches_the_existing_message():
    assert _is_welcome(_Message(["pb:fix"]))
    assert _is_welcome(_Message(content=WELCOME_CONTENT))
    assert WELCOME_MARKER in WELCOME_CONTENT
    assert not _is_welcome(_Message(["pb:recreate"], content="hello"))
    assert not _is_welcome(_Message())


def test_confirm_buttons_carry_the_token():
    view = ConfirmView("0123456789abcdef")
    custom_ids = [child.custom_id for child in view.children]
    assert custom_ids == ["pb:yes:0123456789abcdef", "pb:no:0123456789abcdef"]


def test_pending_confirm_is_only_for_the_person_who_asked():
    clock = {"now": 0.0}
    store = PendingStore(ttl_seconds=30, clock=lambda: clock["now"])
    token = store.put(user_id="1", email="creator.one@example.com", action="delete")
    assert store.take(token, "2").status == "wrong_user"
    clock["now"] = 30
    assert store.take(token, "1").status == "expired"
    token = store.put(user_id="1", email="creator.one@example.com", action="recreate")
    taken = store.take(token, "1")
    assert taken.status == "ok"
    assert taken.action is not None
    assert taken.action.email == "creator.one@example.com"
    assert taken.action.action == "recreate"
    assert store.take(token, "1").status == "missing"
