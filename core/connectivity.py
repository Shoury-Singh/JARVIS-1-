"""Low-traffic internet connectivity monitoring for hybrid routing."""

from __future__ import annotations

import threading
from collections.abc import Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class ConnectivityMonitor:
    PROBE_URL = "https://www.google.com/generate_204"

    def __init__(
        self,
        *,
        interval_seconds: float = 10.0,
        timeout_seconds: float = 3.0,
        probe: Callable[[], bool] | None = None,
    ) -> None:
        if interval_seconds < 3 or timeout_seconds <= 0 or timeout_seconds >= interval_seconds:
            raise ValueError("Connectivity timing must use a 3+ second interval and shorter positive timeout.")
        self._interval = interval_seconds
        self._timeout = timeout_seconds
        self._probe = probe or self._probe_internet
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._online: bool | None = None
        self._thread: threading.Thread | None = None

    @property
    def online(self) -> bool | None:
        with self._lock:
            return self._online

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._monitor_loop,
            daemon=True,
            name="jarvis-connectivity-monitor",
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self._timeout + 1)
            self._thread = None

    def check_now(self) -> bool:
        try:
            online = bool(self._probe())
        except (OSError, TimeoutError, URLError, HTTPError):
            online = False
        with self._lock:
            self._online = online
        return online

    def _monitor_loop(self) -> None:
        while not self._stop.is_set():
            self.check_now()
            self._stop.wait(self._interval)

    def _probe_internet(self) -> bool:
        request = Request(
            self.PROBE_URL,
            headers={
                "Accept": "*/*",
                "Cache-Control": "no-cache",
                "User-Agent": "JARVIS-connectivity-check/1.0",
            },
        )
        try:
            with urlopen(request, timeout=self._timeout) as response:
                return response.status in {200, 204}
        except (HTTPError, URLError, OSError, TimeoutError):
            return False
