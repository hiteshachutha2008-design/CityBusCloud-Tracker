"""Unified storage layer supporting Amazon DynamoDB and Local Demo Mode."""

import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError
from werkzeug.security import generate_password_hash

from config import Config
from services.seed_data import (
    SAMPLE_BUS_TYPES,
    SAMPLE_FARES,
    SAMPLE_ROUTES,
    SAMPLE_STOPS,
    build_initial_buses,
    build_sample_history,
    compute_fare_total,
    haversine_km,
)

logger = logging.getLogger(__name__)

VALID_BUS_STATUSES = ("Active", "Inactive", "Under Maintenance")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _to_dynamodb(obj: Any) -> Any:
    """Recursively convert floats to Decimal for DynamoDB compatibility."""
    if isinstance(obj, float):
        return Decimal(str(round(obj, 6)))
    if isinstance(obj, dict):
        return {k: _to_dynamodb(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_to_dynamodb(v) for v in obj]
    return obj


def _from_dynamodb(obj: Any) -> Any:
    """Recursively convert DynamoDB Decimal values back to int or float."""
    if isinstance(obj, Decimal):
        if obj % 1 == 0:
            return int(obj)
        return float(obj)
    if isinstance(obj, dict):
        return {k: _from_dynamodb(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_from_dynamodb(v) for v in obj]
    return obj


class StorageService:
    """Handles CRUD operations against Amazon DynamoDB or local JSON demo storage."""

    def __init__(self, config=Config):
        self.config = config
        self.use_aws = config.USE_AWS
        self.db_path: Path = config.DEMO_DB_PATH
        self._lock = threading.RLock()
        self._dynamodb = None

        if not self.use_aws:
            self._ensure_demo_db()

    @property
    def dynamodb(self):
        if self._dynamodb is None:
            self._dynamodb = boto3.resource(
                "dynamodb", region_name=self.config.AWS_REGION
            )
        return self._dynamodb

    def _table(self, name: str):
        return self.dynamodb.Table(name)

    def _ensure_demo_db(self) -> None:
        """Create and seed/migrate the local JSON demo database."""
        with self._lock:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            if not self.db_path.exists():
                demo_user_id = "demo-user-001"
                now = _utc_now()
                initial_data = {
                    "Users": [
                        {
                            "user_id": demo_user_id,
                            "name": "Aarav Sharma",
                            "email": "demo@citybus.local",
                            "phone": "+91 9876543210",
                            "password_hash": generate_password_hash("Demo@1234"),
                            "role": "user",
                            "created_at": now,
                        }
                    ],
                    "BusRoutes": [dict(r) for r in SAMPLE_ROUTES],
                    "BusTracking": build_initial_buses(),
                    "TravelHistory": build_sample_history(demo_user_id),
                    "BusTypes": [dict(t) for t in SAMPLE_BUS_TYPES],
                    "BusStops": [dict(s) for s in SAMPLE_STOPS],
                    "BusFares": [dict(f) for f in SAMPLE_FARES],
                }
                self._migrate_demo_data(initial_data)
                self.db_path.write_text(
                    json.dumps(initial_data, indent=2), encoding="utf-8"
                )
                return

            # Migrate an existing demo_db.json to include new admin collections
            try:
                data = json.loads(self.db_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return
            if self._migrate_demo_data(data):
                self.db_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _migrate_demo_data(self, data: Dict[str, List[Dict[str, Any]]]) -> bool:
        """Ensure new admin collections and default fields exist on demo data."""
        changed = False
        now = _utc_now()

        for key in (
            "Users",
            "BusRoutes",
            "BusTracking",
            "TravelHistory",
            "BusTypes",
            "BusStops",
            "BusFares",
        ):
            if key not in data or not isinstance(data[key], list):
                data[key] = []
                changed = True

        # Ensure every user has a role field
        has_admin = False
        for user in data["Users"]:
            if not user.get("role"):
                user["role"] = "user"
                changed = True
            if user.get("role") == "admin":
                has_admin = True

        # Seed demo admin in Local Demo Mode only when no admin exists
        if not has_admin and not self.use_aws:
            admin_email = getattr(self.config, "ADMIN_EMAIL", "admin@citybus.local")
            admin_name = getattr(self.config, "ADMIN_NAME", "System Administrator")
            admin_hash = getattr(self.config, "ADMIN_PASSWORD_HASH", "") or generate_password_hash("Admin@1234")
            data["Users"].append(
                {
                    "user_id": "admin-001",
                    "name": admin_name,
                    "email": admin_email,
                    "phone": "+91 9000000001",
                    "password_hash": admin_hash,
                    "role": "admin",
                    "created_at": now,
                }
            )
            changed = True

        if not data["BusTypes"]:
            data["BusTypes"] = [dict(t, created_at=now) for t in SAMPLE_BUS_TYPES]
            changed = True

        if not data["BusStops"]:
            data["BusStops"] = [dict(s, created_at=now) for s in SAMPLE_STOPS]
            changed = True

        if not data["BusFares"]:
            data["BusFares"] = [dict(f, created_at=now) for f in SAMPLE_FARES]
            changed = True

        if not data["BusRoutes"]:
            data["BusRoutes"] = [dict(r) for r in SAMPLE_ROUTES]
            changed = True

        if not data["BusTracking"]:
            data["BusTracking"] = build_initial_buses()
            changed = True

        # Enrich existing routes & buses with new metadata if missing
        route_defaults = {r["route_id"]: r for r in SAMPLE_ROUTES}
        for route in data["BusRoutes"]:
            ref = route_defaults.get(route.get("route_id"), {})
            if "distance_km" not in route:
                route["distance_km"] = ref.get(
                    "distance_km", self._estimate_waypoints_distance(route.get("waypoints", []))
                )
                changed = True
            if "assigned_bus_id" not in route and ref.get("assigned_bus_id"):
                route["assigned_bus_id"] = ref["assigned_bus_id"]
                changed = True

        bus_defaults = {b["bus_id"]: b for b in build_initial_buses()}
        for bus in data["BusTracking"]:
            ref = bus_defaults.get(bus.get("bus_id"), {})
            if "registration_number" not in bus:
                bus["registration_number"] = bus.get("bus_number", "")
                changed = True
            if "bus_name" not in bus:
                bus["bus_name"] = ref.get("bus_name", f"City Bus {bus.get('bus_id', '')}")
                changed = True
            if "bus_type" not in bus:
                bus["bus_type"] = ref.get("bus_type", "Express")
                changed = True
            if "seating_capacity" not in bus:
                bus["seating_capacity"] = ref.get("seating_capacity", 48)
                changed = True
            if "starting_point" not in bus:
                route = next(
                    (r for r in data["BusRoutes"] if r.get("route_id") == bus.get("route_id")),
                    {},
                )
                bus["starting_point"] = ref.get(
                    "starting_point", route.get("start_location", bus.get("current_location", ""))
                )
                changed = True
            if "operational_status" not in bus:
                bus["operational_status"] = "Active"
                changed = True
            if "gps_active" not in bus:
                bus["gps_active"] = bus.get("operational_status", "Active") == "Active"
                changed = True

        return changed

    def _read_demo_db(self) -> Dict[str, List[Dict[str, Any]]]:
        self._ensure_demo_db()
        try:
            data = json.loads(self.db_path.read_text(encoding="utf-8"))
            self._migrate_demo_data(data)
            return data
        except (json.JSONDecodeError, OSError):
            fallback = {
                "Users": [],
                "BusRoutes": [dict(r) for r in SAMPLE_ROUTES],
                "BusTracking": build_initial_buses(),
                "TravelHistory": [],
                "BusTypes": [dict(t) for t in SAMPLE_BUS_TYPES],
                "BusStops": [dict(s) for s in SAMPLE_STOPS],
                "BusFares": [dict(f) for f in SAMPLE_FARES],
            }
            self._migrate_demo_data(fallback)
            return fallback

    def _write_demo_db(self, data: Dict[str, List[Dict[str, Any]]]) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    # ------------------------------------------------------------------
    # Generic Collection Helpers (Demo JSON + AWS DynamoDB)
    # ------------------------------------------------------------------

    def _list_collection(
        self,
        collection_key: str,
        table_name: str,
        sort_key: str,
        default_items: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        if not self.use_aws:
            with self._lock:
                db = self._read_demo_db()
                items = [dict(i) for i in db.get(collection_key, [])]
                return sorted(items, key=lambda x: str(x.get(sort_key, "")))

        try:
            table = self._table(table_name)
            resp = table.scan()
            items = [_from_dynamodb(i) for i in resp.get("Items", [])]
            while "LastEvaluatedKey" in resp:
                resp = table.scan(ExclusiveStartKey=resp["LastEvaluatedKey"])
                items.extend(_from_dynamodb(i) for i in resp.get("Items", []))
            if not items and default_items:
                items = [dict(i) for i in default_items]
            return sorted(items, key=lambda x: str(x.get(sort_key, "")))
        except (ClientError, NoCredentialsError, BotoCoreError) as exc:
            logger.error("DynamoDB scan error (%s): %s", table_name, exc)
            raise RuntimeError(f"DynamoDB error while loading {collection_key}: {exc}") from exc

    def _get_item(
        self, collection_key: str, table_name: str, key_name: str, key_value: str
    ) -> Optional[Dict[str, Any]]:
        if not self.use_aws:
            with self._lock:
                db = self._read_demo_db()
                for item in db.get(collection_key, []):
                    if item.get(key_name) == key_value:
                        return dict(item)
            return None

        try:
            table = self._table(table_name)
            resp = table.get_item(Key={key_name: key_value})
            item = resp.get("Item")
            return _from_dynamodb(item) if item else None
        except (ClientError, NoCredentialsError, BotoCoreError) as exc:
            logger.error("DynamoDB get_item error (%s): %s", table_name, exc)
            raise RuntimeError(f"DynamoDB error while fetching {collection_key}: {exc}") from exc

    def _put_item(
        self, collection_key: str, table_name: str, key_name: str, item: Dict[str, Any]
    ) -> Dict[str, Any]:
        if not self.use_aws:
            with self._lock:
                db = self._read_demo_db()
                items = db.setdefault(collection_key, [])
                for idx, existing in enumerate(items):
                    if existing.get(key_name) == item.get(key_name):
                        items[idx] = dict(item)
                        self._write_demo_db(db)
                        return dict(item)
                items.append(dict(item))
                self._write_demo_db(db)
            return dict(item)

        try:
            table = self._table(table_name)
            table.put_item(Item=_to_dynamodb(item))
            return dict(item)
        except (ClientError, NoCredentialsError, BotoCoreError) as exc:
            logger.error("DynamoDB put_item error (%s): %s", table_name, exc)
            raise RuntimeError(f"DynamoDB error while saving {collection_key}: {exc}") from exc

    def _delete_item(
        self, collection_key: str, table_name: str, key_name: str, key_value: str
    ) -> bool:
        if not self.use_aws:
            with self._lock:
                db = self._read_demo_db()
                items = db.get(collection_key, [])
                new_items = [i for i in items if i.get(key_name) != key_value]
                if len(new_items) == len(items):
                    return False
                db[collection_key] = new_items
                self._write_demo_db(db)
            return True

        try:
            table = self._table(table_name)
            resp = table.delete_item(Key={key_name: key_value}, ReturnValues="ALL_OLD")
            return bool(resp.get("Attributes"))
        except (ClientError, NoCredentialsError, BotoCoreError) as exc:
            logger.error("DynamoDB delete_item error (%s): %s", table_name, exc)
            raise RuntimeError(f"DynamoDB error while deleting {collection_key}: {exc}") from exc

    # ------------------------------------------------------------------
    # Users & Admins
    # ------------------------------------------------------------------

    def get_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        normalized = email.strip().lower()
        if not self.use_aws:
            with self._lock:
                db = self._read_demo_db()
                for user in db["Users"]:
                    if user.get("email", "").lower() == normalized:
                        return dict(user)
            return None

        try:
            table = self._table(self.config.DYNAMODB_USERS_TABLE)
            resp = table.query(
                IndexName="email-index",
                KeyConditionExpression=Key("email").eq(normalized),
                Limit=1,
            )
            items = resp.get("Items", [])
            return _from_dynamodb(items[0]) if items else None
        except (ClientError, NoCredentialsError, BotoCoreError) as exc:
            logger.error("DynamoDB get_user_by_email error: %s", exc)
            raise RuntimeError(f"DynamoDB error while checking email: {exc}") from exc

    def get_user_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        return self._get_item("Users", self.config.DYNAMODB_USERS_TABLE, "user_id", user_id)

    def get_all_users(self) -> List[Dict[str, Any]]:
        return self._list_collection("Users", self.config.DYNAMODB_USERS_TABLE, "created_at")

    def get_admin_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        """Resolve an admin account from environment config or Users storage."""
        normalized = email.strip().lower()
        env_email = getattr(self.config, "ADMIN_EMAIL", "").strip().lower()
        env_hash = getattr(self.config, "ADMIN_PASSWORD_HASH", "").strip()
        if env_email and env_hash and normalized == env_email:
            return {
                "user_id": "env-admin",
                "name": getattr(self.config, "ADMIN_NAME", "System Administrator"),
                "email": env_email,
                "password_hash": env_hash,
                "role": "admin",
            }
        user = self.get_user_by_email(normalized)
        if user and user.get("role") == "admin":
            return user
        return None

    def create_user(
        self,
        name: str,
        email: str,
        phone: str,
        password_hash: str,
        role: str = "user",
    ) -> Dict[str, Any]:
        user_id = f"USR-{uuid.uuid4().hex[:10].upper()}"
        now = _utc_now()
        user = {
            "user_id": user_id,
            "name": name.strip(),
            "email": email.strip().lower(),
            "phone": phone.strip(),
            "password_hash": password_hash,
            "role": role,
            "created_at": now,
        }
        starter_history = build_sample_history(user_id) if role != "admin" else []

        if not self.use_aws:
            with self._lock:
                db = self._read_demo_db()
                db["Users"].append(user)
                if starter_history:
                    db["TravelHistory"].extend(starter_history)
                self._write_demo_db(db)
            return dict(user)

        try:
            users_table = self._table(self.config.DYNAMODB_USERS_TABLE)
            users_table.put_item(
                Item=_to_dynamodb(user),
                ConditionExpression="attribute_not_exists(user_id)",
            )
            if starter_history:
                history_table = self._table(self.config.DYNAMODB_HISTORY_TABLE)
                with history_table.batch_writer() as batch:
                    for entry in starter_history:
                        batch.put_item(Item=_to_dynamodb(entry))
            return user
        except (ClientError, NoCredentialsError, BotoCoreError) as exc:
            logger.error("DynamoDB create_user error: %s", exc)
            raise RuntimeError(f"DynamoDB error while creating user: {exc}") from exc

    def update_user_profile(
        self, user_id: str, name: str, phone: str
    ) -> Optional[Dict[str, Any]]:
        if not self.use_aws:
            with self._lock:
                db = self._read_demo_db()
                for user in db["Users"]:
                    if user.get("user_id") == user_id:
                        user["name"] = name.strip()
                        user["phone"] = phone.strip()
                        self._write_demo_db(db)
                        return dict(user)
            return None

        try:
            table = self._table(self.config.DYNAMODB_USERS_TABLE)
            resp = table.update_item(
                Key={"user_id": user_id},
                UpdateExpression="SET #n = :name, phone = :phone",
                ExpressionAttributeNames={"#n": "name"},
                ExpressionAttributeValues={
                    ":name": name.strip(),
                    ":phone": phone.strip(),
                },
                ReturnValues="ALL_NEW",
            )
            attrs = resp.get("Attributes")
            return _from_dynamodb(attrs) if attrs else None
        except (ClientError, NoCredentialsError, BotoCoreError) as exc:
            logger.error("DynamoDB update_user_profile error: %s", exc)
            raise RuntimeError(f"DynamoDB error while updating profile: {exc}") from exc

    # ------------------------------------------------------------------
    # Bus Types
    # ------------------------------------------------------------------

    def get_all_bus_types(self) -> List[Dict[str, Any]]:
        return self._list_collection(
            "BusTypes",
            self.config.DYNAMODB_BUS_TYPES_TABLE,
            "type_id",
            default_items=SAMPLE_BUS_TYPES,
        )

    def get_bus_type(self, type_id: str) -> Optional[Dict[str, Any]]:
        return self._get_item(
            "BusTypes", self.config.DYNAMODB_BUS_TYPES_TABLE, "type_id", type_id
        )

    def get_bus_type_by_name(self, type_name: str) -> Optional[Dict[str, Any]]:
        target = type_name.strip().lower()
        for bt in self.get_all_bus_types():
            if bt.get("type_name", "").strip().lower() == target:
                return bt
        return None

    def create_bus_type(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        type_id = (payload.get("type_id") or "").strip().upper()
        if not type_id:
            type_id = f"BT-{uuid.uuid4().hex[:6].upper()}"
        now = _utc_now()
        item = {
            "type_id": type_id,
            "type_name": payload["type_name"].strip(),
            "description": (payload.get("description") or "").strip(),
            "seating_capacity": int(payload["seating_capacity"]),
            "base_fare": round(float(payload["base_fare"]), 2),
            "price_per_km": round(float(payload.get("price_per_km", 1.5)), 2),
            "minimum_fare": round(float(payload.get("minimum_fare", payload["base_fare"])), 2),
            "created_at": now,
            "updated_at": now,
        }
        return self._put_item("BusTypes", self.config.DYNAMODB_BUS_TYPES_TABLE, "type_id", item)

    def update_bus_type(self, type_id: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        existing = self.get_bus_type(type_id)
        if not existing:
            return None
        updated = {
            **existing,
            "type_name": payload["type_name"].strip(),
            "description": (payload.get("description") or "").strip(),
            "seating_capacity": int(payload["seating_capacity"]),
            "base_fare": round(float(payload["base_fare"]), 2),
            "price_per_km": round(
                float(payload.get("price_per_km", existing.get("price_per_km", 1.5))), 2
            ),
            "minimum_fare": round(
                float(payload.get("minimum_fare", existing.get("minimum_fare", payload["base_fare"]))), 2
            ),
            "updated_at": _utc_now(),
        }
        return self._put_item("BusTypes", self.config.DYNAMODB_BUS_TYPES_TABLE, "type_id", updated)

    def delete_bus_type(self, type_id: str) -> bool:
        return self._delete_item(
            "BusTypes", self.config.DYNAMODB_BUS_TYPES_TABLE, "type_id", type_id
        )

    # ------------------------------------------------------------------
    # Bus Stops
    # ------------------------------------------------------------------

    def get_all_stops(self) -> List[Dict[str, Any]]:
        return self._list_collection(
            "BusStops",
            self.config.DYNAMODB_STOPS_TABLE,
            "stop_name",
            default_items=SAMPLE_STOPS,
        )

    def get_stop(self, stop_id: str) -> Optional[Dict[str, Any]]:
        return self._get_item(
            "BusStops", self.config.DYNAMODB_STOPS_TABLE, "stop_id", stop_id
        )

    def get_stop_by_name(self, stop_name: str) -> Optional[Dict[str, Any]]:
        target = stop_name.strip().lower()
        alias_map = {
            "vijayawada pandit nehru bus station": "vijayawada pnbs",
        }
        canonical = alias_map.get(target, target)
        for stop in self.get_all_stops():
            name_lower = stop.get("stop_name", "").strip().lower()
            if name_lower in (target, canonical):
                return stop
        return None

    def create_stop(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        stop_id = (payload.get("stop_id") or "").strip().upper()
        if not stop_id:
            stop_id = f"STP-{uuid.uuid4().hex[:6].upper()}"
        now = _utc_now()
        item = {
            "stop_id": stop_id,
            "stop_name": payload["stop_name"].strip(),
            "district": payload["district"].strip(),
            "state": (payload.get("state") or "Andhra Pradesh").strip(),
            "latitude": round(float(payload["latitude"]), 6),
            "longitude": round(float(payload["longitude"]), 6),
            "created_at": now,
            "updated_at": now,
        }
        return self._put_item("BusStops", self.config.DYNAMODB_STOPS_TABLE, "stop_id", item)

    def update_stop(self, stop_id: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        existing = self.get_stop(stop_id)
        if not existing:
            return None
        updated = {
            **existing,
            "stop_name": payload["stop_name"].strip(),
            "district": payload["district"].strip(),
            "state": (payload.get("state") or "Andhra Pradesh").strip(),
            "latitude": round(float(payload["latitude"]), 6),
            "longitude": round(float(payload["longitude"]), 6),
            "updated_at": _utc_now(),
        }
        return self._put_item("BusStops", self.config.DYNAMODB_STOPS_TABLE, "stop_id", updated)

    def delete_stop(self, stop_id: str) -> bool:
        return self._delete_item(
            "BusStops", self.config.DYNAMODB_STOPS_TABLE, "stop_id", stop_id
        )

    # ------------------------------------------------------------------
    # Bus Fares & Ticket Cost Calculation
    # ------------------------------------------------------------------

    def get_all_fares(self) -> List[Dict[str, Any]]:
        return self._list_collection(
            "BusFares",
            self.config.DYNAMODB_FARES_TABLE,
            "fare_id",
            default_items=SAMPLE_FARES,
        )

    def get_fare(self, fare_id: str) -> Optional[Dict[str, Any]]:
        return self._get_item(
            "BusFares", self.config.DYNAMODB_FARES_TABLE, "fare_id", fare_id
        )

    def create_fare(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        fare_id = (payload.get("fare_id") or "").strip().upper()
        if not fare_id:
            fare_id = f"FAR-{uuid.uuid4().hex[:6].upper()}"
        bt = self.get_bus_type_by_name(payload["bus_type"])
        base_fare = float(payload.get("base_fare", bt.get("base_fare", 10.0) if bt else 10.0))
        distance_km = round(float(payload["distance_km"]), 2)
        price_per_km = round(float(payload["price_per_km"]), 2)
        minimum_fare = round(float(payload.get("minimum_fare", base_fare)), 2)
        total_cost = compute_fare_total(base_fare, distance_km, price_per_km, minimum_fare)
        now = _utc_now()
        item = {
            "fare_id": fare_id,
            "bus_type": payload["bus_type"].strip(),
            "starting_stop": payload["starting_stop"].strip(),
            "destination_stop": payload["destination_stop"].strip(),
            "distance_km": distance_km,
            "price_per_km": price_per_km,
            "base_fare": round(base_fare, 2),
            "minimum_fare": minimum_fare,
            "total_cost": total_cost,
            "created_at": now,
            "updated_at": now,
        }
        return self._put_item("BusFares", self.config.DYNAMODB_FARES_TABLE, "fare_id", item)

    def update_fare(self, fare_id: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        existing = self.get_fare(fare_id)
        if not existing:
            return None
        bt = self.get_bus_type_by_name(payload["bus_type"])
        base_fare = float(
            payload.get("base_fare", bt.get("base_fare", existing.get("base_fare", 10.0)) if bt else 10.0)
        )
        distance_km = round(float(payload["distance_km"]), 2)
        price_per_km = round(float(payload["price_per_km"]), 2)
        minimum_fare = round(
            float(payload.get("minimum_fare", existing.get("minimum_fare", base_fare))), 2
        )
        total_cost = compute_fare_total(base_fare, distance_km, price_per_km, minimum_fare)
        updated = {
            **existing,
            "bus_type": payload["bus_type"].strip(),
            "starting_stop": payload["starting_stop"].strip(),
            "destination_stop": payload["destination_stop"].strip(),
            "distance_km": distance_km,
            "price_per_km": price_per_km,
            "base_fare": round(base_fare, 2),
            "minimum_fare": minimum_fare,
            "total_cost": total_cost,
            "updated_at": _utc_now(),
        }
        return self._put_item("BusFares", self.config.DYNAMODB_FARES_TABLE, "fare_id", updated)

    def delete_fare(self, fare_id: str) -> bool:
        return self._delete_item(
            "BusFares", self.config.DYNAMODB_FARES_TABLE, "fare_id", fare_id
        )

    def calculate_ticket_fare(
        self,
        bus_type_name: str,
        starting_stop: str,
        destination_stop: str,
        distance_km: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Calculate ticket cost using configured fare rules or stop coordinates."""
        bt_clean = bus_type_name.strip()
        start_clean = starting_stop.strip()
        dest_clean = destination_stop.strip()

        # 1. Check explicit configured fare rules (either direction)
        for fare in self.get_all_fares():
            if fare.get("bus_type", "").strip().lower() != bt_clean.lower():
                continue
            s1 = fare.get("starting_stop", "").strip().lower()
            s2 = fare.get("destination_stop", "").strip().lower()
            if {s1, s2} == {start_clean.lower(), dest_clean.lower()}:
                return {
                    **fare,
                    "starting_stop": start_clean,
                    "destination_stop": dest_clean,
                    "calculation_source": "configured_rule",
                    "formula": (
                        f"max(Min INR {fare.get('minimum_fare', 0):.2f}, "
                        f"Base INR {fare.get('base_fare', 0):.2f} + "
                        f"{fare['distance_km']} km x INR {fare['price_per_km']:.2f}/km)"
                    ),
                }

        # 2. Fall back to BusType rate + stop distance calculation
        bt = self.get_bus_type_by_name(bt_clean) or {
            "type_name": bt_clean or "Express",
            "base_fare": 15.0,
            "price_per_km": 1.50,
            "minimum_fare": 25.0,
        }
        base_fare = float(bt.get("base_fare", 15.0))
        price_per_km = float(bt.get("price_per_km", 1.50))
        minimum_fare = float(bt.get("minimum_fare", base_fare))

        computed_dist = distance_km
        if computed_dist is None:
            stop_a = self.get_stop_by_name(start_clean)
            stop_b = self.get_stop_by_name(dest_clean)
            if stop_a and stop_b:
                straight = haversine_km(
                    float(stop_a["latitude"]),
                    float(stop_a["longitude"]),
                    float(stop_b["latitude"]),
                    float(stop_b["longitude"]),
                )
                computed_dist = 0.0 if start_clean.lower() == dest_clean.lower() else max(5.0, round(straight * 1.18, 1))
            else:
                computed_dist = 10.0

        total_cost = compute_fare_total(base_fare, computed_dist, price_per_km, minimum_fare)
        return {
            "bus_type": bt.get("type_name", bt_clean),
            "starting_stop": start_clean,
            "destination_stop": dest_clean,
            "distance_km": round(float(computed_dist), 2),
            "base_fare": round(base_fare, 2),
            "price_per_km": round(price_per_km, 2),
            "minimum_fare": round(minimum_fare, 2),
            "total_cost": total_cost,
            "calculation_source": "distance_formula",
            "formula": (
                f"max(Min INR {minimum_fare:.2f}, "
                f"Base INR {base_fare:.2f} + "
                f"{round(float(computed_dist), 2)} km x INR {price_per_km:.2f}/km)"
            ),
        }

    # ------------------------------------------------------------------
    # Bus Routes
    # ------------------------------------------------------------------

    def _estimate_waypoints_distance(self, waypoints: List[Dict[str, Any]]) -> float:
        if len(waypoints) < 2:
            return 0.0
        total = 0.0
        for idx in range(len(waypoints) - 1):
            w1, w2 = waypoints[idx], waypoints[idx + 1]
            total += haversine_km(
                float(w1["lat"]), float(w1["lng"]), float(w2["lat"]), float(w2["lng"])
            )
        return round(total * 1.15, 1)

    def _build_waypoints_for_stops(self, stop_names: List[str]) -> List[Dict[str, Any]]:
        waypoints: List[Dict[str, Any]] = []
        for idx, name in enumerate(stop_names):
            stop = self.get_stop_by_name(name)
            if stop:
                waypoints.append(
                    {
                        "name": name,
                        "lat": float(stop["latitude"]),
                        "lng": float(stop["longitude"]),
                    }
                )
            else:
                # Fallback AP coordinate offset if admin typed a custom stop name
                waypoints.append(
                    {
                        "name": name,
                        "lat": round(14.4426 + idx * 0.08, 4),
                        "lng": round(79.9865 + idx * 0.05, 4),
                    }
                )
        return waypoints

    def get_all_routes(self) -> List[Dict[str, Any]]:
        return self._list_collection(
            "BusRoutes",
            self.config.DYNAMODB_ROUTES_TABLE,
            "route_id",
            default_items=SAMPLE_ROUTES,
        )

    def get_route(self, route_id: str) -> Optional[Dict[str, Any]]:
        return self._get_item(
            "BusRoutes", self.config.DYNAMODB_ROUTES_TABLE, "route_id", route_id
        )

    def create_route(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        route_id = (payload.get("route_id") or "").strip().upper()
        if not route_id:
            route_id = f"R-{uuid.uuid4().hex[:4].upper()}"
        stops = [s.strip() for s in payload.get("stops", []) if s.strip()]
        start_loc = payload["start_location"].strip()
        dest = payload["destination"].strip()
        if not stops or stops[0].lower() != start_loc.lower():
            stops = [start_loc] + [s for s in stops if s.lower() != start_loc.lower()]
        if stops[-1].lower() != dest.lower():
            stops = [s for s in stops if s.lower() != dest.lower()] + [dest]

        waypoints = self._build_waypoints_for_stops(stops)
        distance_km = payload.get("distance_km")
        if distance_km in (None, ""):
            distance_km = self._estimate_waypoints_distance(waypoints)
        else:
            distance_km = round(float(distance_km), 1)

        assigned_bus_id = (payload.get("assigned_bus_id") or "").strip()
        now = _utc_now()
        route = {
            "route_id": route_id,
            "route_name": payload["route_name"].strip(),
            "start_location": start_loc,
            "destination": dest,
            "stops": stops,
            "estimated_time": payload["estimated_time"].strip(),
            "frequency": (payload.get("frequency") or "Every 30 mins").strip(),
            "route_type": (payload.get("route_type") or "Express").strip(),
            "distance_km": distance_km,
            "assigned_bus_id": assigned_bus_id,
            "waypoints": waypoints,
            "created_at": now,
            "updated_at": now,
        }
        saved = self._put_item("BusRoutes", self.config.DYNAMODB_ROUTES_TABLE, "route_id", route)
        if assigned_bus_id:
            self._assign_bus_to_route_internal(assigned_bus_id, saved)
        return saved

    def update_route(self, route_id: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        existing = self.get_route(route_id)
        if not existing:
            return None
        stops = [s.strip() for s in payload.get("stops", []) if s.strip()]
        start_loc = payload["start_location"].strip()
        dest = payload["destination"].strip()
        if not stops or stops[0].lower() != start_loc.lower():
            stops = [start_loc] + [s for s in stops if s.lower() != start_loc.lower()]
        if stops[-1].lower() != dest.lower():
            stops = [s for s in stops if s.lower() != dest.lower()] + [dest]

        waypoints = self._build_waypoints_for_stops(stops)
        distance_km = payload.get("distance_km")
        if distance_km in (None, ""):
            distance_km = self._estimate_waypoints_distance(waypoints)
        else:
            distance_km = round(float(distance_km), 1)

        assigned_bus_id = (payload.get("assigned_bus_id") or "").strip()
        updated = {
            **existing,
            "route_name": payload["route_name"].strip(),
            "start_location": start_loc,
            "destination": dest,
            "stops": stops,
            "estimated_time": payload["estimated_time"].strip(),
            "frequency": (payload.get("frequency") or existing.get("frequency", "Every 30 mins")).strip(),
            "route_type": (payload.get("route_type") or existing.get("route_type", "Express")).strip(),
            "distance_km": distance_km,
            "assigned_bus_id": assigned_bus_id,
            "waypoints": waypoints,
            "updated_at": _utc_now(),
        }
        saved = self._put_item("BusRoutes", self.config.DYNAMODB_ROUTES_TABLE, "route_id", updated)
        if assigned_bus_id:
            self._assign_bus_to_route_internal(assigned_bus_id, saved)
        return saved

    def delete_route(self, route_id: str) -> bool:
        deleted = self._delete_item(
            "BusRoutes", self.config.DYNAMODB_ROUTES_TABLE, "route_id", route_id
        )
        if deleted:
            for bus in self.get_all_buses(advance_simulation=False):
                if bus.get("route_id") == route_id:
                    bus["route_id"] = ""
                    self._put_item(
                        "BusTracking", self.config.DYNAMODB_TRACKING_TABLE, "bus_id", bus
                    )
        return deleted

    def _assign_bus_to_route_internal(self, bus_id: str, route: Dict[str, Any]) -> None:
        bus = self.get_bus(bus_id)
        if not bus:
            return
        waypoints = route.get("waypoints") or []
        first_wp = waypoints[0] if waypoints else {}
        bus["route_id"] = route["route_id"]
        bus["starting_point"] = route.get("start_location", bus.get("starting_point", ""))
        bus["destination"] = route.get("destination", bus.get("destination", ""))
        if first_wp:
            bus["latitude"] = first_wp["lat"]
            bus["longitude"] = first_wp["lng"]
            bus["current_location"] = first_wp["name"]
            bus["waypoint_index"] = 0
        bus["updated_at"] = _utc_now()
        self._put_item("BusTracking", self.config.DYNAMODB_TRACKING_TABLE, "bus_id", bus)

    # ------------------------------------------------------------------
    # Buses & Simulated GPS Tracking
    # ------------------------------------------------------------------

    def get_all_buses(self, advance_simulation: bool = False) -> List[Dict[str, Any]]:
        """Fetch buses, optionally advancing simulated positions along route waypoints."""
        routes_map = {r["route_id"]: r for r in self.get_all_routes()}

        if not self.use_aws:
            with self._lock:
                db = self._read_demo_db()
                buses = db.get("BusTracking") or build_initial_buses()
                if advance_simulation:
                    buses = self._step_bus_positions(buses, routes_map)
                    db["BusTracking"] = buses
                    self._write_demo_db(db)
                return sorted(buses, key=lambda b: b.get("bus_id", ""))

        try:
            table = self._table(self.config.DYNAMODB_TRACKING_TABLE)
            resp = table.scan()
            buses = [_from_dynamodb(i) for i in resp.get("Items", [])]
            if not buses:
                buses = build_initial_buses()
            if advance_simulation:
                buses = self._step_bus_positions(buses, routes_map)
                for bus in buses:
                    table.put_item(Item=_to_dynamodb(bus))
            return sorted(buses, key=lambda b: b.get("bus_id", ""))
        except (ClientError, NoCredentialsError, BotoCoreError) as exc:
            logger.error("DynamoDB get_all_buses error: %s", exc)
            raise RuntimeError(f"DynamoDB error while loading buses: {exc}") from exc

    def get_bus(self, bus_id: str) -> Optional[Dict[str, Any]]:
        return self._get_item(
            "BusTracking", self.config.DYNAMODB_TRACKING_TABLE, "bus_id", bus_id
        )

    def create_bus(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        bus_id = (payload.get("bus_id") or "").strip().upper()
        if not bus_id:
            bus_id = f"BUS-{uuid.uuid4().hex[:6].upper()}"

        reg_num = (payload.get("registration_number") or payload.get("bus_number") or "").strip().upper()
        bus_type_name = (payload.get("bus_type") or "Express").strip()
        bt = self.get_bus_type_by_name(bus_type_name)
        raw_cap = payload.get("seating_capacity")
        seating_capacity = int(
            raw_cap if raw_cap not in (None, "") else (bt.get("seating_capacity", 48) if bt else 48)
        )
        route_id = (payload.get("route_id") or "").strip()
        route = self.get_route(route_id) if route_id else None

        start_point = (payload.get("starting_point") or "").strip() or (
            route.get("start_location", "") if route else "Nellore RTC Bus Stand"
        )
        destination = (payload.get("destination") or "").strip() or (
            route.get("destination", "") if route else "Gudur RTC Bus Stand"
        )

        # Resolve initial GPS coordinate from route waypoint or start stop
        lat, lng = 14.4426, 79.9865
        current_loc = start_point
        if route and route.get("waypoints"):
            wp0 = route["waypoints"][0]
            lat, lng = float(wp0["lat"]), float(wp0["lng"])
            current_loc = wp0.get("name", start_point)
        else:
            stop = self.get_stop_by_name(start_point)
            if stop:
                lat, lng = float(stop["latitude"]), float(stop["longitude"])

        op_status = (payload.get("operational_status") or "Active").strip()
        if op_status not in VALID_BUS_STATUSES:
            op_status = "Active"
        gps_active = bool(payload.get("gps_active", op_status == "Active"))
        tracking_status = "On Time" if op_status == "Active" else op_status

        now = _utc_now()
        bus = {
            "bus_id": bus_id,
            "bus_number": reg_num,
            "registration_number": reg_num,
            "bus_name": payload["bus_name"].strip(),
            "bus_type": bus_type_name,
            "seating_capacity": seating_capacity,
            "starting_point": start_point,
            "destination": destination,
            "route_id": route_id,
            "operational_status": op_status,
            "gps_active": gps_active,
            "status": tracking_status,
            "current_location": current_loc,
            "latitude": lat,
            "longitude": lng,
            "eta": "20 mins" if op_status == "Active" else "N/A",
            "waypoint_index": 0,
            "created_at": now,
            "updated_at": now,
        }
        saved = self._put_item("BusTracking", self.config.DYNAMODB_TRACKING_TABLE, "bus_id", bus)
        if route:
            route["assigned_bus_id"] = bus_id
            route["updated_at"] = now
            self._put_item("BusRoutes", self.config.DYNAMODB_ROUTES_TABLE, "route_id", route)
        return saved

    def update_bus(self, bus_id: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        existing = self.get_bus(bus_id)
        if not existing:
            return None

        reg_num = (
            payload.get("registration_number")
            or payload.get("bus_number")
            or existing.get("bus_number", "")
        ).strip().upper()
        bus_type_name = (payload.get("bus_type") or existing.get("bus_type", "Express")).strip()
        raw_cap = payload.get("seating_capacity")
        if raw_cap not in (None, ""):
            seating_capacity = int(raw_cap)
        else:
            bt = self.get_bus_type_by_name(bus_type_name)
            seating_capacity = int(
                existing.get("seating_capacity") or (bt.get("seating_capacity", 48) if bt else 48)
            )
        old_route_id = existing.get("route_id", "")
        route_id = (payload.get("route_id") if "route_id" in payload else old_route_id).strip()
        route = self.get_route(route_id) if route_id else None

        start_point = (payload.get("starting_point") or existing.get("starting_point", "")).strip()
        destination = (payload.get("destination") or existing.get("destination", "")).strip()
        if route and not payload.get("starting_point"):
            start_point = route.get("start_location", start_point)
        if route and not payload.get("destination"):
            destination = route.get("destination", destination)

        op_status = (payload.get("operational_status") or existing.get("operational_status", "Active")).strip()
        if op_status not in VALID_BUS_STATUSES:
            op_status = "Active"

        gps_active = (
            bool(payload["gps_active"])
            if "gps_active" in payload
            else (op_status == "Active" and existing.get("gps_active", True))
        )
        if op_status != "Active":
            gps_active = False
            tracking_status = op_status
        else:
            tracking_status = (
                "On Time"
                if existing.get("status") in ("Inactive", "Under Maintenance", "Out of Service")
                else existing.get("status", "On Time")
            )

        lat = existing.get("latitude", 14.4426)
        lng = existing.get("longitude", 79.9865)
        cur_loc = existing.get("current_location", start_point)
        wp_idx = existing.get("waypoint_index", 0)
        if route and route_id != existing.get("route_id") and route.get("waypoints"):
            wp0 = route["waypoints"][0]
            lat, lng = float(wp0["lat"]), float(wp0["lng"])
            cur_loc = wp0.get("name", start_point)
            wp_idx = 0

        now = _utc_now()
        updated = {
            **existing,
            "bus_number": reg_num,
            "registration_number": reg_num,
            "bus_name": (payload.get("bus_name") or existing.get("bus_name", "")).strip(),
            "bus_type": bus_type_name,
            "seating_capacity": seating_capacity,
            "starting_point": start_point,
            "destination": destination,
            "route_id": route_id,
            "operational_status": op_status,
            "gps_active": gps_active,
            "status": tracking_status,
            "current_location": cur_loc,
            "latitude": lat,
            "longitude": lng,
            "waypoint_index": wp_idx,
            "updated_at": now,
        }
        saved = self._put_item("BusTracking", self.config.DYNAMODB_TRACKING_TABLE, "bus_id", updated)
        if old_route_id and old_route_id != route_id:
            old_route = self.get_route(old_route_id)
            if old_route and old_route.get("assigned_bus_id") == bus_id:
                old_route["assigned_bus_id"] = ""
                old_route["updated_at"] = now
                self._put_item("BusRoutes", self.config.DYNAMODB_ROUTES_TABLE, "route_id", old_route)
        if route:
            route["assigned_bus_id"] = bus_id
            route["updated_at"] = now
            self._put_item("BusRoutes", self.config.DYNAMODB_ROUTES_TABLE, "route_id", route)
        return saved

    def update_bus_status(self, bus_id: str, operational_status: str) -> Optional[Dict[str, Any]]:
        if operational_status not in VALID_BUS_STATUSES:
            raise ValueError(f"Invalid bus status: {operational_status}")
        return self.update_bus(
            bus_id,
            {
                "operational_status": operational_status,
                "gps_active": operational_status == "Active",
            },
        )

    def toggle_bus_gps(self, bus_id: str, gps_active: bool) -> Optional[Dict[str, Any]]:
        bus = self.get_bus(bus_id)
        if not bus:
            return None
        bus["gps_active"] = bool(gps_active)
        bus["updated_at"] = _utc_now()
        return self._put_item("BusTracking", self.config.DYNAMODB_TRACKING_TABLE, "bus_id", bus)

    def set_all_gps_active(self, gps_active: bool) -> List[Dict[str, Any]]:
        buses = self.get_all_buses(advance_simulation=False)
        updated = []
        for bus in buses:
            if bus.get("operational_status", "Active") == "Active" or not gps_active:
                bus["gps_active"] = bool(gps_active)
                bus["updated_at"] = _utc_now()
                updated.append(
                    self._put_item("BusTracking", self.config.DYNAMODB_TRACKING_TABLE, "bus_id", bus)
                )
        return updated

    def delete_bus(self, bus_id: str) -> bool:
        deleted = self._delete_item(
            "BusTracking", self.config.DYNAMODB_TRACKING_TABLE, "bus_id", bus_id
        )
        if deleted:
            for route in self.get_all_routes():
                if route.get("assigned_bus_id") == bus_id:
                    route["assigned_bus_id"] = ""
                    self._put_item("BusRoutes", self.config.DYNAMODB_ROUTES_TABLE, "route_id", route)
        return deleted

    def _step_bus_positions(
        self, buses: List[Dict[str, Any]], routes_map: Dict[str, Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Move each active GPS-enabled bus one waypoint forward along its route."""
        now = _utc_now()
        statuses = ["On Time", "In Transit", "Approaching Stop", "On Time", "Delayed"]
        updated = []
        for idx, bus in enumerate(buses):
            op_status = bus.get("operational_status", "Active")
            gps_active = bus.get("gps_active", op_status == "Active")
            route = routes_map.get(bus.get("route_id"))
            if op_status == "Active" and gps_active and route and route.get("waypoints"):
                waypoints = route["waypoints"]
                cur_idx = int(bus.get("waypoint_index", 0))
                next_idx = (cur_idx + 1) % len(waypoints)
                wp = waypoints[next_idx]
                remaining_stops = max(1, len(waypoints) - 1 - next_idx)
                eta_mins = remaining_stops * 8 if next_idx < len(waypoints) - 1 else 2

                bus = dict(bus)
                bus["waypoint_index"] = next_idx
                bus["latitude"] = wp["lat"]
                bus["longitude"] = wp["lng"]
                bus["current_location"] = wp["name"]
                bus["destination"] = route.get("destination", bus.get("destination", ""))
                bus["eta"] = f"{eta_mins} mins"
                bus["status"] = (
                    "Arrived at Terminal"
                    if next_idx == len(waypoints) - 1
                    else statuses[(next_idx + idx) % len(statuses)]
                )
                bus["updated_at"] = now
            updated.append(bus)
        return updated

    # ------------------------------------------------------------------
    # Travel History
    # ------------------------------------------------------------------

    def get_user_history(self, user_id: str) -> List[Dict[str, Any]]:
        if not self.use_aws:
            with self._lock:
                db = self._read_demo_db()
                items = [
                    dict(item)
                    for item in db["TravelHistory"]
                    if item.get("user_id") == user_id
                ]
                return sorted(items, key=lambda x: x.get("journey_date", ""), reverse=True)

        try:
            table = self._table(self.config.DYNAMODB_HISTORY_TABLE)
            resp = table.query(
                IndexName="user_id-index",
                KeyConditionExpression=Key("user_id").eq(user_id),
            )
            items = [_from_dynamodb(i) for i in resp.get("Items", [])]
            return sorted(items, key=lambda x: x.get("journey_date", ""), reverse=True)
        except (ClientError, NoCredentialsError, BotoCoreError) as exc:
            logger.error("DynamoDB get_user_history error: %s", exc)
            raise RuntimeError(
                f"DynamoDB error while loading travel history: {exc}"
            ) from exc

    def add_travel_history(
        self,
        user_id: str,
        bus_number: str,
        route: str,
        starting_point: str,
        destination: str,
        status: str = "Completed",
        journey_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        entry = {
            "journey_id": f"JRN-{uuid.uuid4().hex[:8].upper()}",
            "user_id": user_id,
            "bus_number": bus_number.strip(),
            "route": route.strip(),
            "starting_point": starting_point.strip(),
            "destination": destination.strip(),
            "journey_date": journey_date
            or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
            "status": status.strip(),
        }

        if not self.use_aws:
            with self._lock:
                db = self._read_demo_db()
                db["TravelHistory"].append(entry)
                self._write_demo_db(db)
            return dict(entry)

        try:
            table = self._table(self.config.DYNAMODB_HISTORY_TABLE)
            table.put_item(Item=_to_dynamodb(entry))
            return entry
        except (ClientError, NoCredentialsError, BotoCoreError) as exc:
            logger.error("DynamoDB add_travel_history error: %s", exc)
            raise RuntimeError(
                f"DynamoDB error while saving travel history: {exc}"
            ) from exc
