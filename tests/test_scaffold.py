"""Tests for the T0.1 scaffold.

Verifies:
1. The app package is importable.
2. The FastAPI app exists and has a /health route.
3. import-linter contracts pass.
"""

import subprocess

import pytest
from httpx import ASGITransport, AsyncClient


def test_app_package_importable() -> None:
    """The top-level app package must be importable."""
    import app  # noqa: F401

    assert app is not None


def test_fastapi_app_exists() -> None:
    """The FastAPI application object must be importable from app.api.main."""
    from app.api.main import app as fastapi_app

    assert fastapi_app is not None
    # Verify the /health route is registered
    routes: list[str] = []
    for route in fastapi_app.routes:
        if hasattr(route, "routes"):
            routes.extend(r.path for r in route.routes)
        elif hasattr(route, "path"):
            routes.append(route.path)
    assert "/health" in routes, f"/health not found in routes: {routes}"


@pytest.mark.asyncio
async def test_health_endpoint() -> None:
    """The /health endpoint must return {status: ok}."""
    from app.api.main import app as fastapi_app

    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app),  # type: ignore[arg-type]
        base_url="http://test",
    ) as client:
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_import_linter_contracts() -> None:
    """import-linter must report all contracts as passing."""
    result = subprocess.run(
        ["lint-imports"],
        capture_output=True,
        text=True,
        cwd=str(__import__("pathlib").Path(__file__).parent.parent),
    )
    if result.returncode != 0:
        pytest.fail(
            f"lint-imports failed (returncode={result.returncode}):\n"
            f"stdout:\n{result.stdout}\n"
            f"stderr:\n{result.stderr}"
        )
