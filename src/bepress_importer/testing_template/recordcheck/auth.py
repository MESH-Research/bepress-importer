"""The one password that lets a tester in."""

from __future__ import annotations

import hmac


def _same(given: str | None, expected: str) -> bool:
    return hmac.compare_digest((given or "").encode("utf-8"), expected.encode("utf-8"))


def allowed(authorization, password: str, username: str | None = None) -> bool:
    """Whether a request's HTTP Basic credentials are the right ones.

    `authorization` is what the request sent (None when it sent nothing).
    Any user name will do unless `username` is given.
    """
    if not password or authorization is None or authorization.type != "basic":
        return False
    password_right = _same(authorization.password, password)
    username_right = _same(authorization.username, username) if username else True
    return password_right and username_right
