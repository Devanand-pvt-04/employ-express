from app import jobs


def test_jobs_refused_without_configured_secret(client):
    assert client.post("/api/jobs/backup").status_code == 503


def test_jobs_need_the_secret(client, settings):
    settings.cron_secret = "s3cret"
    assert client.post("/api/jobs/backup").status_code == 403
    r = client.post("/api/jobs/backup", headers={"X-EE-Cron-Secret": "wrong"})
    assert r.status_code == 403


def test_job_runs(client, settings, monkeypatch):
    settings.cron_secret = "s3cret"
    monkeypatch.setitem(jobs.JOBS, "ping", lambda api_url: {"status": "ok"})
    r = client.post("/api/jobs/ping", headers={"X-EE-Cron-Secret": "s3cret"})
    assert r.status_code == 200
    assert r.json() == {"job": "ping", "status": "ok"}
    r = client.post("/api/jobs/nope", headers={"X-EE-Cron-Secret": "s3cret"})
    assert r.status_code == 404
