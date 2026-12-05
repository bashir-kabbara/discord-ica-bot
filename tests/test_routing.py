from bot.routing import accepts_context, format_public_reply


def test_threads_under_the_configured_channel():
    assert accepts_context(
        author_is_bot=False,
        is_dm=False,
        channel_id=99,
        configured_channel_id="42",
        parent_channel_id=42,
    )
    assert not accepts_context(
        author_is_bot=False,
        is_dm=False,
        channel_id=99,
        configured_channel_id="42",
        parent_channel_id=7,
    )
    assert not accepts_context(
        author_is_bot=True,
        is_dm=False,
        channel_id=99,
        configured_channel_id="42",
        parent_channel_id=42,
    )


def test_only_the_configured_channel():
    assert accepts_context(
        author_is_bot=False, is_dm=False, channel_id=42, configured_channel_id="42"
    )
    assert not accepts_context(
        author_is_bot=False, is_dm=False, channel_id=7, configured_channel_id="42"
    )
    assert not accepts_context(
        author_is_bot=False, is_dm=True, channel_id=42, configured_channel_id="42"
    )
    assert not accepts_context(
        author_is_bot=True, is_dm=False, channel_id=42, configured_channel_id="42"
    )
    assert not accepts_context(
        author_is_bot=False, is_dm=False, channel_id=None, configured_channel_id="42"
    )


def test_public_reply_mentions_the_user_and_stays_short():
    assert format_public_reply("<@15>", "I resent the invite.") == "<@15> I resent the invite."
    long = format_public_reply("<@15>", "x" * 3000)
    assert len(long) <= 2000
    assert long.startswith("<@15> ")
