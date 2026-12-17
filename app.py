"""Main Flask application for City Bus Route Tracking & Alert System."""

import hmac
import logging
import re
import secrets
from datetime import datetime, timezone
from functools import wraps

from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from admin_routes import create_admin_blueprint
from config import Config
from services.notifications import NotificationService
from services.storage import StorageService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_REGEX = re.compile(r"^[0-9+\-\s()]{7,20}$")


def create_app(config_class=Config) -> Flask:
    """Application factory creating and configuring the Flask app."""
    app = Flask(__name__)
    app.config.from_object(config_class)

    storage = StorageService(config_class)
    notifier = NotificationService(config_class)
    app.register_blueprint(create_admin_blueprint(storage, config_class))

    csrf_enabled = (
        False
        if getattr(config_class, "TESTING", False)
        and "CSRF_ENABLED" not in getattr(config_class, "__dict__", {})
        else bool(getattr(config_class, "CSRF_ENABLED", True))
    )

    def get_csrf_token() -> str:
        token = session.get("_csrf_token")
        if not token:
            token = secrets.token_urlsafe(32)
            session["_csrf_token"] = token
        return token

    @app.before_request
    def verify_csrf_token():
        if not csrf_enabled:
            return None
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            expected = session.get("_csrf_token")
            provided = (
                request.form.get("csrf_token")
                or request.headers.get("X-CSRFToken")
                or (request.get_json(silent=True) or {}).get("csrf_token")
            )
            if not expected or not provided or not hmac.compare_digest(str(expected), str(provided)):
                if request.path.startswith("/api/") or request.path.startswith("/admin/api/") or request.is_json:
                    return jsonify({"error": "Invalid or missing CSRF token."}), 403
                flash("Security verification failed or expired. Please try again.", "danger")
                return render_template("errors/403.html"), 403
        return None

    # ------------------------------------------------------------------
    # Helpers & Context Processors
    # ------------------------------------------------------------------

    def get_current_user():
        user_id = session.get("user_id")
        if not user_id:
            return None
        try:
            user = storage.get_user_by_id(user_id)
            if not user:
                session.clear()
            return user
        except RuntimeError as exc:
            logger.error("Failed loading session user: %s", exc)
            return None

    def login_required(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            if not session.get("user_id"):
                flash("Please log in to access your dashboard.", "warning")
                return redirect(url_for("login"))
            user = get_current_user()
            if not user:
                flash("Your session expired. Please log in again.", "warning")
                return redirect(url_for("login"))
            return view_func(*args, **kwargs)

        return wrapped

    @app.context_processor
    def inject_globals():
        user = None
        if session.get("user_id"):
            user = {
                "user_id": session.get("user_id"),
                "name": session.get("user_name", "Traveler"),
                "email": session.get("user_email", ""),
            }
        return {
            "session_user": user,
            "use_aws": config_class.USE_AWS,
            "app_mode": "AWS Cloud Mode" if config_class.USE_AWS else "Local Demo Mode",
            "current_year": datetime.now(timezone.utc).year,
            "csrf_token": get_csrf_token,
        }

    # ------------------------------------------------------------------
    # Public & Auth Routes
    # ------------------------------------------------------------------

    @app.route("/", methods=["GET"])
    def index():
        try:
            routes = storage.get_all_routes()
            buses = storage.get_all_buses(advance_simulation=False)
        except RuntimeError:
            routes = []
            buses = []
        return render_template(
            "index.html",
            total_routes=len(routes),
            total_buses=len(buses),
        )

    @app.route("/register", methods=["GET"])
    def register():
        if session.get("user_id"):
            return redirect(url_for("dashboard"))
        return render_template("register.html", form_data={})

    @app.route("/register", methods=["POST"])
    def register_post():
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        form_data = {"name": name, "email": email, "phone": phone}
        errors = []

        if len(name) < 2:
            errors.append("Full name must be at least 2 characters.")
        if not EMAIL_REGEX.match(email):
            errors.append("Please enter a valid email address.")
        if not PHONE_REGEX.match(phone):
            errors.append("Please enter a valid phone number (7-20 digits).")
        if len(password) < 6:
            errors.append("Password must be at least 6 characters long.")
        if password != confirm_password:
            errors.append("Passwords do not match.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template("register.html", form_data=form_data), 400

        try:
            existing = storage.get_user_by_email(email)
            if existing:
                flash(
                    "An account with this email address already exists. Please log in.",
                    "warning",
                )
                return render_template("register.html", form_data=form_data), 409

            password_hash = generate_password_hash(password)
            user = storage.create_user(name, email, phone, password_hash)
            sns_result = notifier.send_registration_alert(user["name"], user["email"])
            sub_msg = sns_result.get("subscription", {}).get("message", "")

            flash(
                f"Registration successful! {sub_msg} You can now log in.",
                "success",
            )
            return redirect(url_for("login"))
        except RuntimeError as exc:
            logger.error("Registration error: %s", exc)
            flash(
                "Unable to complete registration due to a backend storage error. Please check configuration.",
                "danger",
            )
            return render_template("register.html", form_data=form_data), 500

    @app.route("/login", methods=["GET"])
    def login():
        if session.get("user_id"):
            return redirect(url_for("dashboard"))
        return render_template("login.html", email="")

    @app.route("/login", methods=["POST"])
    def login_post():
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not email or not password:
            flash("Please enter both email address and password.", "danger")
            return render_template("login.html", email=email), 400

        try:
            user = storage.get_user_by_email(email)
            if not user or not check_password_hash(user["password_hash"], password):
                flash("Invalid email address or password.", "danger")
                return render_template("login.html", email=email), 401
            if user.get("role") == "admin":
                flash("Please use the Administrator Login portal for admin accounts.", "warning")
                return redirect(url_for("admin.login"))

            session.clear()
            session.permanent = True
            session["user_id"] = user["user_id"]
            session["user_name"] = user["name"]
            session["user_email"] = user["email"]
            session["role"] = user.get("role", "user")

            sns_status = notifier.send_login_alert(user["name"], user["email"])
            if sns_status.get("status") == "aws_error":
                flash(
                    "Logged in successfully, though AWS SNS login alert could not be sent.",
                    "warning",
                )
            else:
                flash(f"Welcome back, {user['name']}!", "success")

            return redirect(url_for("dashboard"))
        except RuntimeError as exc:
            logger.error("Login error: %s", exc)
            flash("Login failed due to a backend database error.", "danger")
            return render_template("login.html", email=email), 500

    @app.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        flash("You have been logged out securely.", "info")
        return redirect(url_for("login"))

    # ------------------------------------------------------------------
    # Protected Dashboard & User Pages
    # ------------------------------------------------------------------

    @app.route("/dashboard", methods=["GET"])
    @login_required
    def dashboard():
        user = get_current_user()
        try:
            routes = storage.get_all_routes()
            buses = storage.get_all_buses(advance_simulation=False)
            stops = storage.get_all_stops()
            bus_types = storage.get_all_bus_types()
            history = storage.get_user_history(user["user_id"])
        except RuntimeError as exc:
            flash(f"Error loading dashboard data: {exc}", "danger")
            routes, buses, stops, bus_types, history = [], [], [], [], []

        active_buses = [
            b
            for b in buses
            if b.get("operational_status", "Active") == "Active"
            and b.get("status", "").lower() not in ("out of service", "inactive", "under maintenance")
        ]
        recent_notifications = notifier.get_recent_notifications(limit=4)

        return render_template(
            "dashboard.html",
            user=user,
            total_buses=len(buses),
            available_routes=len(routes),
            active_buses=len(active_buses),
            total_stops=len(stops),
            buses=buses,
            bus_types=bus_types,
            stops=stops,
            recent_history=history[:5],
            recent_notifications=recent_notifications,
        )

    @app.route("/tracking", methods=["GET"])
    @login_required
    def tracking():
        user = get_current_user()
        try:
            buses = storage.get_all_buses(advance_simulation=False)
            routes = storage.get_all_routes()
        except RuntimeError as exc:
            flash(f"Unable to fetch bus tracking data: {exc}", "danger")
            buses, routes = [], []

        return render_template(
            "tracking.html",
            user=user,
            buses=buses,
            routes=routes,
        )

    @app.route("/routes", methods=["GET"])
    def routes():
        user = get_current_user() if session.get("user_id") else None
        try:
            all_routes = storage.get_all_routes()
            all_buses = storage.get_all_buses(advance_simulation=False)
            all_stops = storage.get_all_stops()
            all_bus_types = storage.get_all_bus_types()
            all_fares = storage.get_all_fares()
        except RuntimeError as exc:
            flash(f"Unable to fetch bus routes: {exc}", "danger")
            all_routes, all_buses, all_stops, all_bus_types, all_fares = [], [], [], [], []

        buses_by_route = {}
        for b in all_buses:
            rid = b.get("route_id", "")
            if rid:
                buses_by_route.setdefault(rid, []).append(b)

        route_types = sorted({r.get("route_type", "Regular") for r in all_routes})
        return render_template(
            "routes.html",
            user=user,
            routes=all_routes,
            route_types=route_types,
            buses_by_route=buses_by_route,
            stops=all_stops,
            bus_types=all_bus_types,
            fares=all_fares,
        )

    @app.route("/history", methods=["GET"])
    @login_required
    def history():
        user = get_current_user()
        try:
            journeys = storage.get_user_history(user["user_id"])
            all_routes = storage.get_all_routes()
            all_buses = storage.get_all_buses(advance_simulation=False)
            all_stops = storage.get_all_stops()
        except RuntimeError as exc:
            flash(f"Unable to load travel history: {exc}", "danger")
            journeys, all_routes, all_buses, all_stops = [], [], [], []

        return render_template(
            "history.html",
            user=user,
            journeys=journeys,
            routes=all_routes,
            buses=all_buses,
            stops=all_stops,
        )

    @app.route("/history/add", methods=["POST"])
    @login_required
    def add_history():
        user = get_current_user()
        bus_number = request.form.get("bus_number", "").strip()
        route = request.form.get("route", "").strip()
        starting_point = request.form.get("starting_point", "").strip()
        destination = request.form.get("destination", "").strip()
        status = request.form.get("status", "Completed").strip()

        if not all([bus_number, route, starting_point, destination]):
            flash("Please complete all journey fields before saving.", "danger")
            return redirect(url_for("history"))

        try:
            storage.add_travel_history(
                user_id=user["user_id"],
                bus_number=bus_number,
                route=route,
                starting_point=starting_point,
                destination=destination,
                status=status,
            )
            flash("Journey saved to your Travel History.", "success")
        except RuntimeError as exc:
            flash(f"Failed to save journey: {exc}", "danger")
        return redirect(url_for("history"))

    @app.route("/profile", methods=["GET"])
    @login_required
    def profile():
        user = get_current_user()
        sub_status = notifier.get_email_subscription_status(
            user["email"], config_class.SNS_USER_ALERTS_TOPIC_ARN
        )
        recent_notifications = notifier.get_recent_notifications(limit=6)
        return render_template(
            "profile.html",
            user=user,
            sns_subscription_status=sub_status,
            recent_notifications=recent_notifications,
        )

    @app.route("/profile/update", methods=["POST"])
    @login_required
    def update_profile():
        user = get_current_user()
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()

        if len(name) < 2:
            flash("Full name must be at least 2 characters.", "danger")
            return redirect(url_for("profile"))
        if not PHONE_REGEX.match(phone):
            flash("Please enter a valid phone number (7-20 digits).", "danger")
            return redirect(url_for("profile"))

        try:
            updated = storage.update_user_profile(user["user_id"], name, phone)
            if updated:
                session["user_name"] = updated["name"]
                flash("Profile updated successfully.", "success")
            else:
                flash("Could not locate your account record.", "danger")
        except RuntimeError as exc:
            flash(f"Failed to update profile: {exc}", "danger")

        return redirect(url_for("profile"))

    @app.route("/profile/sns-subscribe", methods=["POST"])
    @login_required
    def profile_sns_subscribe():
        user = get_current_user()
        topic_arn = config_class.SNS_USER_ALERTS_TOPIC_ARN
        result = notifier.subscribe_email(user["email"], topic_arn)
        category = "danger" if result.get("status") == "aws_error" else "info"
        flash(result.get("message", "SNS subscription processed."), category)
        return redirect(url_for("profile"))

    # ------------------------------------------------------------------
    # JSON APIs
    # ------------------------------------------------------------------

    @app.route("/api/buses", methods=["GET"])
    def api_buses():
        simulate = request.args.get("simulate", "1").lower() in ("1", "true", "yes")
        search = request.args.get("q", "").strip().lower()
        route_filter = request.args.get("route_id", "").strip().upper()

        try:
            buses = storage.get_all_buses(advance_simulation=simulate)
            routes = storage.get_all_routes()
        except RuntimeError as exc:
            return jsonify({"error": str(exc)}), 500

        route_map = {r["route_id"]: r for r in routes}
        enriched = []
        for bus in buses:
            route_info = route_map.get(bus.get("route_id"), {})
            item = dict(bus)
            item["route_name"] = route_info.get("route_name", bus.get("route_id", ""))
            item["waypoints"] = route_info.get("waypoints", [])
            item["stops"] = route_info.get("stops", [])
            if route_filter and item.get("route_id", "").upper() != route_filter:
                continue
            if search:
                haystack = " ".join(
                    [
                        str(item.get("bus_number", "")),
                        str(item.get("bus_name", "")),
                        str(item.get("bus_type", "")),
                        str(item.get("route_id", "")),
                        str(item.get("route_name", "")),
                        str(item.get("current_location", "")),
                        str(item.get("destination", "")),
                    ]
                ).lower()
                if search not in haystack:
                    continue
            enriched.append(item)

        return jsonify(
            {
                "buses": enriched,
                "count": len(enriched),
                "is_simulated": True,
                "data_notice": (
                    "Sample/Demo GPS Data: Bus coordinates shown here are simulated "
                    "for demonstration and do not represent live hardware GPS feeds."
                ),
                "mode": "aws" if config_class.USE_AWS else "demo",
                "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            }
        )

    @app.route("/api/buses/notify", methods=["POST"])
    @login_required
    def api_buses_notify():
        user = get_current_user()
        payload = request.get_json(silent=True) or {}
        bus_id = payload.get("bus_id", "").strip()

        try:
            buses = storage.get_all_buses(advance_simulation=False)
        except RuntimeError as exc:
            return jsonify({"error": str(exc)}), 500

        target_bus = next((b for b in buses if b.get("bus_id") == bus_id), None)
        if not target_bus:
            return jsonify({"error": "Bus not found."}), 404

        result = notifier.send_bus_update_alert(user["email"], target_bus)
        status_code = 200 if result.get("sent") else 502
        return jsonify({"bus": target_bus, "notification": result}), status_code

    @app.route("/api/routes", methods=["GET"])
    def api_routes():
        search = request.args.get("q", "").strip().lower()
        route_type = request.args.get("type", "").strip().lower()

        try:
            all_routes = storage.get_all_routes()
        except RuntimeError as exc:
            return jsonify({"error": str(exc)}), 500

        filtered = []
        for route in all_routes:
            if route_type and route.get("route_type", "").lower() != route_type:
                continue
            if search:
                haystack = " ".join(
                    [
                        str(route.get("route_id", "")),
                        str(route.get("route_name", "")),
                        str(route.get("start_location", "")),
                        str(route.get("destination", "")),
                        " ".join(route.get("stops", [])),
                    ]
                ).lower()
                if search not in haystack:
                    continue
            filtered.append(route)

        return jsonify(
            {
                "routes": filtered,
                "count": len(filtered),
                "mode": "aws" if config_class.USE_AWS else "demo",
            }
        )

    @app.route("/api/stops", methods=["GET"])
    def api_stops():
        try:
            stops = storage.get_all_stops()
        except RuntimeError as exc:
            return jsonify({"error": str(exc)}), 500
        return jsonify({"stops": stops, "count": len(stops)})

    @app.route("/api/bus-types", methods=["GET"])
    def api_bus_types():
        try:
            bus_types = storage.get_all_bus_types()
        except RuntimeError as exc:
            return jsonify({"error": str(exc)}), 500
        return jsonify({"bus_types": bus_types, "count": len(bus_types)})

    @app.route("/api/fares/calculate", methods=["GET"])
    def api_fares_calculate():
        bus_type = request.args.get("bus_type", "Express").strip()
        starting_stop = request.args.get("starting_stop", "").strip()
        destination_stop = request.args.get("destination_stop", "").strip()
        if not starting_stop or not destination_stop:
            return jsonify({"error": "Both starting_stop and destination_stop are required."}), 400
        try:
            result = storage.calculate_ticket_fare(bus_type, starting_stop, destination_stop)
            return jsonify(result)
        except RuntimeError as exc:
            return jsonify({"error": str(exc)}), 500

    # ------------------------------------------------------------------
    # Error Handlers
    # ------------------------------------------------------------------

    @app.errorhandler(403)
    def forbidden(_error):
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def internal_error(_error):
        return render_template("errors/500.html"), 500

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=Config.PORT, debug=Config.DEBUG)
