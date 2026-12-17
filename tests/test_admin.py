"""Automated tests for Admin Dashboard, RBAC, CSRF, CRUD, and User Integration."""

import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from werkzeug.security import generate_password_hash

from app import create_app
from config import Config


class AdminDashboardTestCase(unittest.TestCase):
    """Comprehensive tests covering Admin auth, RBAC, CRUD, GPS controls, and user sync."""

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="citybus_admin_test_"))

        class TestConfig(Config):
            TESTING = True
            USE_AWS = False
            SECRET_KEY = "test-admin-secret-key"
            DATA_DIR = self.temp_dir
            DEMO_DB_PATH = self.temp_dir / "demo_db.json"
            NOTIFICATIONS_LOG_PATH = self.temp_dir / "notifications_log.json"

        self.TestConfig = TestConfig
        self.app = create_app(TestConfig)
        self.client = self.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _login_admin(self, email="admin@citybus.local", password="Admin@1234"):
        return self.client.post(
            "/admin/login",
            data={"email": email, "password": password},
            follow_redirects=False,
        )

    def _register_and_login_user(self, email="commuter@example.com", password="Password123"):
        self.client.post(
            "/register",
            data={
                "name": "Ravi Kumar",
                "email": email,
                "phone": "9876543210",
                "password": password,
                "confirm_password": password,
            },
        )
        return self.client.post(
            "/login",
            data={"email": email, "password": password},
            follow_redirects=False,
        )

    def test_01_admin_login_logout_and_invalid_credentials(self):
        page = self.client.get("/admin/login")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Administrator Login", page.data)

        bad = self.client.post(
            "/admin/login",
            data={"email": "admin@citybus.local", "password": "WrongPassword"},
        )
        self.assertEqual(bad.status_code, 401)
        self.assertIn(b"Invalid administrator email or password", bad.data)

        ok = self._login_admin()
        self.assertEqual(ok.status_code, 302)
        self.assertIn("/admin/dashboard", ok.headers["Location"])

        dash = self.client.get("/admin/dashboard")
        self.assertEqual(dash.status_code, 200)
        self.assertIn(b"Operations Dashboard", dash.data)
        self.assertIn(b"Total Buses", dash.data)
        self.assertIn(b"Total Bus Types", dash.data)

        logout = self.client.post("/admin/logout", follow_redirects=False)
        self.assertEqual(logout.status_code, 302)
        self.assertIn("/admin/login", logout.headers["Location"])

        after = self.client.get("/admin/dashboard", follow_redirects=False)
        self.assertEqual(after.status_code, 302)
        self.assertIn("/admin/login", after.headers["Location"])

    def test_02_unauthorized_access_prevention_for_anonymous_and_normal_users(self):
        # Anonymous page & API requests
        for path in (
            "/admin/dashboard",
            "/admin/buses",
            "/admin/bus-types",
            "/admin/fares",
            "/admin/stops",
            "/admin/routes",
            "/admin/gps-tracking",
        ):
            r = self.client.get(path, follow_redirects=False)
            self.assertEqual(r.status_code, 302)
            self.assertIn("/admin/login", r.headers["Location"])

        for api_path in (
            "/admin/api/summary",
            "/admin/api/buses",
            "/admin/api/bus-types",
            "/admin/api/stops",
            "/admin/api/fares",
            "/admin/api/routes",
        ):
            r = self.client.get(api_path)
            self.assertEqual(r.status_code, 401)

        # Normal logged-in user must receive 403 Forbidden on admin pages & APIs
        self._register_and_login_user()
        page_resp = self.client.get("/admin/dashboard", follow_redirects=False)
        self.assertEqual(page_resp.status_code, 403)

        api_resp = self.client.post("/admin/api/buses", json={"bus_name": "Unauthorized"})
        self.assertEqual(api_resp.status_code, 403)

        # Admin account cannot log in through normal user /login without redirect to admin portal
        self.client.post("/logout")
        admin_on_user_login = self.client.post(
            "/login",
            data={"email": "admin@citybus.local", "password": "Admin@1234"},
            follow_redirects=False,
        )
        self.assertEqual(admin_on_user_login.status_code, 302)
        self.assertIn("/admin/login", admin_on_user_login.headers["Location"])

    def test_03_admin_pages_render_and_bus_crud_syncs_with_user_views(self):
        self._login_admin()

        for path in (
            "/admin/buses",
            "/admin/bus-types",
            "/admin/fares",
            "/admin/stops",
            "/admin/routes",
            "/admin/gps-tracking",
        ):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, msg=f"Failed rendering {path}")

        # Add Bus
        add_resp = self.client.post(
            "/admin/api/buses",
            json={
                "bus_id": "BUS-107",
                "registration_number": "AP-26-Z-0107",
                "bus_name": "Nellore Tirupati Electric",
                "bus_type": "Electric Bus",
                "seating_capacity": 44,
                "starting_point": "Nellore RTC Bus Stand",
                "destination": "Tirupati Central Bus Station",
                "route_id": "R-103",
                "operational_status": "Active",
            },
        )
        self.assertEqual(add_resp.status_code, 201)
        self.assertEqual(add_resp.get_json()["bus"]["bus_id"], "BUS-107")

        # Search & filter buses
        search_resp = self.client.get("/admin/api/buses?q=0107&bus_type=Electric%20Bus")
        self.assertEqual(search_resp.status_code, 200)
        self.assertEqual(search_resp.get_json()["count"], 1)

        # Edit Bus & change status
        edit_resp = self.client.put(
            "/admin/api/buses/BUS-107",
            json={
                "registration_number": "AP-26-Z-0107",
                "bus_name": "Nellore Tirupati EV Updated",
                "bus_type": "Electric Bus",
                "seating_capacity": 46,
                "starting_point": "Nellore RTC Bus Stand",
                "destination": "Tirupati Central Bus Station",
                "route_id": "R-103",
                "operational_status": "Active",
            },
        )
        self.assertEqual(edit_resp.status_code, 200)
        self.assertEqual(edit_resp.get_json()["bus"]["bus_name"], "Nellore Tirupati EV Updated")

        status_resp = self.client.patch(
            "/admin/api/buses/BUS-107/status",
            json={"operational_status": "Under Maintenance"},
        )
        self.assertEqual(status_resp.status_code, 200)
        self.assertEqual(status_resp.get_json()["bus"]["operational_status"], "Under Maintenance")

        # Verify persistence in local demo_db.json and user-facing pages
        db_data = json.loads(self.TestConfig.DEMO_DB_PATH.read_text(encoding="utf-8"))
        self.assertTrue(any(b["bus_id"] == "BUS-107" for b in db_data["BusTracking"]))

        # Verify public routes and API buses reflect BUS-107
        public_buses = self.client.get("/api/buses?simulate=0").get_json()
        self.assertTrue(any(b["bus_id"] == "BUS-107" for b in public_buses["buses"]))

        routes_html = self.client.get("/routes")
        self.assertIn(b"AP-26-Z-0107", routes_html.data)

        # Log in as user and check user dashboard + tracking
        self.client.post("/admin/logout")
        self._register_and_login_user()
        user_dash = self.client.get("/dashboard")
        self.assertEqual(user_dash.status_code, 200)
        self.assertIn(b"Nellore Tirupati EV Updated", user_dash.data)
        self.assertIn(b"AP-26-Z-0107", user_dash.data)

        # Re-login admin and delete BUS-107
        self.client.post("/logout")
        self._login_admin()
        del_resp = self.client.delete("/admin/api/buses/BUS-107")
        self.assertEqual(del_resp.status_code, 200)
        after_del = self.client.get("/admin/api/buses?q=BUS-107").get_json()
        self.assertEqual(after_del["count"], 0)

    def test_04_bus_types_stops_fares_and_routes_crud(self):
        self._login_admin()

        # Verify 6 initial bus types exist
        bt_list = self.client.get("/admin/api/bus-types").get_json()
        names = {b["type_name"] for b in bt_list["bus_types"]}
        for expected in ("Ordinary", "Express", "Super Luxury", "Ultra Deluxe", "AC Bus", "Electric Bus"):
            self.assertIn(expected, names)

        # Create, edit, delete Bus Type
        bt_create = self.client.post(
            "/admin/api/bus-types",
            json={
                "type_id": "BT-007",
                "type_name": "Garuda Plus",
                "description": "Multi-axle luxury coach",
                "seating_capacity": 45,
                "base_fare": 50.0,
                "price_per_km": 3.0,
                "minimum_fare": 75.0,
            },
        )
        self.assertEqual(bt_create.status_code, 201)

        # Create Bus Stop (AP location)
        stop_create = self.client.post(
            "/admin/api/stops",
            json={
                "stop_id": "STP-099",
                "stop_name": "Ongole RTC Bus Stand",
                "district": "Prakasam",
                "state": "Andhra Pradesh",
                "latitude": 15.5057,
                "longitude": 80.0499,
            },
        )
        self.assertEqual(stop_create.status_code, 201)

        # Create Fare Rule & Verify Calculation on both admin and user endpoints
        fare_create = self.client.post(
            "/admin/api/fares",
            json={
                "fare_id": "FAR-099",
                "bus_type": "Garuda Plus",
                "starting_stop": "Nellore RTC Bus Stand",
                "destination_stop": "Ongole RTC Bus Stand",
                "distance_km": 130.0,
                "price_per_km": 3.0,
                "base_fare": 50.0,
                "minimum_fare": 75.0,
            },
        )
        self.assertEqual(fare_create.status_code, 201)
        self.assertEqual(fare_create.get_json()["fare"]["total_cost"], 440.0)

        user_calc = self.client.get(
            "/api/fares/calculate?bus_type=Garuda%20Plus&starting_stop=Nellore%20RTC%20Bus%20Stand&destination_stop=Ongole%20RTC%20Bus%20Stand"
        )
        self.assertEqual(user_calc.status_code, 200)
        self.assertEqual(user_calc.get_json()["total_cost"], 440.0)

        # Create Route with custom intermediate stop sequence & assign bus
        route_create = self.client.post(
            "/admin/api/routes",
            json={
                "route_id": "R-199",
                "route_name": "Bus 199: Nellore to Ongole",
                "start_location": "Nellore RTC Bus Stand",
                "destination": "Ongole RTC Bus Stand",
                "stops": [
                    "Nellore RTC Bus Stand",
                    "Kavali RTC Bus Stand",
                    "Ongole RTC Bus Stand",
                ],
                "distance_km": 130.0,
                "estimated_time": "2 hrs 15 mins",
                "route_type": "Garuda Plus",
                "assigned_bus_id": "BUS-101",
            },
        )
        self.assertEqual(route_create.status_code, 201)
        route_data = route_create.get_json()["route"]
        self.assertEqual(route_data["stops"][1], "Kavali RTC Bus Stand")

        # Assign another bus via PATCH endpoint
        assign_resp = self.client.patch(
            "/admin/api/routes/R-199/assign-bus",
            json={"bus_id": "BUS-102"},
        )
        self.assertEqual(assign_resp.status_code, 200)
        self.assertEqual(assign_resp.get_json()["route"]["assigned_bus_id"], "BUS-102")

        # Verify user /routes page displays new route, new stop, and new bus type
        routes_page = self.client.get("/routes")
        self.assertEqual(routes_page.status_code, 200)
        self.assertIn(b"Bus 199: Nellore to Ongole", routes_page.data)
        self.assertIn(b"Ongole RTC Bus Stand", routes_page.data)
        self.assertIn(b"Garuda Plus", routes_page.data)

        # Update & delete Bus Type, Stop, Fare, and Route
        bt_upd = self.client.put(
            "/admin/api/bus-types/BT-007",
            json={
                "type_name": "Garuda Plus AC",
                "description": "Updated coach",
                "seating_capacity": 44,
                "base_fare": 55.0,
                "price_per_km": 3.2,
                "minimum_fare": 80.0,
            },
        )
        self.assertEqual(bt_upd.status_code, 200)
        self.assertEqual(bt_upd.get_json()["bus_type"]["type_name"], "Garuda Plus AC")

        stop_upd = self.client.put(
            "/admin/api/stops/STP-099",
            json={
                "stop_name": "Ongole New RTC Complex",
                "district": "Prakasam",
                "state": "Andhra Pradesh",
                "latitude": 15.5060,
                "longitude": 80.0500,
            },
        )
        self.assertEqual(stop_upd.status_code, 200)

        fare_upd = self.client.put(
            "/admin/api/fares/FAR-099",
            json={
                "bus_type": "Garuda Plus AC",
                "starting_stop": "Nellore RTC Bus Stand",
                "destination_stop": "Ongole New RTC Complex",
                "distance_km": 130.0,
                "price_per_km": 3.2,
                "base_fare": 55.0,
                "minimum_fare": 80.0,
            },
        )
        self.assertEqual(fare_upd.status_code, 200)
        self.assertEqual(fare_upd.get_json()["fare"]["total_cost"], 471.0)

        route_upd = self.client.put(
            "/admin/api/routes/R-199",
            json={
                "route_name": "Bus 199: Nellore to Ongole Express",
                "start_location": "Nellore RTC Bus Stand",
                "destination": "Ongole New RTC Complex",
                "stops": [
                    "Nellore RTC Bus Stand",
                    "Kavali RTC Bus Stand",
                    "Ongole New RTC Complex",
                ],
                "distance_km": 130.0,
                "estimated_time": "2 hrs 10 mins",
                "route_type": "Garuda Plus AC",
                "assigned_bus_id": "BUS-102",
            },
        )
        self.assertEqual(route_upd.status_code, 200)

        self.assertEqual(self.client.delete("/admin/api/fares/FAR-099").status_code, 200)
        self.assertEqual(self.client.delete("/admin/api/routes/R-199").status_code, 200)
        self.assertEqual(self.client.delete("/admin/api/stops/STP-099").status_code, 200)
        self.assertEqual(self.client.delete("/admin/api/bus-types/BT-007").status_code, 200)

    def test_05_gps_tracking_controls_and_step(self):
        self._login_admin()

        # Pause GPS for BUS-101
        pause = self.client.post(
            "/admin/api/gps/toggle",
            json={"bus_id": "BUS-101", "gps_active": False},
        )
        self.assertEqual(pause.status_code, 200)
        self.assertFalse(pause.get_json()["bus"]["gps_active"])

        before_step = self.client.get("/api/buses?simulate=0").get_json()
        bus101_before = next(b for b in before_step["buses"] if b["bus_id"] == "BUS-101")
        bus102_before = next(b for b in before_step["buses"] if b["bus_id"] == "BUS-102")

        # Step simulation: BUS-101 should stay put, BUS-102 should advance
        step = self.client.post("/admin/api/gps/step", json={})
        self.assertEqual(step.status_code, 200)
        self.assertTrue(step.get_json()["is_simulated"])
        buses_after = step.get_json()["buses"]
        bus101_after = next(b for b in buses_after if b["bus_id"] == "BUS-101")
        bus102_after = next(b for b in buses_after if b["bus_id"] == "BUS-102")
        self.assertEqual(bus101_before["waypoint_index"], bus101_after["waypoint_index"])
        self.assertNotEqual(bus102_before["waypoint_index"], bus102_after["waypoint_index"])

        # Re-activate BUS-101 GPS
        resume = self.client.post(
            "/admin/api/gps/toggle",
            json={"bus_id": "BUS-101", "gps_active": True},
        )
        self.assertEqual(resume.status_code, 200)
        self.assertTrue(resume.get_json()["bus"]["gps_active"])

    def test_06_csrf_enforcement_and_no_hardcoded_prod_admin_password(self):
        # Verify CSRF blocks POST without token when CSRF_ENABLED=True
        csrf_dir = Path(tempfile.mkdtemp(prefix="citybus_csrf_test_"))
        try:
            class CsrfConfig(Config):
                TESTING = True
                CSRF_ENABLED = True
                USE_AWS = False
                SECRET_KEY = "csrf-secret"
                DATA_DIR = csrf_dir
                DEMO_DB_PATH = csrf_dir / "demo_db.json"
                NOTIFICATIONS_LOG_PATH = csrf_dir / "notifications_log.json"
                ADMIN_PASSWORD_HASH = generate_password_hash("CustomProdPass!99")

            csrf_app = create_app(CsrfConfig)
            client = csrf_app.test_client()

            no_token = client.post(
                "/admin/login",
                data={"email": "admin@citybus.local", "password": "CustomProdPass!99"},
            )
            self.assertEqual(no_token.status_code, 403)

            # Extract CSRF token from login form and submit validly
            login_html = client.get("/admin/login").data.decode("utf-8")
            match = re.search(r'name="csrf_token"\s+value="([^"]+)"', login_html)
            self.assertIsNotNone(match)
            token = match.group(1)

            with_token = client.post(
                "/admin/login",
                data={
                    "csrf_token": token,
                    "email": "admin@citybus.local",
                    "password": "CustomProdPass!99",
                },
                follow_redirects=False,
            )
            self.assertEqual(with_token.status_code, 302)
            self.assertIn("/admin/dashboard", with_token.headers["Location"])

            # Verify admin JSON API rejects missing X-CSRFToken and accepts valid X-CSRFToken
            no_hdr = client.post("/admin/api/gps/step", json={})
            self.assertEqual(no_hdr.status_code, 403)
            dash_html = client.get("/admin/dashboard").data.decode("utf-8")
            meta_match = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', dash_html)
            self.assertIsNotNone(meta_match)
            api_csrf = meta_match.group(1)
            ok_hdr = client.post(
                "/admin/api/gps/step",
                json={},
                headers={"X-CSRFToken": api_csrf},
            )
            self.assertEqual(ok_hdr.status_code, 200)

            # Verify user login + /api/buses/notify with CSRF enabled
            client.post("/admin/logout", data={"csrf_token": api_csrf})
            user_login_html = client.get("/login").data.decode("utf-8")
            u_match = re.search(r'name="csrf_token"\s+value="([^"]+)"', user_login_html)
            self.assertIsNotNone(u_match)
            u_resp = client.post(
                "/login",
                data={
                    "csrf_token": u_match.group(1),
                    "email": "demo@citybus.local",
                    "password": "Demo@1234",
                },
                follow_redirects=False,
            )
            self.assertEqual(u_resp.status_code, 302)
            u_dash = client.get("/tracking").data.decode("utf-8")
            u_meta = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', u_dash)
            self.assertIsNotNone(u_meta)
            notify_ok = client.post(
                "/api/buses/notify",
                json={"bus_id": "BUS-101"},
                headers={"X-CSRFToken": u_meta.group(1)},
            )
            self.assertEqual(notify_ok.status_code, 200)
        finally:
            shutil.rmtree(csrf_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
