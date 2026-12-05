import uuid

from fastapi.testclient import TestClient


def test_refresh_rotates_once_and_logout_revokes_token(api_client: TestClient) -> None:
    email = f"refresh-{uuid.uuid4().hex}@example.com"
    password = "test-password-123"

    signup = api_client.post(
        "/auth/signup",
        json={"email": email, "full_name": "Refresh Test", "password": password},
    )
    assert signup.status_code == 201

    login = api_client.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    old_refresh_token = api_client.cookies.get("refresh_token")
    assert old_refresh_token

    refreshed = api_client.post("/auth/refresh")
    assert refreshed.status_code == 200
    rotated_refresh_token = api_client.cookies.get("refresh_token")
    assert rotated_refresh_token
    assert rotated_refresh_token != old_refresh_token

    api_client.cookies.clear()
    replay = api_client.post(
        "/auth/refresh",
        headers={"Cookie": f"refresh_token={old_refresh_token}"},
    )
    assert replay.status_code == 401

    logout = api_client.post(
        "/auth/logout",
        headers={"Cookie": f"refresh_token={rotated_refresh_token}"},
    )
    assert logout.status_code == 200

    api_client.cookies.clear()
    replay_after_logout = api_client.post(
        "/auth/refresh",
        headers={"Cookie": f"refresh_token={rotated_refresh_token}"},
    )
    assert replay_after_logout.status_code == 401
