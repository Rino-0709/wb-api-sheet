from services import scheduler as scheduler_service


def test_first_ten_clients_share_first_slot(monkeypatch) -> None:
    monkeypatch.setattr(scheduler_service.settings, "scheduler_batch_size", 10)
    monkeypatch.setattr(scheduler_service.settings, "scheduler_batch_interval_minutes", 10)
    monkeypatch.setattr(scheduler_service.settings, "scheduler_base_minute", 30)

    assert [scheduler_service._batch_offset_minutes(i) for i in range(10)] == [30] * 10


def test_each_next_ten_clients_move_by_ten_minutes(monkeypatch) -> None:
    monkeypatch.setattr(scheduler_service.settings, "scheduler_batch_size", 10)
    monkeypatch.setattr(scheduler_service.settings, "scheduler_batch_interval_minutes", 10)
    monkeypatch.setattr(scheduler_service.settings, "scheduler_base_minute", 30)

    assert scheduler_service._batch_offset_minutes(10) == 40
    assert scheduler_service._batch_offset_minutes(19) == 40
    assert scheduler_service._batch_offset_minutes(20) == 50
