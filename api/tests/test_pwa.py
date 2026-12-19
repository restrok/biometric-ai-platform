"""Tests for Loop #6 Mobile-First Android PWA (manifest, service worker, icons, CSP, zero CDN)."""

from fastapi.testclient import TestClient

from main import app


def test_root_redirects_to_dashboard() -> None:
    with TestClient(app) as tc:
        resp = tc.get("/", follow_redirects=False)
        assert resp.status_code == 307
        assert resp.headers["location"] == "/dashboard"


def test_pwa_manifest_and_service_worker() -> None:
    with TestClient(app) as tc:
        manifest_resp = tc.get("/manifest.webmanifest")
        assert manifest_resp.status_code == 200
        assert "application/manifest+json" in manifest_resp.headers["content-type"]
        manifest = manifest_resp.json()
        assert manifest["short_name"] == "BioRPG"
        assert manifest["display"] == "standalone"
        assert manifest["start_url"] == "/dashboard"
        assert len(manifest["icons"]) >= 3

        sw_resp = tc.get("/sw.js")
        assert sw_resp.status_code == 200
        assert sw_resp.headers.get("service-worker-allowed") == "/"
        assert "PRECACHE_URLS" in sw_resp.text


def test_pwa_icons_are_valid_png_and_svg() -> None:
    with TestClient(app) as tc:
        for size in ("192", "512"):
            r = tc.get(f"/static/pwa/icon-{size}.png")
            assert r.status_code == 200
            assert r.content[:8] == b"\x89PNG\r\n\x1a\n"
        svg = tc.get("/static/pwa/icon.svg")
        assert svg.status_code == 200
        assert "<svg" in svg.text


def test_dashboard_is_zero_cdn_with_strict_csp() -> None:
    with TestClient(app) as tc:
        resp = tc.get("/dashboard")
        assert resp.status_code == 200
        assert "cdn.tailwindcss.com" not in resp.text
        assert "cdn.jsdelivr.net" not in resp.text
        assert "https://" not in resp.text
        csp = resp.headers.get("content-security-policy", "")
        assert "default-src 'self'" in csp
        assert "frame-ancestors 'none'" in csp


def test_pwa_js_has_markdown_renderer_and_single_fetch() -> None:
    with TestClient(app) as tc:
        dash = tc.get("/dashboard")
        assert dash.status_code == 200
        for marker in (
            "readiness-card",
            "boss-card",
            "daily-missions",
            "attr-radar",
            "prompt-chip",
            "btn-sfx",
        ):
            assert marker in dash.text

        js = tc.get("/static/pwa/app.js")
        assert js.status_code == 200
        assert "function renderMarkdown(" in js.text
        assert "md-table" in js.text
        assert "Promise.all" not in js.text
        assert "/chat/stream" in js.text
        assert "renderRadar" in js.text

        sw = tc.get("/sw.js")
        assert sw.status_code == 200
        assert "biorpg-shell-v3" in sw.text
