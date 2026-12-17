"""Automated test suite for City Bus Route Tracking & Alert System."""

import shutil
import tempfile
import unittest
from pathlib import Path

from app import create_app
from config import Config


class CityBusAppTestCase(unittest.TestCase):
    """End-to-end tests covering all web pages, auth, APIs, and demo persistence."""

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="citybus_test_"))

        class TestConfig(Config):
            TESTING = True
            USE_AWS = False
            SECRET_KEY = "test-secret-key"
            DATA_DIR = self.temp_dir
            DEMO_DB_PATH = self.temp_dir / "demo_db.json"
            NOTIFICATIONS_LOG_PATH = self.temp_dir / "notifications_log.json"

        self.app = create_app(TestConfig)
        self.client = self.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _register_and_login(
        self,
        name="Priya Nair",
        email="priya@example.com",
        phone="9876543210",
        password="Password123",
    ):
        reg_resp = self.client.post(
            "/register",
            data={
                "name": name,
                "email": email,
                "phone": phone,
                "password": password,
                "confirm_password": password,
            },
            follow_redirects=True,
        )
        self.assertEqual(reg_resp.status_code, 200)

        login_resp = self.client.post(
            "/login",
            data={"email": email, "password": password},
            follow_redirects=True,
        )
        self.assertEqual(login_resp.status_code, 200)
        return login_resp

    def test_public_pages_render(self):
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn(b"Track Your Bus in Real Time.", home.data)

        routes = self.client.get("/routes")
        self.assertEqual(routes.status_code, 200)
        self.assertIn(b"R-101", routes.data)
        self.assertIn(b"R-106", routes.data)
        self.assertIn(b"Nellore to Gudur", routes.data)
        self.assertIn(b"Visakhapatnam to Anakapalle", routes.data)

        login_page = self.client.get("/login")
        self.assertEqual(login_page.status_code, 200)

        reg_page = self.client.get("/register")
        self.assertEqual(reg_page.status_code, 200)

    def test_protected_routes_redirect_when_unauthenticated(self):
        for path in ("/dashboard", "/tracking", "/history", "/profile"):
            resp = self.client.get(path, follow_redirects=False)
            self.assertEqual(resp.status_code, 302)
            self.assertIn("/login", resp.headers["Location"])

    def test_registration_validation_and_duplicate_email(self):
        # Password mismatch
        bad = self.client.post(
            "/register",
            data={
                "name": "Test User",
                "email": "test@example.com",
                "phone": "9876543210",
                "password": "password1",
                "confirm_password": "password2",
            },
        )
        self.assertEqual(bad.status_code, 400)
        self.assertIn(b"Passwords do not match", bad.data)

        # Valid registration
        ok = self.client.post(
            "/register",
            data={
                "name": "Test User",
                "email": "test@example.com",
                "phone": "9876543210",
                "password": "password1",
                "confirm_password": "password1",
            },
            follow_redirects=True,
        )
        self.assertEqual(ok.status_code, 200)
        self.assertIn(b"Registration successful", ok.data)

        # Duplicate email check
        dup = self.client.post(
            "/register",
            data={
                "name": "Test User 2",
                "email": "test@example.com",
                "phone": "9876543211",
                "password": "password1",
                "confirm_password": "password1",
            },
        )
        self.assertEqual(dup.status_code, 409)
        self.assertIn(b"already exists", dup.data)

    def test_authenticated_pages_and_profile_update(self):
        login_resp = self._register_and_login()
        self.assertIn(b"Hello, Priya Nair!", login_resp.data)

        tracking = self.client.get("/tracking")
        self.assertEqual(tracking.status_code, 200)
        self.assertIn(b"Sample / Simulated GPS Mode", tracking.data)

        history = self.client.get("/history")
        self.assertEqual(history.status_code, 200)
        self.assertIn(b"AP-26-Z-0101", history.data)
        self.assertIn(b"Nellore RTC Bus Stand", history.data)

        # Add a new travel history record
        add_resp = self.client.post(
            "/history/add",
            data={
                "bus_number": "AP-31-Z-0106",
                "route": "R-106 (Bus 106: Visakhapatnam to Anakapalle)",
                "starting_point": "Visakhapatnam Dwaraka Bus Station",
                "destination": "Anakapalle RTC Complex",
                "status": "Completed",
            },
            follow_redirects=True,
        )
        self.assertEqual(add_resp.status_code, 200)
        self.assertIn(b"Anakapalle RTC Complex", add_resp.data)

        # Update profile
        upd_resp = self.client.post(
            "/profile/update",
            data={"name": "Priya Nair Updated", "phone": "+91 9900112233"},
            follow_redirects=True,
        )
        self.assertEqual(upd_resp.status_code, 200)
        self.assertIn(b"Priya Nair Updated", upd_resp.data)

        # Logout
        logout_resp = self.client.post("/logout", follow_redirects=False)
        self.assertEqual(logout_resp.status_code, 302)
        self.assertIn("/login", logout_resp.headers["Location"])

        # Dashboard should now redirect again
        dash_after_logout = self.client.get("/dashboard", follow_redirects=False)
        self.assertEqual(dash_after_logout.status_code, 302)

    def test_api_buses_and_routes_and_sns_notify(self):
        routes_resp = self.client.get("/api/routes?q=Nellore")
        self.assertEqual(routes_resp.status_code, 200)
        routes_json = routes_resp.get_json()
        self.assertEqual(routes_json["count"], 4)

        type_resp = self.client.get("/api/routes?type=Metro%20Express")
        self.assertEqual(type_resp.status_code, 200)
        self.assertEqual(type_resp.get_json()["count"], 1)

        buses_initial = self.client.get("/api/buses?simulate=0").get_json()
        bus_101_before = next(b for b in buses_initial["buses"] if b["bus_id"] == "BUS-101")

        buses_resp = self.client.get("/api/buses?simulate=1")
        self.assertEqual(buses_resp.status_code, 200)
        buses_json = buses_resp.get_json()
        self.assertTrue(buses_json["is_simulated"])
        self.assertEqual(buses_json["count"], 6)

        bus_101_after = next(b for b in buses_json["buses"] if b["bus_id"] == "BUS-101")
        self.assertNotEqual(
            bus_101_before["current_location"], bus_101_after["current_location"]
        )

        bus_search = self.client.get("/api/buses?simulate=0&q=Vijayawada").get_json()
        self.assertEqual(bus_search["count"], 1)
        self.assertEqual(bus_search["buses"][0]["route_id"], "R-105")

        self._register_and_login()
        notify_resp = self.client.post(
            "/api/buses/notify",
            json={"bus_id": "BUS-101"},
        )
        self.assertEqual(notify_resp.status_code, 200)
        notify_json = notify_resp.get_json()
        self.assertTrue(notify_json["notification"]["sent"])


if __name__ == "__main__":
    unittest.main()
