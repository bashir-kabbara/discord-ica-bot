from bot.ratelimit import RateLimiter


def test_blocks_after_a_few_actions_and_resets():
    clock = {"now": 1000.0}
    limiter = RateLimiter(max_actions=3, window_seconds=600, clock=lambda: clock["now"])
    assert limiter.allow("user-a")
    assert limiter.allow("user-a")
    assert limiter.allow("user-a")
    assert limiter.allow("user-a") is False
    assert limiter.allow("user-b") is True
    clock["now"] += 600
    assert limiter.allow("user-a") is True


def test_would_allow_does_not_record_an_action():
    limiter = RateLimiter(max_actions=1, window_seconds=600, clock=lambda: 0)
    assert limiter.would_allow("user-a") is True
    assert limiter.would_allow("user-a") is True
    assert limiter.allow("user-a") is True
    assert limiter.would_allow("user-a") is False
    assert limiter.allow("user-a") is False
