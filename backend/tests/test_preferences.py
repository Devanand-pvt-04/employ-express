from tests.conftest import register


def test_defaults_are_empty_not_hardcoded(authed):
    p = authed.get("/api/preferences").json()
    for field in (
        "roles",
        "stacks",
        "locations",
        "work_modes",
        "include_keywords",
        "exclude_keywords",
        "excluded_companies",
    ):
        assert p[field] == [], field
    assert p["exp_min"] is None and p["exp_max"] is None


def test_round_trip_and_cleaning(authed):
    body = {
        "roles": [
            {"title": " Backend Engineer ", "synonyms": ["SDE", "sde", " Backend Developer", ""]},
            {"title": "backend engineer", "synonyms": []},
        ],
        "stacks": ["Python", "python", " FastAPI "],
        "exp_min": 0.5,
        "exp_max": 3,
        "locations": ["Bengaluru", "Remote India"],
        "work_modes": ["remote", "hybrid", "remote"],
        "notice_period_days": 30,
        "currency": "inr",
        "current_ctc": 600000,
        "expected_ctc": 1000000,
        "include_keywords": ["backend"],
        "exclude_keywords": ["sales"],
        "excluded_companies": ["Current Employer Pvt Ltd"],
        "score_threshold": 70,
        "digest_size": 10,
        "digest_time": "07:30",
        "notify_email": False,
        "notify_telegram": True,
        "ghosted_after_days": 28,
    }
    r = authed.put("/api/preferences", json=body)
    assert r.status_code == 200, r.text
    p = authed.get("/api/preferences").json()
    assert p["roles"] == [{"title": "Backend Engineer", "synonyms": ["SDE", "Backend Developer"]}]
    assert p["stacks"] == ["Python", "FastAPI"]
    assert p["work_modes"] == ["remote", "hybrid"]
    assert p["currency"] == "INR"
    assert p["digest_time"] == "07:30"
    assert p["notify_email"] is False


def test_validation(authed):
    assert authed.put("/api/preferences", json={"exp_min": 5, "exp_max": 2}).status_code == 422
    assert authed.put("/api/preferences", json={"work_modes": ["office"]}).status_code == 422
    assert authed.put("/api/preferences", json={"digest_time": "25:00"}).status_code == 422
    assert authed.put("/api/preferences", json={"score_threshold": 101}).status_code == 422


def test_preferences_are_isolated_per_user(client):
    register(client, "a@example.com")
    client.put("/api/preferences", json={"stacks": ["Go"]})
    client.post("/api/auth/logout")
    register(client, "b@example.com")
    assert client.get("/api/preferences").json()["stacks"] == []
