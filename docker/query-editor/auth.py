"""Optional HTTP Basic auth. Gives the optimizer a submitter name for its Chat message.

EDITOR_USERS_FILE points at a file (mount it from a secret) with one `user:hash` per
line, hashes from werkzeug.security.generate_password_hash:

    python -c "from werkzeug.security import generate_password_hash as g; print('alice:' + g('pw'))"

Without EDITOR_USERS_FILE auth is off and every request runs as EDITOR_DEFAULT_USER
(handy for a laptop; do not expose the editor like that).
"""
import os

from flask import Response, request
from werkzeug.security import check_password_hash

EDITOR_USERS_FILE = os.environ.get("EDITOR_USERS_FILE", "")
EDITOR_DEFAULT_USER = os.environ.get("EDITOR_DEFAULT_USER", "anonymous")


def _load_users(path):
    users = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and ":" in line:
                name, hashed = line.split(":", 1)
                users[name.strip()] = hashed.strip()
    return users


USERS = _load_users(EDITOR_USERS_FILE) if EDITOR_USERS_FILE else None


def current_user():
    if USERS is None:
        return EDITOR_DEFAULT_USER
    a = request.authorization
    return a.username if a else None


def require_auth():
    """Flask before_request hook. Returns a 401 response or None."""
    if USERS is None:
        return None
    a = request.authorization
    if a and a.type == "basic" and a.username in USERS and check_password_hash(USERS[a.username], a.password or ""):
        return None
    return Response("Login required", 401, {"WWW-Authenticate": 'Basic realm="query-editor"'})
