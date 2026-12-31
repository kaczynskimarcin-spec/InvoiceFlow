from datetime import UTC, datetime, timedelta

from app.sync import SyncResult
from app.watcher import INTERVAL, first_delay, watch


class Stop:
    """Zamiast czekać zapisuje długość przerw i kończy po ustalonej liczbie."""

    def __init__(self, rounds: int):
        self.rounds, self.delays = rounds, []

    def wait(self, delay: float) -> bool:
        self.delays.append(delay)
        return len(self.delays) > self.rounds


def test_restart_keeps_the_interval():
    assert first_delay(None) == 0
    assert first_delay(datetime.now(UTC) - timedelta(hours=1)) == 0
    assert 0 < first_delay(datetime.now(UTC) - timedelta(minutes=5)) <= INTERVAL - 300


def test_survives_failures_and_respects_ksef_limit():
    outcomes = iter([RuntimeError("awaria"), SyncResult(complete=False, retry_after=3000), SyncResult(fetched=1)])

    def sync():
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    stop = Stop(rounds=3)
    watch(stop, lambda: None, sync)
    assert stop.delays == [0, INTERVAL, 3000, INTERVAL]
