from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Point database to a clean test SQLite file before importing app
TEST_DB = Path(__file__).resolve().parent / "test_auth_suite.db"
if TEST_DB.exists():
    TEST_DB.unlink()

os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB.as_posix()}"
os.environ["ADMIN_EMAIL"] = "admin@visualizer.pro"
os.environ["ADMIN_PASSWORD"] = "AdminPassword123!"
os.environ["AUTH_SECRET"] = "test-auth-secret-key-for-suite"

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.main import app  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.api.auth_router import ensure_admin_account, _token  # noqa: E402
from app.models.user import User  # noqa: E402

client = TestClient(app)


@pytest.fixture(scope="module", autouse=True)
def cleanup_test_db():
    yield
    if TEST_DB.exists():
        try:
            TEST_DB.unlink()
        except OSError:
            pass


def test_admin_login_valid_credentials():
    res = client.post(
        "/api/auth/login",
        json={
            "email": "ADMIN@visualizer.pro ",
            "password": "AdminPassword123!",
            "expected_role": "admin",
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    assert data["user"]["email"] == "admin@visualizer.pro"
    assert data["user"]["role"] == "admin"
    assert data["token"]


def test_admin_login_incorrect_password():
    res = client.post(
        "/api/auth/login",
        json={
            "email": "admin@visualizer.pro",
            "password": "WrongPassword999!",
            "expected_role": "admin",
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is False
    assert data["message"] == "Invalid administrator credentials."


def test_admin_login_incorrect_email():
    res = client.post(
        "/api/auth/login",
        json={
            "email": "nobody@visualizer.pro",
            "password": "AdminPassword123!",
            "expected_role": "admin",
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is False
    assert data["message"] == "Invalid administrator credentials."


def test_user_signup_login_and_role_separation():
    # Signup
    signup = client.post(
        "/api/auth/signup",
        json={
            "name": "Test Learner",
            "email": "learner@example.com",
            "password": "UserPass123!",
        },
    )
    assert signup.status_code == 200
    s_data = signup.json()
    assert s_data["success"] is True
    assert s_data["user"]["role"] == "user"

    # Valid user login
    login_ok = client.post(
        "/api/auth/login",
        json={
            "email": "learner@example.com",
            "password": "UserPass123!",
            "expected_role": "user",
        },
    )
    assert login_ok.status_code == 200
    assert login_ok.json()["success"] is True
    user_token = login_ok.json()["token"]

    # Wrong user password
    login_bad = client.post(
        "/api/auth/login",
        json={
            "email": "learner@example.com",
            "password": "WrongPassword!",
            "expected_role": "user",
        },
    )
    assert login_bad.json()["success"] is False
    assert login_bad.json()["message"] == "Invalid email or password."

    # Normal user blocked from Admin Login tab
    user_as_admin = client.post(
        "/api/auth/login",
        json={
            "email": "learner@example.com",
            "password": "UserPass123!",
            "expected_role": "admin",
        },
    )
    assert user_as_admin.json()["success"] is False
    assert user_as_admin.json()["message"] == "Invalid administrator credentials."

    # Admin blocked from User Login tab
    admin_as_user = client.post(
        "/api/auth/login",
        json={
            "email": "admin@visualizer.pro",
            "password": "AdminPassword123!",
            "expected_role": "user",
        },
    )
    assert admin_as_user.json()["success"] is False

    # Normal user blocked from admin API routes (403)
    admin_stats = client.get(
        "/api/admin/stats",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert admin_stats.status_code == 403


def test_admin_endpoints_and_session_me():
    login = client.post(
        "/api/auth/login",
        json={
            "email": "admin@visualizer.pro",
            "password": "AdminPassword123!",
            "expected_role": "admin",
        },
    )
    token = login.json()["token"]

    # /api/auth/me validates active session
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["user"]["role"] == "admin"

    # Admin stats, users, activity
    assert client.get("/api/admin/stats", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert client.get("/api/admin/users", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert client.get("/api/admin/login-activity", headers={"Authorization": f"Bearer {token}"}).status_code == 200

    # Tampered token rejected with 401
    bad_me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}tampered"})
    assert bad_me.status_code == 401


def test_admin_password_sync_updates_existing_record():
    with SessionLocal() as db:
        res = ensure_admin_account(db, email_override="admin@visualizer.pro", password_override="RotatedAdmin99!")
        assert res["synced"] is True
        assert res.get("updated") is True

    # Old password fails, rotated password succeeds
    old_try = client.post(
        "/api/auth/login",
        json={"email": "admin@visualizer.pro", "password": "AdminPassword123!", "expected_role": "admin"},
    )
    assert old_try.json()["success"] is False

    new_try = client.post(
        "/api/auth/login",
        json={"email": "admin@visualizer.pro", "password": "RotatedAdmin99!", "expected_role": "admin"},
    )
    assert new_try.json()["success"] is True

    # Restore configured password
    with SessionLocal() as db:
        ensure_admin_account(db, email_override="admin@visualizer.pro", password_override="AdminPassword123!")


def test_expired_token_and_inactive_user_rejected():
    import base64, hashlib, hmac, json

    # Craft an expired token signed with the test secret
    with SessionLocal() as db:
        admin = db.query(User).filter(User.email == "admin@visualizer.pro").first()
        assert admin is not None
        expired_payload = {
            "sub": admin.id,
            "email": admin.email,
            "role": "admin",
            "exp": (datetime.utcnow() - timedelta(minutes=5)).timestamp(),
        }
        raw = base64.urlsafe_b64encode(json.dumps(expired_payload, separators=(",", ":")).encode()).decode().rstrip("=")
        sig = hmac.new(os.environ["AUTH_SECRET"].encode(), raw.encode(), hashlib.sha256).hexdigest()
        expired_tok = f"{raw}.{sig}"

    expired_res = client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired_tok}"})
    assert expired_res.status_code == 401

    # Sign up a user, get token, deactivate user via admin API, verify token + login rejected
    signup = client.post(
        "/api/auth/signup",
        json={"name": "Disabled Learner", "email": "disabled@example.com", "password": "UserPass123!"},
    )
    assert signup.json()["success"] is True
    user_id = signup.json()["user"]["id"]
    user_tok = signup.json()["token"]

    admin_login = client.post(
        "/api/auth/login",
        json={"email": "admin@visualizer.pro", "password": "AdminPassword123!", "expected_role": "admin"},
    )
    admin_tok = admin_login.json()["token"]

    disable_res = client.post(
        f"/api/admin/users/{user_id}/status",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"status": "inactive"},
    )
    assert disable_res.status_code == 200
    assert disable_res.json()["status"] == "inactive"

    # Existing user token should now fail with 403
    me_disabled = client.get("/api/auth/me", headers={"Authorization": f"Bearer {user_tok}"})
    assert me_disabled.status_code == 403

    # Login should also fail with Account disabled
    login_disabled = client.post(
        "/api/auth/login",
        json={"email": "disabled@example.com", "password": "UserPass123!", "expected_role": "user"},
    )
    assert login_disabled.json()["success"] is False
    assert login_disabled.json()["error"] == "Account disabled"
