"""Queue worker. Runs inside the API process by default, or on its own:

python -m app.worker
"""

import logging
import signal
import threading

from app.config import Settings, get_settings
from app.deps import Deps, build_deps
from app.engine.runner import Runner
from app.workflows import REGISTRY

log = logging.getLogger("automation.worker")


class Worker:
    def __init__(self, deps: Deps) -> None:
        self.deps = deps
        self.runner = Runner(REGISTRY, deps)
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None

    def loop(self) -> None:
        settings = self.deps.settings
        recovered = self.deps.db.requeue_stale(settings.run_lease_seconds)
        if recovered:
            log.warning("requeued %s runs left running by a previous worker", recovered)
        while not self.stop_event.is_set():
            try:
                ran = self.runner.run_once()
            except Exception:  # noqa: BLE001 - keep the worker alive, the run is already logged
                log.exception("worker iteration failed")
                ran = None
            if ran is None:
                self.stop_event.wait(settings.worker_poll_seconds)

    def start(self) -> None:
        self.thread = threading.Thread(target=self.loop, name="worker", daemon=True)
        self.thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout)


def main(settings: Settings | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    worker = Worker(build_deps(settings or get_settings()))

    def _stop(*_: object) -> None:
        log.info("stopping after the current run")
        worker.stop_event.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    log.info("worker started")
    worker.loop()


if __name__ == "__main__":
    main()
