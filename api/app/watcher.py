"""Automatyczne sprawdzanie KSeF.

KSeF nie wysyła powiadomień o nowych fakturach, więc trzeba go pytać.
Ministerstwo zaleca odstęp co najmniej 15 minut.
"""

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

INTERVAL = timedelta(minutes=15).total_seconds()

log = logging.getLogger("uvicorn.error")


def first_delay(last_sync: datetime | None) -> float:
    """Restart usługi nie skraca odstępu między zapytaniami."""
    if last_sync is None:
        return 0
    return min(INTERVAL, max(0, INTERVAL - (datetime.now(UTC) - last_sync).total_seconds()))


def watch(stop: threading.Event, last_sync: Callable, sync: Callable) -> None:
    delay = None
    while True:
        try:
            if delay is None:
                delay = first_delay(last_sync())
            if stop.wait(delay):
                return
            delay = INTERVAL
            result = sync()
            delay = max(INTERVAL, result.retry_after or 0)
            if result.fetched:
                log.info("Nowe faktury z KSeF: %s", result.fetched)
        except Exception as error:  # pętla ma przetrwać każdą awarię, także bazy
            delay = INTERVAL
            log.warning("Automatyczna synchronizacja nie powiodła się: %s", getattr(error, "detail", error))
