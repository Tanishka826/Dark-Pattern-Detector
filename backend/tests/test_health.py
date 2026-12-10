from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_ok():
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["service"] == "dark-pattern-detector"
    assert body["version"]


def test_unknown_route_returns_404():
    assert client.get("/nope").status_code == 404


def test_health_rejects_post():
    assert client.post("/health").status_code == 405
