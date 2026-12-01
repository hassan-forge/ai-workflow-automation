import pytest

from app.security import InvalidSignature, body_key, sign, verify

BODY = b'{"name":"Sara"}'


def test_valid_signature_passes():
    sig = sign("s3cret", 1000, BODY)
    verify("s3cret", "1000", sig, BODY, tolerance_seconds=300, now=1100)


def test_tampered_body_fails():
    sig = sign("s3cret", 1000, BODY)
    with pytest.raises(InvalidSignature, match="does not match"):
        verify("s3cret", "1000", sig, b'{"name":"Eve"}', 300, now=1000)


def test_wrong_secret_fails():
    sig = sign("other", 1000, BODY)
    with pytest.raises(InvalidSignature):
        verify("s3cret", "1000", sig, BODY, 300, now=1000)


def test_old_timestamp_is_rejected_even_with_a_valid_signature():
    sig = sign("s3cret", 1000, BODY)
    with pytest.raises(InvalidSignature, match="window"):
        verify("s3cret", "1000", sig, BODY, 300, now=1000 + 301)


def test_signature_is_bound_to_the_timestamp():
    # Replaying a captured body with a fresh timestamp must not work.
    sig = sign("s3cret", 1000, BODY)
    with pytest.raises(InvalidSignature):
        verify("s3cret", "1200", sig, BODY, 300, now=1200)


@pytest.mark.parametrize("ts,sig", [(None, "sha256=x"), ("1000", None), ("abc", "sha256=x")])
def test_missing_or_malformed_headers(ts, sig):
    with pytest.raises(InvalidSignature):
        verify("s3cret", ts, sig, BODY, 300, now=1000)


def test_body_key_is_stable():
    assert body_key(BODY) == body_key(BODY)
    assert body_key(BODY) != body_key(BODY + b" ")
