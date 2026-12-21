import uuid


def test_get_analysis_job_returns_queued_status(client):
    create_response = client.post("/api/v1/repositories", json={"url": "https://github.com/octocat/Hello-World"})
    job_id = create_response.json()["job_id"]

    response = client.get(f"/api/v1/analysis-jobs/{job_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == job_id
    assert body["status"] == "queued"
    assert body["stage_progress"] == {}
    assert body["error_code"] is None


def test_get_unknown_analysis_job_returns_404(client):
    response = client.get(f"/api/v1/analysis-jobs/{uuid.uuid4()}")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "analysis_job_not_found"


def test_get_analysis_job_malformed_id_returns_422(client):
    response = client.get("/api/v1/analysis-jobs/not-a-uuid")

    assert response.status_code == 422
