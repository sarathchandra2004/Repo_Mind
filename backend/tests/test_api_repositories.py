import uuid


def test_create_repository_valid_url_returns_202(client):
    response = client.post("/api/v1/repositories", json={"url": "https://github.com/octocat/Hello-World"})

    assert response.status_code == 202
    body = response.json()
    assert uuid.UUID(body["repository_id"])
    assert uuid.UUID(body["job_id"])
    assert body["status"] == "queued"


def test_create_repository_invalid_scheme_returns_422_consistent_schema(client):
    response = client.post("/api/v1/repositories", json={"url": "ftp://example.com/x"})

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "invalid_repository_url"
    assert "message" in body["error"]
    assert "details" in body["error"]


def test_create_repository_unsupported_host_returns_422(client):
    response = client.post("/api/v1/repositories", json={"url": "https://gitlab.com/owner/repo"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unsupported_repository_host"


def test_create_repository_missing_body_field_returns_422(client):
    response = client.post("/api/v1/repositories", json={})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_repeated_submission_reuses_repository_but_creates_new_job(client):
    first = client.post("/api/v1/repositories", json={"url": "https://github.com/octocat/Spoon-Knife"})
    second = client.post("/api/v1/repositories", json={"url": "https://github.com/octocat/Spoon-Knife"})

    assert first.json()["repository_id"] == second.json()["repository_id"]
    assert first.json()["job_id"] != second.json()["job_id"]


def test_list_repositories_includes_created_repository(client):
    create_response = client.post("/api/v1/repositories", json={"url": "https://github.com/octocat/Hello-World"})
    repository_id = create_response.json()["repository_id"]

    list_response = client.get("/api/v1/repositories")

    assert list_response.status_code == 200
    items = list_response.json()
    assert any(item["id"] == repository_id for item in items)
    found = next(item for item in items if item["id"] == repository_id)
    assert found["latest_job"]["status"] == "queued"


def test_get_repository_by_id(client):
    create_response = client.post("/api/v1/repositories", json={"url": "https://github.com/octocat/Hello-World"})
    repository_id = create_response.json()["repository_id"]

    get_response = client.get(f"/api/v1/repositories/{repository_id}")

    assert get_response.status_code == 200
    body = get_response.json()
    assert body["id"] == repository_id
    assert body["owner"] == "octocat"
    assert body["name"] == "Hello-World"


def test_get_unknown_repository_returns_404_consistent_schema(client):
    response = client.get(f"/api/v1/repositories/{uuid.uuid4()}")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "repository_not_found"


def test_get_repository_malformed_id_returns_422(client):
    response = client.get("/api/v1/repositories/not-a-uuid")

    assert response.status_code == 422
