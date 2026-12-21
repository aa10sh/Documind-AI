"""Integration tests verifying single-origin React SPA serving and API 404 separation."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.documind.core.config import Settings
from backend.documind.core.constants import AppEnvironment
from backend.documind.main import create_app

FRONTEND_DIST = Path("frontend/dist")


@pytest.mark.skipif(
    not (FRONTEND_DIST / "index.html").is_file(),
    reason="frontend/dist/index.html not built; run npm --prefix frontend run build first.",
)
def test_single_origin_spa_routes_assets_and_api_json_404(tmp_path: Path):
    settings = Settings(
        app_env=AppEnvironment.TEST,
        _env_file=None,
        database_url=f"sqlite:///{(tmp_path / 'spa.db').as_posix()}",
        frontend_dist_dir=FRONTEND_DIST.resolve(),
    )
    app = create_app(settings)

    with TestClient(app) as client:
        # All React client-side routes return index.html (200)
        for route in ("/", "/login", "/register", "/app"):
            res = client.get(route)
            assert res.status_code == 200, f"Expected 200 for {route}"
            assert "text/html" in res.headers["content-type"]
            assert '<div id="root"></div>' in res.text

        # Built assets under /assets/* are served directly
        asset_files = list((FRONTEND_DIST / "assets").glob("*.js"))
        assert asset_files, "Expected built JS bundle under frontend/dist/assets/"
        js_res = client.get(f"/assets/{asset_files[0].name}")
        assert js_res.status_code == 200
        assert "javascript" in js_res.headers["content-type"]

        # Unknown /api/* routes MUST return JSON 404 (never React HTML fallback)
        for method in ("GET", "POST"):
            api_404 = client.request(method, "/api/v1/does-not-exist")
            assert api_404.status_code == 404
            assert "application/json" in api_404.headers["content-type"]
            assert api_404.json()["error"]["code"] == "not_found"

        # Path traversal must never expose files outside frontend/dist/
        traversal = client.get("/../../backend/.env.example")
        assert "OPENAI_API_KEY" not in traversal.text
