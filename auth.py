"""Demo sign-in: pick an account from a list (no passwords). A real deployment would use school SSO.

The signed-in user lives in a signed cookie (HMAC-SHA256 over a small JSON payload, stdlib only). The signing key is
LABSCRIBE_SECRET from the environment, else a random key generated once into .session_secret (gitignored), so
sign-ins survive server restarts and no secret is ever in the code.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path

COOKIE = "labscribe_user"

# Demo accounts (sample data only). id = Cognee memory key for students (dataset student_<id>).
USERS = {
    "ashwini": {"id": "ashwini", "name": "Ashwini", "role": "student"},
    "maya": {"id": "maya", "name": "Maya", "role": "student"},
    "jordan": {"id": "jordan", "name": "Jordan", "role": "student"},
    "dr-lee": {"id": "dr-lee", "name": "Dr. Lee", "role": "instructor"},
}
STUDENTS = [u for u in USERS.values() if u["role"] == "student"]


def _key():
    env = os.getenv("LABSCRIBE_SECRET")
    if env:
        return env.encode()
    f = Path(__file__).parent / ".session_secret"
    if not f.exists():
        f.write_text(secrets.token_hex(32))
        os.chmod(f, 0o600)
    return f.read_text().strip().encode()


_KEY = _key()


def sign(user_id):
    body = base64.urlsafe_b64encode(json.dumps({"u": user_id}).encode()).decode().rstrip("=")
    mac = hmac.new(_KEY, body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{mac}"


def user_from_cookie(value):
    """The signed-in user dict, or None for a missing / tampered / unknown cookie."""
    if not value or "." not in value:
        return None
    body, mac = value.rsplit(".", 1)
    if not hmac.compare_digest(mac, hmac.new(_KEY, body.encode(), hashlib.sha256).hexdigest()):
        return None
    try:
        uid = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))["u"]
    except (ValueError, KeyError, TypeError):
        return None
    return USERS.get(uid)


def can_see(user, student_id):
    """Instructors see every student; a student sees only themselves."""
    return bool(user) and (user["role"] == "instructor" or user["id"] == (student_id or "").lower())
