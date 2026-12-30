"""The memory guard around the frozen runner. The memory and the model server are fake."""

import json
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import guarded_run
import v2_eval
from guarded_run import GB, Guard, GuardedGenerator, Memory
from spend_ledger import Ledger, Stop
from test_v2_eval import scripted

GOOD = Memory(pressure=1, available=10 * GB, swap=1 * GB)
CRITICAL = Memory(pressure=4, available=1 * GB, swap=1 * GB)


@pytest.fixture
def ledger(tmp_path: Path) -> Ledger:
    return Ledger.read(tmp_path / "ledger.jsonl")


def generator(ledger: Ledger, read: Callable[[], Memory], size: int = 20) -> GuardedGenerator:
    names = {c["question"]: c["id"] for c in v2_eval.load_cases() if c["id"] in v2_eval.SMOKE}
    model = scripted(v2_eval.references(), names)
    guard = Guard(GOOD, read, ledger.path.parent / "resources.csv")
    return GuardedGenerator(model, ledger, v2_eval.check_frozen(), guard, size)


def sent(ledger: Ledger) -> list[str]:
    return [e["id"] for e in Ledger.read(ledger.path).of("reserved")]


def test_critical_memory_stops_before_a_request_and_nothing_is_repeated(ledger: Ledger) -> None:
    readings = [GOOD, GOOD, CRITICAL]
    first = generator(ledger, lambda: readings.pop(0) if len(readings) > 1 else readings[0])
    stopped = v2_eval.run_stage(first, "smoke")
    assert stopped == "the memory pressure is critical, so nothing more was sent"
    # The third case was not reserved, so it is not lost.
    assert sent(ledger) == list(v2_eval.SMOKE[:2])
    before = ledger.path.read_bytes()
    assert v2_eval.run_stage(generator(ledger, lambda: CRITICAL), "smoke") is not None
    assert ledger.path.read_bytes() == before

    assert v2_eval.run_stage(generator(ledger, lambda: GOOD), "smoke") is None
    assert sent(ledger) == list(v2_eval.SMOKE)
    assert ledger.path.read_bytes().startswith(before)
    assert len(ledger.of("result")) == len(ledger.of("finished")) == 4


def test_a_batch_has_a_limit_and_the_next_one_continues(ledger: Ledger) -> None:
    for count in (3, 4):
        stopped = v2_eval.run_stage(generator(ledger, lambda: GOOD, size=3), "smoke")
        assert len(sent(ledger)) == count
        assert stopped == ("the batch is complete" if count == 3 else None)
    assert sent(ledger) == list(v2_eval.SMOKE)


def test_a_critical_moment_during_a_request_stops_the_next_one(ledger: Ledger) -> None:
    guarded = generator(ledger, lambda: GOOD)
    guarded.guard.read = lambda: CRITICAL
    guarded.guard.look("watch")
    guarded.guard.read = lambda: GOOD  # It was critical only for a moment.
    assert "critical" in str(v2_eval.run_stage(guarded, "smoke")) and sent(ledger) == []


def test_the_watcher_looks_by_itself(tmp_path: Path) -> None:
    guard = Guard(GOOD, lambda: CRITICAL, tmp_path / "resources.csv")
    with guard.watching(seconds=0.001):
        for _ in range(1000):
            if guard.problem:
                break
            guarded_run.threading.Event().wait(0.005)
    assert guard.problem == "the memory pressure is critical"
    assert ",watch,4," in (tmp_path / "resources.csv").read_text()


def test_growing_swap_and_an_unknown_state_also_stop(tmp_path: Path) -> None:
    def unreadable() -> Memory:
        raise Stop("the memory could not be read")

    grown = Memory(pressure=1, available=10 * GB, swap=GOOD.swap + guarded_run.SWAP_GROWTH)
    guard = Guard(GOOD, lambda: grown, tmp_path / "resources.csv")
    guard.look("x")
    assert guard.problem is None
    guard.read = lambda: Memory(1, 10 * GB, grown.swap + 1)
    guard.look("x")
    assert guard.problem == "swap grew by more than 1 GB"
    unknown = Guard(GOOD, unreadable, tmp_path / "resources.csv")
    unknown.look("x")
    assert unknown.problem == "the memory could not be read"


def test_the_model_is_loaded_only_with_enough_memory(tmp_path: Path) -> None:
    path = tmp_path / "memory-baseline.json"
    with pytest.raises(Stop, match='run "memory"'):
        guarded_run.load_baseline(path)
    for bad in (CRITICAL, Memory(2, 10 * GB, 0), Memory(1, 9 * GB - 1, 0)):
        with pytest.raises(Stop, match="do not load"):
            guarded_run.save_baseline(path, bad)
        with pytest.raises(Stop, match="not good enough"):
            guarded_run.load_baseline(path)
    guarded_run.save_baseline(path, GOOD)
    assert guarded_run.load_baseline(path) == GOOD
    old = json.loads(path.read_text()) | {
        "at": (datetime.now(UTC) - timedelta(hours=3)).isoformat()
    }
    path.write_text(json.dumps(old))
    with pytest.raises(Stop, match="too old"):
        guarded_run.load_baseline(path)


@pytest.mark.skipif(sys.platform != "darwin", reason="reads macOS values")
def test_the_values_of_this_mac_can_be_read() -> None:
    now = guarded_run.read_memory()
    assert now.pressure in (1, 2, 4) and now.available > 0 and now.swap >= 0


def test_an_unreadable_system_is_a_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(guarded_run, "_output", lambda *_: "nonsense")
    with pytest.raises(Stop, match="could not be read"):
        guarded_run.read_memory()
