"""Admin authentication, dashboard views, and protected CRUD APIs."""

import logging
from functools import wraps
from typing import Any, Dict, List, Optional, Tuple

from flask import (
    Blueprint,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash

from services.storage import VALID_BUS_STATUSES

logger = logging.getLogger(__name__)


def _parse_float(value: Any, field: str, min_val: Optional[float] = None, max_val: Optional[float] = None) -> Tuple[Optional[float], Optional[str]]:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None, f"{field} must be a valid number."
    if min_val is not None and num < min_val:
        return None, f"{field} must be at least {min_val}."
    if max_val is not None and num > max_val:
        return None, f"{field} must be at most {max_val}."
    return num, None


def _parse_int(value: Any, field: str, min_val: Optional[int] = None, max_val: Optional[int] = None) -> Tuple[Optional[int], Optional[str]]:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return None, f"{field} must be a whole number."
    if min_val is not None and num < min_val:
        return None, f"{field} must be at least {min_val}."
    if max_val is not None and num > max_val:
        return None, f"{field} must be at most {max_val}."
    return num, None


def create_admin_blueprint(storage, config_class) -> Blueprint:
    """Create the /admin Flask Blueprint bound to the shared storage service."""
    admin_bp = Blueprint("admin", __name__, url_prefix="/admin")

    def get_current_admin() -> Optional[Dict[str, Any]]:
        if session.get("role") != "admin" or not session.get("admin_id"):
            return None
        email = session.get("admin_email", "")
        if not email:
            return None
        try:
            admin = storage.get_admin_by_email(email)
            if not admin:
                return None
            return admin
        except RuntimeError as exc:
            logger.error("Failed loading admin session: %s", exc)
            return None

    def admin_required(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            is_api = request.path.startswith("/admin/api/") or request.is_json
            # Logged-in normal user attempting admin access -> explicit 403
            if session.get("user_id") and session.get("role") != "admin":
                if is_api:
                    return jsonify({"error": "Forbidden: Administrator privileges required."}), 403
                flash("Access denied. Administrator privileges are required.", "danger")
                return render_template("errors/403.html"), 403

            admin = get_current_admin()
            if not admin:
                if is_api:
                    return jsonify({"error": "Unauthorized: Admin login required."}), 401
                flash("Please sign in with administrator credentials.", "warning")
                return redirect(url_for("admin.login"))
            return view_func(*args, **kwargs)

        return wrapped

    @admin_bp.app_context_processor
    def inject_admin_globals():
        admin = None
        if session.get("role") == "admin" and session.get("admin_id"):
            admin = {
                "user_id": session.get("admin_id"),
                "name": session.get("admin_name", "Administrator"),
                "email": session.get("admin_email", ""),
            }
        return {"session_admin": admin}

    # ------------------------------------------------------------------
    # Admin Authentication
    # ------------------------------------------------------------------

    @admin_bp.route("/login", methods=["GET"])
    def login():
        if get_current_admin():
            return redirect(url_for("admin.dashboard"))
        return render_template("admin/login.html", email="")

    @admin_bp.route("/login", methods=["POST"])
    def login_post():
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not email or not password:
            flash("Please enter administrator email and password.", "danger")
            return render_template("admin/login.html", email=email), 400

        try:
            admin = storage.get_admin_by_email(email)
        except RuntimeError as exc:
            logger.error("Admin login error: %s", exc)
            flash("Authentication failed due to a storage error.", "danger")
            return render_template("admin/login.html", email=email), 500

        if not admin or not check_password_hash(admin.get("password_hash", ""), password):
            flash("Invalid administrator email or password.", "danger")
            return render_template("admin/login.html", email=email), 401

        # Clear any commuter session and establish dedicated admin session
        session.clear()
        session.permanent = True
        session["admin_id"] = admin["user_id"]
        session["admin_name"] = admin.get("name", "System Administrator")
        session["admin_email"] = admin["email"]
        session["role"] = "admin"

        flash(f"Welcome, {session['admin_name']}!", "success")
        return redirect(url_for("admin.dashboard"))

    @admin_bp.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        flash("Administrator signed out securely.", "info")
        return redirect(url_for("admin.login"))

    # ------------------------------------------------------------------
    # Admin Dashboard & Management Pages
    # ------------------------------------------------------------------

    @admin_bp.route("/", methods=["GET"])
    @admin_bp.route("/dashboard", methods=["GET"])
    @admin_required
    def dashboard():
        buses = storage.get_all_buses(advance_simulation=False)
        bus_types = storage.get_all_bus_types()
        routes = storage.get_all_routes()
        stops = storage.get_all_stops()
        users = [u for u in storage.get_all_users() if u.get("role") != "admin"]
        active_buses = [
            b for b in buses if b.get("operational_status", "Active") == "Active"
        ]

        recent_buses = sorted(
            buses,
            key=lambda b: b.get("created_at", b.get("updated_at", "")),
            reverse=True,
        )[:5]
        recent_routes = sorted(
            routes,
            key=lambda r: r.get("created_at", r.get("updated_at", r.get("route_id", ""))),
            reverse=True,
        )[:5]

        summary = {
            "total_buses": len(buses),
            "total_bus_types": len(bus_types),
            "total_routes": len(routes),
            "total_stops": len(stops),
            "total_users": len(users),
            "active_buses": len(active_buses),
        }
        return render_template(
            "admin/dashboard.html",
            summary=summary,
            recent_buses=recent_buses,
            recent_routes=recent_routes,
        )

    @admin_bp.route("/buses", methods=["GET"])
    @admin_required
    def buses_page():
        buses = storage.get_all_buses(advance_simulation=False)
        bus_types = storage.get_all_bus_types()
        routes = storage.get_all_routes()
        stops = storage.get_all_stops()
        return render_template(
            "admin/buses.html",
            buses=buses,
            bus_types=bus_types,
            routes=routes,
            stops=stops,
            statuses=VALID_BUS_STATUSES,
        )

    @admin_bp.route("/bus-types", methods=["GET"])
    @admin_required
    def bus_types_page():
        bus_types = storage.get_all_bus_types()
        return render_template("admin/bus_types.html", bus_types=bus_types)

    @admin_bp.route("/fares", methods=["GET"])
    @admin_required
    def fares_page():
        fares = storage.get_all_fares()
        bus_types = storage.get_all_bus_types()
        stops = storage.get_all_stops()
        return render_template(
            "admin/fares.html",
            fares=fares,
            bus_types=bus_types,
            stops=stops,
        )

    @admin_bp.route("/stops", methods=["GET"])
    @admin_required
    def stops_page():
        stops = storage.get_all_stops()
        return render_template("admin/stops.html", stops=stops)

    @admin_bp.route("/routes", methods=["GET"])
    @admin_required
    def routes_page():
        routes = storage.get_all_routes()
        stops = storage.get_all_stops()
        buses = storage.get_all_buses(advance_simulation=False)
        bus_types = storage.get_all_bus_types()
        return render_template(
            "admin/routes.html",
            routes=routes,
            stops=stops,
            buses=buses,
            bus_types=bus_types,
        )

    @admin_bp.route("/gps-tracking", methods=["GET"])
    @admin_required
    def gps_tracking_page():
        buses = storage.get_all_buses(advance_simulation=False)
        routes = storage.get_all_routes()
        return render_template(
            "admin/gps_tracking.html",
            buses=buses,
            routes=routes,
        )

    # ------------------------------------------------------------------
    # Protected Admin JSON APIs
    # ------------------------------------------------------------------

    @admin_bp.route("/api/summary", methods=["GET"])
    @admin_required
    def api_summary():
        buses = storage.get_all_buses(advance_simulation=False)
        bus_types = storage.get_all_bus_types()
        routes = storage.get_all_routes()
        stops = storage.get_all_stops()
        users = [u for u in storage.get_all_users() if u.get("role") != "admin"]
        active_buses = [
            b for b in buses if b.get("operational_status", "Active") == "Active"
        ]
        return jsonify(
            {
                "total_buses": len(buses),
                "total_bus_types": len(bus_types),
                "total_routes": len(routes),
                "total_stops": len(stops),
                "total_users": len(users),
                "active_buses": len(active_buses),
            }
        )

    # --- Buses CRUD ---

    @admin_bp.route("/api/buses", methods=["GET"])
    @admin_required
    def api_list_buses():
        q = request.args.get("q", "").strip().lower()
        bus_type = request.args.get("bus_type", "").strip().lower()
        op_status = request.args.get("status", "").strip().lower()

        buses = storage.get_all_buses(advance_simulation=False)
        filtered = []
        for b in buses:
            if bus_type and b.get("bus_type", "").strip().lower() != bus_type:
                continue
            if op_status and b.get("operational_status", "Active").strip().lower() != op_status:
                continue
            if q:
                haystack = " ".join(
                    [
                        str(b.get("bus_id", "")),
                        str(b.get("bus_number", "")),
                        str(b.get("bus_name", "")),
                        str(b.get("bus_type", "")),
                        str(b.get("starting_point", "")),
                        str(b.get("destination", "")),
                        str(b.get("route_id", "")),
                    ]
                ).lower()
                if q not in haystack:
                    continue
            filtered.append(b)
        return jsonify({"buses": filtered, "count": len(filtered)})

    def _validate_bus_payload(data: Dict[str, Any], is_create: bool = True) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        reg_num = (data.get("registration_number") or data.get("bus_number") or "").strip().upper()
        bus_name = (data.get("bus_name") or "").strip()
        bus_type = (data.get("bus_type") or "").strip()
        start_pt = (data.get("starting_point") or "").strip()
        dest = (data.get("destination") or "").strip()
        route_id = (data.get("route_id") or "").strip().upper()
        op_status = (data.get("operational_status") or "Active").strip()

        if not reg_num or len(reg_num) < 4:
            return None, "Registration number is required (minimum 4 characters)."
        if not bus_name or len(bus_name) < 2:
            return None, "Bus name must be at least 2 characters."
        if not bus_type:
            return None, "Bus type is required."
        if op_status not in VALID_BUS_STATUSES:
            return None, f"Status must be one of: {', '.join(VALID_BUS_STATUSES)}."

        raw_capacity = data.get("seating_capacity")
        if raw_capacity in (None, ""):
            capacity = None
        else:
            capacity, err = _parse_int(raw_capacity, "Seating capacity", 5, 120)
            if err:
                return None, err

        if not route_id and (not start_pt or not dest):
            return None, "Provide either an assigned route or starting point and destination."

        cleaned = {
            "bus_id": (data.get("bus_id") or "").strip().upper(),
            "registration_number": reg_num,
            "bus_name": bus_name,
            "bus_type": bus_type,
            "seating_capacity": capacity,
            "starting_point": start_pt,
            "destination": dest,
            "route_id": route_id,
            "operational_status": op_status,
        }
        if "gps_active" in data:
            cleaned["gps_active"] = bool(data["gps_active"])
        return cleaned, None

    @admin_bp.route("/api/buses", methods=["POST"])
    @admin_required
    def api_create_bus():
        payload = request.get_json(silent=True) or {}
        cleaned, err = _validate_bus_payload(payload, is_create=True)
        if err:
            return jsonify({"error": err}), 400
        if cleaned["route_id"] and not storage.get_route(cleaned["route_id"]):
            return jsonify({"error": f"Assigned route '{cleaned['route_id']}' does not exist."}), 400

        existing_buses = storage.get_all_buses(advance_simulation=False)
        if cleaned["bus_id"] and any(b["bus_id"] == cleaned["bus_id"] for b in existing_buses):
            return jsonify({"error": f"Bus ID '{cleaned['bus_id']}' already exists."}), 409
        if any(b.get("bus_number", "").upper() == cleaned["registration_number"] for b in existing_buses):
            return jsonify({"error": f"Registration number '{cleaned['registration_number']}' already exists."}), 409

        bus = storage.create_bus(cleaned)
        return jsonify({"bus": bus, "message": "Bus added successfully."}), 201

    @admin_bp.route("/api/buses/<bus_id>", methods=["PUT"])
    @admin_required
    def api_update_bus(bus_id: str):
        bus_id = bus_id.strip().upper()
        payload = request.get_json(silent=True) or {}
        cleaned, err = _validate_bus_payload(payload, is_create=False)
        if err:
            return jsonify({"error": err}), 400
        if cleaned["route_id"] and not storage.get_route(cleaned["route_id"]):
            return jsonify({"error": f"Assigned route '{cleaned['route_id']}' does not exist."}), 400

        existing_buses = storage.get_all_buses(advance_simulation=False)
        if any(
            b["bus_id"] != bus_id and b.get("bus_number", "").upper() == cleaned["registration_number"]
            for b in existing_buses
        ):
            return jsonify({"error": f"Registration number '{cleaned['registration_number']}' is assigned to another bus."}), 409

        updated = storage.update_bus(bus_id, cleaned)
        if not updated:
            return jsonify({"error": "Bus not found."}), 404
        return jsonify({"bus": updated, "message": "Bus updated successfully."})

    @admin_bp.route("/api/buses/<bus_id>/status", methods=["PATCH"])
    @admin_required
    def api_update_bus_status(bus_id: str):
        bus_id = bus_id.strip().upper()
        payload = request.get_json(silent=True) or {}
        status = (payload.get("operational_status") or "").strip()
        if status not in VALID_BUS_STATUSES:
            return jsonify({"error": f"Invalid status. Choose from {', '.join(VALID_BUS_STATUSES)}."}), 400
        updated = storage.update_bus_status(bus_id, status)
        if not updated:
            return jsonify({"error": "Bus not found."}), 404
        return jsonify({"bus": updated, "message": f"Bus status changed to {status}."})

    @admin_bp.route("/api/buses/<bus_id>", methods=["DELETE"])
    @admin_required
    def api_delete_bus(bus_id: str):
        bus_id = bus_id.strip().upper()
        if not storage.delete_bus(bus_id):
            return jsonify({"error": "Bus not found."}), 404
        return jsonify({"deleted": True, "bus_id": bus_id, "message": "Bus deleted successfully."})

    # --- Bus Types CRUD ---

    def _validate_bus_type(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        type_name = (data.get("type_name") or "").strip()
        description = (data.get("description") or "").strip()
        if not type_name or len(type_name) < 2:
            return None, "Type name is required (minimum 2 characters)."
        capacity, err = _parse_int(data.get("seating_capacity"), "Seating capacity", 5, 120)
        if err:
            return None, err
        base_fare, err = _parse_float(data.get("base_fare"), "Base fare", 0.0, 10000.0)
        if err:
            return None, err
        price_per_km, err = _parse_float(data.get("price_per_km", 1.5), "Price per KM", 0.1, 500.0)
        if err:
            return None, err
        minimum_fare, err = _parse_float(data.get("minimum_fare", base_fare), "Minimum fare", 0.0, 10000.0)
        if err:
            return None, err
        return {
            "type_id": (data.get("type_id") or "").strip().upper(),
            "type_name": type_name,
            "description": description,
            "seating_capacity": capacity,
            "base_fare": base_fare,
            "price_per_km": price_per_km,
            "minimum_fare": minimum_fare,
        }, None

    @admin_bp.route("/api/bus-types", methods=["GET"])
    @admin_required
    def api_list_bus_types():
        items = storage.get_all_bus_types()
        return jsonify({"bus_types": items, "count": len(items)})

    @admin_bp.route("/api/bus-types", methods=["POST"])
    @admin_required
    def api_create_bus_type():
        payload = request.get_json(silent=True) or {}
        cleaned, err = _validate_bus_type(payload)
        if err:
            return jsonify({"error": err}), 400
        existing = storage.get_all_bus_types()
        if any(bt["type_name"].lower() == cleaned["type_name"].lower() for bt in existing):
            return jsonify({"error": f"Bus type '{cleaned['type_name']}' already exists."}), 409
        created = storage.create_bus_type(cleaned)
        return jsonify({"bus_type": created, "message": "Bus type added successfully."}), 201

    @admin_bp.route("/api/bus-types/<type_id>", methods=["PUT"])
    @admin_required
    def api_update_bus_type(type_id: str):
        type_id = type_id.strip().upper()
        payload = request.get_json(silent=True) or {}
        cleaned, err = _validate_bus_type(payload)
        if err:
            return jsonify({"error": err}), 400
        existing = storage.get_all_bus_types()
        if any(
            bt["type_id"] != type_id and bt["type_name"].lower() == cleaned["type_name"].lower()
            for bt in existing
        ):
            return jsonify({"error": f"Bus type '{cleaned['type_name']}' already exists."}), 409
        updated = storage.update_bus_type(type_id, cleaned)
        if not updated:
            return jsonify({"error": "Bus type not found."}), 404
        return jsonify({"bus_type": updated, "message": "Bus type updated successfully."})

    @admin_bp.route("/api/bus-types/<type_id>", methods=["DELETE"])
    @admin_required
    def api_delete_bus_type(type_id: str):
        type_id = type_id.strip().upper()
        if not storage.delete_bus_type(type_id):
            return jsonify({"error": "Bus type not found."}), 404
        return jsonify({"deleted": True, "type_id": type_id, "message": "Bus type deleted."})

    # --- Bus Stops CRUD ---

    def _validate_stop(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        stop_name = (data.get("stop_name") or "").strip()
        district = (data.get("district") or "").strip()
        state = (data.get("state") or "Andhra Pradesh").strip()
        if not stop_name or len(stop_name) < 2:
            return None, "Stop name is required (minimum 2 characters)."
        if not district:
            return None, "District is required."
        lat, err = _parse_float(data.get("latitude"), "Latitude", -90.0, 90.0)
        if err:
            return None, err
        lng, err = _parse_float(data.get("longitude"), "Longitude", -180.0, 180.0)
        if err:
            return None, err
        return {
            "stop_id": (data.get("stop_id") or "").strip().upper(),
            "stop_name": stop_name,
            "district": district,
            "state": state,
            "latitude": lat,
            "longitude": lng,
        }, None

    @admin_bp.route("/api/stops", methods=["GET"])
    @admin_required
    def api_list_stops():
        q = request.args.get("q", "").strip().lower()
        stops = storage.get_all_stops()
        if q:
            stops = [
                s for s in stops
                if q in f"{s.get('stop_id', '')} {s.get('stop_name', '')} {s.get('district', '')} {s.get('state', '')}".lower()
            ]
        return jsonify({"stops": stops, "count": len(stops)})

    @admin_bp.route("/api/stops", methods=["POST"])
    @admin_required
    def api_create_stop():
        payload = request.get_json(silent=True) or {}
        cleaned, err = _validate_stop(payload)
        if err:
            return jsonify({"error": err}), 400
        existing = storage.get_all_stops()
        if any(s["stop_name"].lower() == cleaned["stop_name"].lower() for s in existing):
            return jsonify({"error": f"Stop '{cleaned['stop_name']}' already exists."}), 409
        created = storage.create_stop(cleaned)
        return jsonify({"stop": created, "message": "Bus stop added successfully."}), 201

    @admin_bp.route("/api/stops/<stop_id>", methods=["PUT"])
    @admin_required
    def api_update_stop(stop_id: str):
        stop_id = stop_id.strip().upper()
        payload = request.get_json(silent=True) or {}
        cleaned, err = _validate_stop(payload)
        if err:
            return jsonify({"error": err}), 400
        existing = storage.get_all_stops()
        if any(
            s["stop_id"] != stop_id and s["stop_name"].lower() == cleaned["stop_name"].lower()
            for s in existing
        ):
            return jsonify({"error": f"Stop '{cleaned['stop_name']}' already exists."}), 409
        updated = storage.update_stop(stop_id, cleaned)
        if not updated:
            return jsonify({"error": "Bus stop not found."}), 404
        return jsonify({"stop": updated, "message": "Bus stop updated successfully."})

    @admin_bp.route("/api/stops/<stop_id>", methods=["DELETE"])
    @admin_required
    def api_delete_stop(stop_id: str):
        stop_id = stop_id.strip().upper()
        if not storage.delete_stop(stop_id):
            return jsonify({"error": "Bus stop not found."}), 404
        return jsonify({"deleted": True, "stop_id": stop_id, "message": "Bus stop deleted."})

    # --- Bus Fares CRUD ---

    def _validate_fare(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        bus_type = (data.get("bus_type") or "").strip()
        starting_stop = (data.get("starting_stop") or "").strip()
        destination_stop = (data.get("destination_stop") or "").strip()
        if not bus_type:
            return None, "Bus type is required."
        if not starting_stop or not destination_stop:
            return None, "Starting stop and destination stop are required."
        if starting_stop.lower() == destination_stop.lower():
            return None, "Starting stop and destination stop must be different."
        distance_km, err = _parse_float(data.get("distance_km"), "Distance (KM)", 0.1, 5000.0)
        if err:
            return None, err
        price_per_km, err = _parse_float(data.get("price_per_km"), "Price per KM", 0.1, 500.0)
        if err:
            return None, err
        base_fare, err = _parse_float(data.get("base_fare", 0.0), "Base fare", 0.0, 10000.0)
        if err:
            return None, err
        minimum_fare, err = _parse_float(data.get("minimum_fare", base_fare), "Minimum ticket price", 0.0, 10000.0)
        if err:
            return None, err
        return {
            "fare_id": (data.get("fare_id") or "").strip().upper(),
            "bus_type": bus_type,
            "starting_stop": starting_stop,
            "destination_stop": destination_stop,
            "distance_km": distance_km,
            "price_per_km": price_per_km,
            "base_fare": base_fare,
            "minimum_fare": minimum_fare,
        }, None

    @admin_bp.route("/api/fares", methods=["GET"])
    @admin_required
    def api_list_fares():
        q = request.args.get("q", "").strip().lower()
        bus_type = request.args.get("bus_type", "").strip().lower()
        fares = storage.get_all_fares()
        filtered = []
        for f in fares:
            if bus_type and f.get("bus_type", "").strip().lower() != bus_type:
                continue
            if q:
                haystack = f"{f.get('fare_id', '')} {f.get('bus_type', '')} {f.get('starting_stop', '')} {f.get('destination_stop', '')}".lower()
                if q not in haystack:
                    continue
            filtered.append(f)
        return jsonify({"fares": filtered, "count": len(filtered)})

    @admin_bp.route("/api/fares", methods=["POST"])
    @admin_required
    def api_create_fare():
        payload = request.get_json(silent=True) or {}
        cleaned, err = _validate_fare(payload)
        if err:
            return jsonify({"error": err}), 400
        created = storage.create_fare(cleaned)
        return jsonify({"fare": created, "message": "Ticket fare added successfully."}), 201

    @admin_bp.route("/api/fares/<fare_id>", methods=["PUT"])
    @admin_required
    def api_update_fare(fare_id: str):
        fare_id = fare_id.strip().upper()
        payload = request.get_json(silent=True) or {}
        cleaned, err = _validate_fare(payload)
        if err:
            return jsonify({"error": err}), 400
        updated = storage.update_fare(fare_id, cleaned)
        if not updated:
            return jsonify({"error": "Fare record not found."}), 404
        return jsonify({"fare": updated, "message": "Ticket fare updated successfully."})

    @admin_bp.route("/api/fares/<fare_id>", methods=["DELETE"])
    @admin_required
    def api_delete_fare(fare_id: str):
        fare_id = fare_id.strip().upper()
        if not storage.delete_fare(fare_id):
            return jsonify({"error": "Fare record not found."}), 404
        return jsonify({"deleted": True, "fare_id": fare_id, "message": "Fare deleted."})

    @admin_bp.route("/api/fares/calculate", methods=["POST"])
    @admin_required
    def api_calculate_fare():
        payload = request.get_json(silent=True) or {}
        bus_type = (payload.get("bus_type") or "Express").strip()
        starting_stop = (payload.get("starting_stop") or "").strip()
        destination_stop = (payload.get("destination_stop") or "").strip()
        if not starting_stop or not destination_stop:
            return jsonify({"error": "Starting stop and destination stop are required."}), 400
        dist = payload.get("distance_km")
        if dist not in (None, ""):
            dist, err = _parse_float(dist, "Distance (KM)", 0.0, 5000.0)
            if err:
                return jsonify({"error": err}), 400
        else:
            dist = None
        result = storage.calculate_ticket_fare(bus_type, starting_stop, destination_stop, dist)
        return jsonify(result)

    # --- Routes CRUD ---

    def _validate_route(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        route_name = (data.get("route_name") or "").strip()
        start_loc = (data.get("start_location") or "").strip()
        dest = (data.get("destination") or "").strip()
        est_time = (data.get("estimated_time") or "").strip()
        if not route_name or len(route_name) < 3:
            return None, "Route name is required (minimum 3 characters)."
        if not start_loc or not dest:
            return None, "Starting stop and destination stop are required."
        if start_loc.lower() == dest.lower():
            return None, "Starting stop and destination stop must be different."
        if not est_time:
            return None, "Estimated duration is required."

        raw_stops = data.get("stops", [])
        if isinstance(raw_stops, str):
            stops = [s.strip() for s in raw_stops.split(",") if s.strip()]
        elif isinstance(raw_stops, list):
            stops = [str(s).strip() for s in raw_stops if str(s).strip()]
        else:
            return None, "Stops must be a list of stop names."

        distance_km = data.get("distance_km")
        if distance_km not in (None, ""):
            distance_km, err = _parse_float(distance_km, "Total distance (KM)", 0.5, 5000.0)
            if err:
                return None, err
        else:
            distance_km = None

        return {
            "route_id": (data.get("route_id") or "").strip().upper(),
            "route_name": route_name,
            "start_location": start_loc,
            "destination": dest,
            "stops": stops,
            "estimated_time": est_time,
            "frequency": (data.get("frequency") or "Every 30 mins").strip(),
            "route_type": (data.get("route_type") or "Express").strip(),
            "distance_km": distance_km,
            "assigned_bus_id": (data.get("assigned_bus_id") or "").strip().upper(),
        }, None

    @admin_bp.route("/api/routes", methods=["GET"])
    @admin_required
    def api_list_routes():
        q = request.args.get("q", "").strip().lower()
        routes = storage.get_all_routes()
        if q:
            routes = [
                r for r in routes
                if q in f"{r.get('route_id', '')} {r.get('route_name', '')} {r.get('start_location', '')} {r.get('destination', '')} {' '.join(r.get('stops', []))}".lower()
            ]
        return jsonify({"routes": routes, "count": len(routes)})

    @admin_bp.route("/api/routes", methods=["POST"])
    @admin_required
    def api_create_route():
        payload = request.get_json(silent=True) or {}
        cleaned, err = _validate_route(payload)
        if err:
            return jsonify({"error": err}), 400
        if cleaned["route_id"] and storage.get_route(cleaned["route_id"]):
            return jsonify({"error": f"Route ID '{cleaned['route_id']}' already exists."}), 409
        if cleaned["assigned_bus_id"] and not storage.get_bus(cleaned["assigned_bus_id"]):
            return jsonify({"error": f"Assigned bus '{cleaned['assigned_bus_id']}' does not exist."}), 400
        created = storage.create_route(cleaned)
        return jsonify({"route": created, "message": "Route created successfully."}), 201

    @admin_bp.route("/api/routes/<route_id>", methods=["PUT"])
    @admin_required
    def api_update_route(route_id: str):
        route_id = route_id.strip().upper()
        payload = request.get_json(silent=True) or {}
        cleaned, err = _validate_route(payload)
        if err:
            return jsonify({"error": err}), 400
        if cleaned["assigned_bus_id"] and not storage.get_bus(cleaned["assigned_bus_id"]):
            return jsonify({"error": f"Assigned bus '{cleaned['assigned_bus_id']}' does not exist."}), 400
        updated = storage.update_route(route_id, cleaned)
        if not updated:
            return jsonify({"error": "Route not found."}), 404
        return jsonify({"route": updated, "message": "Route updated successfully."})

    @admin_bp.route("/api/routes/<route_id>/assign-bus", methods=["PATCH"])
    @admin_required
    def api_assign_bus_to_route(route_id: str):
        route_id = route_id.strip().upper()
        route = storage.get_route(route_id)
        if not route:
            return jsonify({"error": "Route not found."}), 404
        payload = request.get_json(silent=True) or {}
        bus_id = (payload.get("bus_id") or "").strip().upper()
        if bus_id and not storage.get_bus(bus_id):
            return jsonify({"error": f"Bus '{bus_id}' not found."}), 404
        updated = storage.update_route(route_id, {**route, "assigned_bus_id": bus_id})
        return jsonify(
            {
                "route": updated,
                "message": f"Bus {bus_id} assigned to route {route_id}." if bus_id else f"Bus unassigned from route {route_id}.",
            }
        )

    @admin_bp.route("/api/routes/<route_id>", methods=["DELETE"])
    @admin_required
    def api_delete_route(route_id: str):
        route_id = route_id.strip().upper()
        if not storage.delete_route(route_id):
            return jsonify({"error": "Route not found."}), 404
        return jsonify({"deleted": True, "route_id": route_id, "message": "Route deleted."})

    # --- GPS Simulation Controls ---

    @admin_bp.route("/api/gps/toggle", methods=["POST"])
    @admin_required
    def api_toggle_gps():
        payload = request.get_json(silent=True) or {}
        if "gps_active" not in payload:
            return jsonify({"error": "gps_active boolean is required."}), 400
        gps_active = bool(payload["gps_active"])
        bus_id = (payload.get("bus_id") or "").strip().upper()
        if bus_id:
            bus = storage.toggle_bus_gps(bus_id, gps_active)
            if not bus:
                return jsonify({"error": "Bus not found."}), 404
            return jsonify(
                {
                    "bus": bus,
                    "message": f"Simulated GPS tracking {'activated' if gps_active else 'deactivated'} for {bus['bus_number']}.",
                }
            )
        buses = storage.set_all_gps_active(gps_active)
        return jsonify(
            {
                "buses": buses,
                "count": len(buses),
                "message": f"Simulated GPS tracking {'activated' if gps_active else 'deactivated'} for active fleet.",
            }
        )

    @admin_bp.route("/api/gps/step", methods=["POST"])
    @admin_required
    def api_step_gps():
        buses = storage.get_all_buses(advance_simulation=True)
        return jsonify(
            {
                "buses": buses,
                "count": len(buses),
                "is_simulated": True,
                "message": "Simulated GPS coordinates advanced one waypoint for active GPS buses.",
            }
        )

    return admin_bp
