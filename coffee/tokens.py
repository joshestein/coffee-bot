"""Signed, expiring login links for the availability page."""

from itsdangerous import BadSignature, URLSafeTimedSerializer

MAX_AGE_S = 24 * 3600


def _serializer(secret: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(secret, salt="availability")


def make_token(secret: str, slack_id: str) -> str:
    return _serializer(secret).dumps(slack_id)


def read_token(secret: str, token: str) -> str | None:
    """The Slack ID in a valid token, or None if it's forged or expired."""
    try:
        return _serializer(secret).loads(token, max_age=MAX_AGE_S)
    except BadSignature:  # includes SignatureExpired
        return None


def availability_url(base_url: str, secret: str, slack_id: str) -> str:
    return f"{base_url}/a/{make_token(secret, slack_id)}"
