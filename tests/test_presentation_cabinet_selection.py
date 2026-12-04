"""Local bot selection changes must never touch presentation or production DBs."""
import json

import pytest


def store_at(tmp_path):
    from telegramBot.presentation_cabinets import CabinetSelection
    return CabinetSelection(tmp_path)


def test_single_removal_persists_and_is_user_scoped(tmp_path):
    store = store_at(tmp_path)
    initial = store.active(101)
    token = store.prepare(101, "showcase")
    assert store.active(101) == initial
    assert store.confirm(101, token) == ("showcase",)
    assert store.active(101) == ("showcase_linen", "showcase_travel")
    assert store.active(202) == initial
    assert store_at(tmp_path).active(101) == store.active(101)


def test_all_removal_and_restore_are_explicit(tmp_path):
    store = store_at(tmp_path)
    initial = store.active(101)
    token = store.prepare(101, "all")
    assert store.active(101) == initial
    assert store.confirm(101, token) == initial
    assert store.active(101) == ()
    assert store_at(tmp_path).active(101) == ()
    store.restore(101)
    assert store.active(101) == initial


def test_confirmations_are_one_time_private_cancelable_and_bound_to_scope(tmp_path):
    store = store_at(tmp_path)
    initial = store.active(101)
    first = store.prepare(101, "showcase")
    assert store.confirm(202, first) is None
    assert store.confirm(101, "invalid") is None
    assert store.confirm(101, "неверный-токен") is None
    second = store.prepare(101, "showcase_linen")
    assert store.confirm(101, first) is None
    store.cancel(101)
    assert store.confirm(101, second) is None
    assert store.active(101) == initial
    last = store.prepare(101, "showcase")
    assert store.confirm(101, last) == ("showcase",)
    assert store.confirm(101, last) is None
    assert store.prepare(101, "showcase") is None
    assert store.prepare(101, "22") is None


def test_confirmation_expiry_and_restart_invalidate_pending_requests(tmp_path, monkeypatch):
    from telegramBot import presentation_cabinets as app
    clock = [1000.0]
    monkeypatch.setattr(app.time, "monotonic", lambda: clock[0])
    store = store_at(tmp_path)
    initial = store.active(101)
    token = store.prepare(101, "all")
    clock[0] += 301
    assert store.confirm(101, token) is None
    assert store.active(101) == initial
    token = store.prepare(101, "all")
    assert store_at(tmp_path).confirm(101, token) is None


def test_write_failure_does_not_report_success_or_lose_retry(tmp_path, monkeypatch):
    store = store_at(tmp_path)
    initial = store.active(101)
    token = store.prepare(101, "showcase")
    save = store._save
    monkeypatch.setattr(store, "_save", lambda *args: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        store.confirm(101, token)
    assert store.active(101) == initial
    monkeypatch.setattr(store, "_save", save)
    assert store.confirm(101, token) == ("showcase",)


@pytest.mark.parametrize("user_id", [0, -1, True, "../escape"])
def test_invalid_user_ids_cannot_become_file_paths(tmp_path, user_id):
    with pytest.raises(ValueError):
        store_at(tmp_path).active(user_id)


def test_invalid_saved_state_is_not_silently_reset(tmp_path):
    store = store_at(tmp_path)
    store.confirm(101, store.prepare(101, "showcase"))
    path = next(tmp_path.glob("*.json"))
    path.write_text(json.dumps({"hidden": ["not-a-store"]}))
    with pytest.raises(ValueError):
        store.active(101)
