class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_selection_views_are_immutable_copies_and_mutations_are_atomic() -> None:
    from app.services.plan_state_service import PlanStateService

    service = PlanStateService(ttl_seconds=30.0, clock=lambda: 100.0)

    assert service.add(7, 12) == frozenset({12})
    first = service.selection(7)
    assert first == frozenset({12})
    assert service.toggle(7, 12) == (frozenset(), False)
    assert first == frozenset({12})
    assert service.toggle(7, 14) == (frozenset({14}), True)


def test_selection_ttl_refresh_expiration_and_clear_are_deterministic() -> None:
    from app.services.plan_state_service import PlanStateService

    clock = Clock()
    service = PlanStateService(ttl_seconds=10.0, clock=clock)
    service.add(1, 10)

    clock.now = 109.0
    assert service.selection(1) == frozenset({10})
    clock.now = 118.0
    assert service.selection(1) == frozenset({10})
    clock.now = 129.0
    assert service.selection(1) == frozenset()

    service.add(1, 11)
    service.clear(1)
    assert service.selection(1) == frozenset()


def test_clear_snapshot_does_not_erase_a_newer_selection() -> None:
    from app.services.plan_state_service import PlanStateService

    service = PlanStateService(ttl_seconds=30.0, clock=lambda: 100.0)
    service.add(3, 20)
    snapshot = service.snapshot(3)
    service.add(3, 21)

    assert service.clear_snapshot(snapshot) is False
    assert service.selection(3) == frozenset({20, 21})

    current = service.snapshot(3)
    assert service.clear_snapshot(current) is True
    assert service.selection(3) == frozenset()
