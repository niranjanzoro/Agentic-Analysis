from fastapi.testclient import TestClient

from app.config import Settings
from app.dependencies import get_health_service
from app.main import app
from app.services.health import HealthService


def test_health_route_uses_injected_service() -> None:
    app.dependency_overrides[get_health_service] = lambda: HealthService(Settings(app_name="test-service"))
    try:
        response = TestClient(app).get("/health")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "test-service"}
