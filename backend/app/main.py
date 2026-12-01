import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.config import Settings, get_settings
from app.deps import Deps, build_deps
from app.security import InvalidSignature, body_key, verify
from app.worker import Worker
from app.workflows import REGISTRY

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")


def create_app(settings: Settings | None = None, deps: Deps | None = None) -> FastAPI:
    settings = settings or get_settings()
    deps = deps or build_deps(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        worker = Worker(deps) if settings.run_worker_inline else None
        if worker:
            worker.start()
        yield
        if worker:
            worker.stop()

    app = FastAPI(title="AI Workflow Automation", version="0.1.0", lifespan=lifespan)
    app.state.deps = deps
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def admin(x_admin_token: Annotated[str | None, Header()] = None) -> None:
        if settings.admin_token and x_admin_token != settings.admin_token:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "bad or missing X-Admin-Token")

    Admin = Annotated[None, Depends(admin)]

    def workflow_or_404(name: str):
        wf = REGISTRY.get(name)
        if wf is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no workflow named {name!r}")
        return wf

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "ok": True,
            "model": deps.model.name,
            "dry_run": settings.dry_run,
            "workflows": sorted(REGISTRY),
        }

    @app.post("/hooks/{workflow}", status_code=status.HTTP_202_ACCEPTED)
    async def hook(
        workflow: str,
        request: Request,
        x_timestamp: Annotated[str | None, Header()] = None,
        x_signature: Annotated[str | None, Header()] = None,
        idempotency_key: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        """Public entry point. Verifies the signature, stores the event and returns at once.

        The work happens on the queue, so a slow model or CRM never makes the sender time out
        and resend.
        """
        workflow_or_404(workflow)
        body = await request.body()
        try:
            verify(
                settings.webhook_secret,
                x_timestamp,
                x_signature,
                body,
                settings.signature_tolerance_seconds,
                time.time(),
            )
        except InvalidSignature as exc:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
        try:
            payload = await request.json()
        except ValueError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "body is not JSON") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "body must be a JSON object")

        run, created = deps.db.enqueue(workflow, payload, idempotency_key or body_key(body))
        return JSONResponse(
            {"run_id": run["id"], "status": run["status"], "duplicate": not created},
            status_code=status.HTTP_202_ACCEPTED if created else status.HTTP_200_OK,
        )

    @app.get("/workflows")
    def workflows(_: Admin) -> list[dict[str, Any]]:
        return [wf.describe() for wf in REGISTRY.values()]

    class TestEvent(BaseModel):
        sample: str | None = None
        payload: dict[str, Any] | None = None

    @app.post("/workflows/{name}/test", status_code=status.HTTP_202_ACCEPTED)
    def test_event(name: str, event: TestEvent, _: Admin) -> dict[str, Any]:
        """Enqueue a sample or custom payload from the dashboard, skipping the signature."""
        wf = workflow_or_404(name)
        payload = event.payload
        if payload is None:
            if not event.sample or event.sample not in wf.samples:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST, f"pick a sample: {sorted(wf.samples)}"
                )
            payload = wf.samples[event.sample]
        # Each test click is a new event, so it gets its own key.
        run, _ = deps.db.enqueue(name, payload, idempotency_key=f"test:{time.time_ns()}")
        return {"run_id": run["id"], "status": run["status"]}

    @app.get("/runs")
    def runs(
        _: Admin,
        status_filter: Annotated[str | None, Query(alias="status")] = None,
        workflow: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        return deps.db.list_runs(status_filter, workflow, min(max(limit, 1), 200))

    @app.get("/runs/{run_id}")
    def run_detail(run_id: str, _: Admin) -> dict[str, Any]:
        run = deps.db.get_run(run_id)
        if run is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
        children = [r for r in deps.db.list_runs(limit=200) if r.get("parent_run_id") == run_id]
        return {
            **run,
            "steps": deps.db.list_steps(run_id),
            "outbox": deps.db.list_outbox(run_id),
            "children": [
                {"id": c["id"], "workflow": c["workflow"], "status": c["status"]} for c in children
            ],
        }

    @app.post("/runs/{run_id}/retry")
    def retry(run_id: str, _: Admin) -> dict[str, Any]:
        if deps.db.get_run(run_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
        if not deps.db.replay(run_id):
            raise HTTPException(status.HTTP_409_CONFLICT, "only failed runs can be retried")
        return {"run_id": run_id, "status": "queued"}

    @app.get("/stats")
    def stats(_: Admin, hours: int = 24) -> dict[str, Any]:
        return deps.db.stats(time.time() - hours * 3600)

    @app.get("/outbox")
    def outbox(_: Admin, limit: int = 50) -> list[dict[str, Any]]:
        return deps.db.list_outbox(limit=min(max(limit, 1), 200))

    return app


app = create_app()
