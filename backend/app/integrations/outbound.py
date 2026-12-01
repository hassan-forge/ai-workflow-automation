"""Every outbound call goes through here, so dry-run and error mapping live in one place."""

from typing import Any

import httpx

from app.config import Settings
from app.db import Database
from app.engine.workflow import PermanentError, TransientError


class Outbound:
    def __init__(self, settings: Settings, db: Database, http: httpx.Client | None = None) -> None:
        self.settings = settings
        self.db = db
        self.http = http or httpx.Client(timeout=settings.http_timeout_seconds)

    def send(
        self, run_id: str, channel: str, url: str | None, body: dict[str, Any]
    ) -> dict[str, Any]:
        """POST body to url. In dry-run, or with no url configured, only record it."""
        if self.settings.dry_run or not url:
            self.db.add_outbox(run_id, channel, url, body, delivered=False)
            return {"delivered": False, "captured": True}

        try:
            response = self.http.post(url, json=body)
        except httpx.TimeoutException as exc:
            raise TransientError(f"{channel}: timed out") from exc
        except httpx.TransportError as exc:
            raise TransientError(f"{channel}: {exc.__class__.__name__}") from exc

        if response.status_code == 429 or response.status_code >= 500:
            raise TransientError(f"{channel}: HTTP {response.status_code}")
        if response.status_code >= 400:
            # A 4xx will fail the same way next time, so do not burn retries on it.
            raise PermanentError(f"{channel}: HTTP {response.status_code} {response.text[:200]}")

        self.db.add_outbox(run_id, channel, url, body, delivered=True)
        try:
            data = response.json()
        except ValueError:
            data = {}
        return {"delivered": True, "response": data if isinstance(data, dict) else {}}
