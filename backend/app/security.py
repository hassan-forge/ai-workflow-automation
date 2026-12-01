"""HMAC signatures for inbound webhooks.

The sender signs `{timestamp}.{raw body}` with the shared secret and sends:

    X-Timestamp: 1733059200
    X-Signature: sha256=<hex digest>

Signing the timestamp together with the body means a captured request cannot be replayed later
with a fresh timestamp, and the tolerance window rejects old ones outright. This is the same
scheme Stripe and Slack use, so most senders can be pointed at it without custom code.
"""

import hashlib
import hmac


class InvalidSignature(Exception):  # noqa: N818
    pass


def sign(secret: str, timestamp: int | str, body: bytes) -> str:
    message = f"{timestamp}.".encode() + body
    return "sha256=" + hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def verify(
    secret: str,
    timestamp: str | None,
    signature: str | None,
    body: bytes,
    tolerance_seconds: int,
    now: float,
) -> None:
    if not timestamp or not signature:
        raise InvalidSignature("missing X-Timestamp or X-Signature header")
    try:
        ts = int(timestamp)
    except ValueError as exc:
        raise InvalidSignature("X-Timestamp is not an integer") from exc
    if abs(now - ts) > tolerance_seconds:
        raise InvalidSignature("timestamp outside the allowed window")
    expected = sign(secret, ts, body)
    # compare_digest takes the same time whether the first or the last byte differs.
    if not hmac.compare_digest(expected, signature):
        raise InvalidSignature("signature does not match")


def body_key(body: bytes) -> str:
    """Fallback idempotency key when the sender does not send an Idempotency-Key header."""
    return "sha256:" + hashlib.sha256(body).hexdigest()
