from bot.pending import PendingStore
from bot.presentation import FOOTER, NAP_TEXT, nap_embed, welcome_embed
from bot.views import AccessView, ConfirmView


def test_nap_and_welcome_embeds_use_the_brand_footer():
    nap = nap_embed()
    welcome = welcome_embed()
    assert nap.description == NAP_TEXT
    assert "Just tell me what's wrong in plain words, or tap a button." in welcome.description
    assert nap.footer.text == FOOTER
    assert welcome.footer.text == FOOTER
    assert FOOTER == "Inner Circle Academy • ProfitBuddy help"


def test_access_buttons_are_persistent_and_named():
    view = AccessView()
    assert view.timeout is None
    labels = [child.label for child in view.children]
    custom_ids = [child.custom_id for child in view.children]
    assert labels == ["Fix my access", "Recreate account", "Remove account"]
    assert custom_ids == ["pb:fix", "pb:recreate", "pb:remove"]
    assert view.is_persistent()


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
