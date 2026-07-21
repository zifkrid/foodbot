from collections.abc import Callable
from dataclasses import dataclass
import time


@dataclass(frozen=True)
class PlanSelectionSnapshot:
    user_id: int
    recipe_ids: frozenset[int]
    generation: int
    version: int


@dataclass
class _SelectionEntry:
    recipe_ids: set[int]
    expires_at: float
    generation: int
    version: int


class PlanStateService:
    def __init__(
        self,
        *,
        ttl_seconds: float = 30 * 60,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("Plan selection TTL must be positive.")
        self._ttl_seconds = ttl_seconds
        self._clock = clock
        self._entries: dict[int, _SelectionEntry] = {}
        self._next_generation = 0

    def selection(self, user_id: int) -> frozenset[int]:
        entry = self._active_entry(user_id)
        if entry is None:
            return frozenset()
        self._refresh(entry)
        return frozenset(entry.recipe_ids)

    def snapshot(self, user_id: int) -> PlanSelectionSnapshot:
        entry = self._active_entry(user_id)
        if entry is None:
            return PlanSelectionSnapshot(user_id, frozenset(), 0, 0)
        self._refresh(entry)
        return PlanSelectionSnapshot(
            user_id,
            frozenset(entry.recipe_ids),
            entry.generation,
            entry.version,
        )

    def add(self, user_id: int, recipe_id: int) -> frozenset[int]:
        entry = self._entry_for_mutation(user_id)
        if recipe_id not in entry.recipe_ids:
            entry.recipe_ids.add(recipe_id)
            entry.version += 1
        self._refresh(entry)
        return frozenset(entry.recipe_ids)

    def toggle(self, user_id: int, recipe_id: int) -> tuple[frozenset[int], bool]:
        entry = self._entry_for_mutation(user_id)
        if recipe_id in entry.recipe_ids:
            entry.recipe_ids.remove(recipe_id)
            selected = False
        else:
            entry.recipe_ids.add(recipe_id)
            selected = True
        entry.version += 1
        self._refresh(entry)
        return frozenset(entry.recipe_ids), selected

    def discard(self, user_id: int, recipe_id: int) -> frozenset[int]:
        entry = self._active_entry(user_id)
        if entry is None:
            return frozenset()
        if recipe_id in entry.recipe_ids:
            entry.recipe_ids.remove(recipe_id)
            entry.version += 1
        self._refresh(entry)
        return frozenset(entry.recipe_ids)

    def clear(self, user_id: int) -> None:
        self._entries.pop(user_id, None)

    def clear_snapshot(self, snapshot: PlanSelectionSnapshot) -> bool:
        entry = self._active_entry(snapshot.user_id)
        if (
            entry is None
            or entry.generation != snapshot.generation
            or entry.version != snapshot.version
        ):
            return False
        self._entries.pop(snapshot.user_id, None)
        return True

    def _active_entry(self, user_id: int) -> _SelectionEntry | None:
        entry = self._entries.get(user_id)
        if entry is not None and self._clock() >= entry.expires_at:
            self._entries.pop(user_id, None)
            return None
        return entry

    def _entry_for_mutation(self, user_id: int) -> _SelectionEntry:
        entry = self._active_entry(user_id)
        if entry is None:
            self._next_generation += 1
            entry = _SelectionEntry(
                set(),
                self._clock() + self._ttl_seconds,
                self._next_generation,
                1,
            )
            self._entries[user_id] = entry
        return entry

    def _refresh(self, entry: _SelectionEntry) -> None:
        entry.expires_at = self._clock() + self._ttl_seconds


plan_state_service = PlanStateService()
