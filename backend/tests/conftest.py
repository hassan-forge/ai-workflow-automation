import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.deps import Deps, build_deps
from app.engine.runner import Runner
from app.llm.fake_provider import FakeModel
from app.main import create_app
from app.workflows import REGISTRY


class Clock:
    """A clock the test moves by hand, so retries can be tested without sleeping."""

    def __init__(self, start: float = 1_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        database_path=str(tmp_path / "test.db"),
        llm_provider="fake",
        webhook_secret="test-secret",
        dry_run=True,
        run_worker_inline=False,
        max_attempts=3,
        backoff_base_seconds=2,
        backoff_max_seconds=60,
    )


@pytest.fixture
def deps(settings) -> Deps:
    return build_deps(settings, model=FakeModel())


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def runner(deps, clock) -> Runner:
    # rng=1.0 makes the jittered delay its maximum, so tests know exactly when a retry is due.
    return Runner(REGISTRY, deps, clock=clock, rng=lambda: 1.0)


@pytest.fixture
def client(settings, deps) -> TestClient:
    with TestClient(create_app(settings, deps)) as c:
        yield c
