from __future__ import annotations

import logging
import signal
import threading

from .app import configured_service


def main():
    service = configured_service()
    stopped = threading.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: stopped.set())
    while not stopped.is_set():
        try:
            service.schedule_due()
            if not service.run_one():
                stopped.wait(2)
        except Exception as exc:
            logging.error("worker_loop_error category=%s", type(exc).__name__)
            stopped.wait(5)


if __name__ == "__main__":
    main()
