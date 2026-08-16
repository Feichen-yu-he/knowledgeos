from fastapi.testclient import TestClient

from main import app


def test_health_check_returns_trace_id() -> None:
    trace_id = "test-trace-id"

    with TestClient(app) as client:
        response = client.get("/api/v1/health", headers={"X-Trace-Id": trace_id})

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["trace_id"] == trace_id
    assert response.headers["X-Trace-Id"] == trace_id
