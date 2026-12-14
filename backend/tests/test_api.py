import json
import time

from app.engine.runner import Runner
from app.security import sign
from app.workflows import REGISTRY
from app.workflows.lead_intake import WORKFLOW as LEAD


def signed(payload, secret="test-secret", ts=None):
    body = json.dumps(payload).encode()
    ts = ts or int(time.time())
    return body, {
        "X-Timestamp": str(ts),
        "X-Signature": sign(secret, ts, body),
        "Content-Type": "application/json",
    }


def test_health(client):
    r = client.get("/health")
    assert r.json()["model"] == "fake"
    assert r.json()["dry_run"] is True


def test_signed_webhook_is_accepted_and_processed(client, deps):
    body, headers = signed(LEAD.samples["hot_lead"])
    r = client.post("/hooks/lead_intake", content=body, headers=headers)
    assert r.status_code == 202
    run_id = r.json()["run_id"]

    Runner(REGISTRY, deps).drain()
    detail = client.get(f"/runs/{run_id}").json()
    assert detail["status"] == "succeeded"
    assert [s["name"] for s in detail["steps"]][:3] == ["validate", "dedupe", "enrich"]
    assert {m["channel"] for m in detail["outbox"]} == {"crm", "slack"}


def test_unsigned_webhook_is_rejected(client):
    r = client.post("/hooks/lead_intake", json=LEAD.samples["hot_lead"])
    assert r.status_code == 401


def test_bad_signature_is_rejected(client):
    body, headers = signed(LEAD.samples["hot_lead"], secret="wrong")
    assert client.post("/hooks/lead_intake", content=body, headers=headers).status_code == 401


def test_sender_retries_do_not_create_duplicate_runs(client):
    body, headers = signed(LEAD.samples["hot_lead"])
    first = client.post("/hooks/lead_intake", content=body, headers=headers)
    again = client.post("/hooks/lead_intake", content=body, headers=headers)
    assert first.status_code == 202
    assert again.status_code == 200
    assert again.json() == {"run_id": first.json()["run_id"], "status": "queued", "duplicate": True}


def test_idempotency_key_header_wins_over_body(client):
    a, headers_a = signed({**LEAD.samples["hot_lead"], "n": 1})
    b, headers_b = signed({**LEAD.samples["hot_lead"], "n": 2})
    headers_a["Idempotency-Key"] = headers_b["Idempotency-Key"] = "form-123"
    first = client.post("/hooks/lead_intake", content=a, headers=headers_a).json()
    second = client.post("/hooks/lead_intake", content=b, headers=headers_b).json()
    assert second["duplicate"] is True
    assert second["run_id"] == first["run_id"]


def test_unknown_workflow_is_404(client):
    body, headers = signed({})
    assert client.post("/hooks/nope", content=body, headers=headers).status_code == 404


def test_test_event_retry_and_stats(client, deps):
    r = client.post("/workflows/lead_intake/test", json={"payload": {"name": "x"}})
    run_id = r.json()["run_id"]
    Runner(REGISTRY, deps).drain()
    assert client.get(f"/runs/{run_id}").json()["status"] == "failed"

    assert client.post(f"/runs/{run_id}/retry").status_code == 200
    assert client.post(f"/runs/{run_id}/retry").status_code == 409  # already queued

    runs = client.get("/runs", params={"status": "queued"}).json()
    assert [r["id"] for r in runs] == [run_id]
    stats = client.get("/stats").json()
    assert stats["total"] == 1


def test_run_detail_lists_children_after_many_newer_runs(client, deps):
    parent, _ = deps.db.enqueue("lead_intake", {"n": 0}, "parent", now=1.0)
    child, _ = deps.db.enqueue(
        "support_triage", {"n": 1}, "handoff", parent_run_id=parent["id"], now=2.0
    )
    # More newer runs than the 200 the runs list returns, so the child is not among the latest.
    for i in range(205):
        deps.db.enqueue("lead_intake", {"n": i}, f"later-{i}", now=10.0 + i)

    detail = client.get(f"/runs/{parent['id']}").json()
    assert detail["children"] == [
        {"id": child["id"], "workflow": "support_triage", "status": "queued"}
    ]
    assert client.get(f"/runs/{child['id']}").json()["children"] == []


def test_workflows_lists_steps_and_samples(client):
    wfs = {w["name"]: w for w in client.get("/workflows").json()}
    assert set(wfs) == {"lead_intake", "support_triage"}
    alert = [s for s in wfs["lead_intake"]["steps"] if s["name"] == "alert_sales"][0]
    assert alert["conditional"] is True
    assert "hot_lead" in wfs["lead_intake"]["samples"]


def test_admin_token_is_enforced_when_set(settings, deps):
    from fastapi.testclient import TestClient

    from app.main import create_app

    settings.admin_token = "t0ken"
    with TestClient(create_app(settings, deps)) as c:
        assert c.get("/runs").status_code == 401
        assert c.get("/runs", headers={"X-Admin-Token": "t0ken"}).status_code == 200
        # Webhooks use signatures, not the admin token.
        body, headers = signed(LEAD.samples["warm_lead"])
        assert c.post("/hooks/lead_intake", content=body, headers=headers).status_code == 202
