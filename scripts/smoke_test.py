"""Automated live-server smoke test for City Bus Route Tracking & Alert System."""

import http.cookiejar
import json
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from werkzeug.serving import make_server

from app import app


def main() -> None:
    port = 5058
    server = make_server("127.0.0.1", port, app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    time.sleep(0.3)

    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    base_url = f"http://127.0.0.1:{port}"

    try:
        # 1. Check public pages and static assets
        for path in [
            "/",
            "/routes",
            "/login",
            "/register",
            "/admin/login",
            "/static/css/style.css",
            "/static/js/tracking.js",
            "/static/js/routes.js",
        ]:
            with opener.open(f"{base_url}{path}") as resp:
                assert resp.status == 200, f"Unexpected status {resp.status} on {path}"
                print(f"[PASS] GET {path} -> HTTP {resp.status}")

        # 2. Check JSON APIs
        with opener.open(f"{base_url}/api/routes") as resp:
            routes_data = json.loads(resp.read().decode("utf-8"))
            assert routes_data["count"] >= 6, "Expected at least 6 bus routes"
            print(f"[PASS] GET /api/routes -> {routes_data['count']} routes")

        with opener.open(f"{base_url}/api/buses?simulate=1") as resp:
            buses_data = json.loads(resp.read().decode("utf-8"))
            assert buses_data["is_simulated"] is True
            assert buses_data["count"] >= 6, "Expected at least 6 tracked buses"
            print(f"[PASS] GET /api/buses?simulate=1 -> {buses_data['count']} simulated buses")

        # 3. Fetch CSRF token from /login, log in with demo account, and verify protected pages
        with opener.open(f"{base_url}/login") as resp:
            login_html = resp.read().decode("utf-8")
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', login_html)
        assert match, "Could not find csrf_token on /login page"
        csrf_token = match.group(1)

        login_payload = urllib.parse.urlencode(
            {
                "csrf_token": csrf_token,
                "email": "demo@citybus.local",
                "password": "Demo@1234",
            }
        ).encode("utf-8")
        with opener.open(f"{base_url}/login", data=login_payload) as resp:
            assert resp.status == 200
            print(f"[PASS] POST /login (demo account) -> {resp.geturl()}")

        for path in ["/dashboard", "/tracking", "/history", "/profile"]:
            with opener.open(f"{base_url}{path}") as resp:
                assert resp.status == 200, f"Unexpected status {resp.status} on {path}"
                print(f"[PASS] GET {path} -> HTTP {resp.status}")

        print("\nAll live smoke checks passed successfully.")
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
