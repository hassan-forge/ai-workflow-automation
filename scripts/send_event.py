"""Send a signed test event to a running API, the same way a real form or app would.

    python scripts/send_event.py lead_intake hot_lead
    python scripts/send_event.py support_triage outage --url http://localhost:8000
    python scripts/send_event.py lead_intake --file my_payload.json

Standard library only, so it runs anywhere Python does.
"""

import argparse
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.request


def sign(secret: str, timestamp: int, body: bytes) -> str:
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return "sha256=" + digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("workflow")
    parser.add_argument("sample", nargs="?", help="name of a built-in sample payload")
    parser.add_argument("--file", help="JSON file to send instead of a sample")
    parser.add_argument("--url", default=os.getenv("API_URL", "http://localhost:8000"))
    parser.add_argument("--secret", default=os.getenv("WEBHOOK_SECRET", "dev-secret-change-me"))
    parser.add_argument("--admin-token", default=os.getenv("ADMIN_TOKEN", ""))
    args = parser.parse_args()

    if args.file:
        with open(args.file) as f:
            payload = json.load(f)
    else:
        req = urllib.request.Request(f"{args.url}/workflows",
                                     headers={"X-Admin-Token": args.admin_token})
        workflows = {w["name"]: w for w in json.load(urllib.request.urlopen(req))}
        samples = workflows[args.workflow]["samples"]
        if args.sample not in samples:
            print(f"pick one of: {', '.join(samples)}", file=sys.stderr)
            return 2
        payload = samples[args.sample]

    body = json.dumps(payload).encode()
    ts = int(time.time())
    request = urllib.request.Request(
        f"{args.url}/hooks/{args.workflow}",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Timestamp": str(ts),
            "X-Signature": sign(args.secret, ts, body),
        },
    )
    try:
        with urllib.request.urlopen(request) as response:
            print(response.status, response.read().decode())
    except urllib.error.HTTPError as exc:
        print(exc.code, exc.read().decode(), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
