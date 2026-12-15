from __future__ import annotations

from pathlib import Path

from hypex_bot.state import StateStore


def test_state_save_and_reload(tmp_path: Path) -> None:
    state_path = tmp_path / "nested" / "state.json"
    store = StateStore(state_path)
    assert store.initialized is False

    store.initialized = True
    store.last_poll_unix = 1765780000
    store.channel_id = 1234567890123
    store.ping_target = ""
    store.include_replies = True
    store.include_retweets = False
    store.paused = True
    store.last_error = "temporary error"
    store.set_cached_user_id("HYPEX", "999999")
    store.record_seen(["1000", "1001"])
    store.save()

    reloaded = StateStore(state_path)
    assert reloaded.initialized is True
    assert reloaded.last_seen_id == "1001"
    assert reloaded.seen_ids == ["1000", "1001"]
    assert reloaded.last_poll_unix == 1765780000
    assert reloaded.channel_id == 1234567890123
    assert reloaded.ping_target == ""
    assert reloaded.effective_ping_target("@everyone") == ""
    assert reloaded.effective_include_replies(False) is True
    assert reloaded.effective_include_retweets(True) is False
    assert reloaded.paused is True
    assert reloaded.last_error == "temporary error"
    assert reloaded.get_cached_user_id("@hypex") == "999999"


def test_corrupt_json_recovers_safely(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state_path.write_text("{corrupt json!!!", encoding="utf-8")

    store = StateStore(state_path)
    assert store.initialized is False
    assert store.last_seen_id is None
    assert store.seen_ids == []


def test_snowflake_numeric_comparison_and_pinned_rejection(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state.json")
    store.record_seen(["999"])
    assert store.last_seen_id == "999"

    # Numeric comparison: 1000 > 999 even though "1000" < "999" lexicographically
    assert store.is_unseen("1000") is True

    store.record_seen(["2000"])
    assert store.last_seen_id == "2000"
    # Pinned or older post ID not in seen_ids must still be rejected
    assert store.is_unseen("1500") is False
    assert store.is_unseen("2000") is False
    assert store.is_unseen("2001") is True


def test_seen_ids_cap_trims_oldest(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state.json", max_seen_ids=3)
    store.record_seen(["10", "11", "12", "13", "14"])
    assert store.seen_ids == ["12", "13", "14"]
    assert store.last_seen_id == "14"
