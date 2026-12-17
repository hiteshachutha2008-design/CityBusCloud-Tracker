"""Application configuration for City Bus Route Tracking & Alert System."""

import os
from datetime import timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_env_file(env_path: Path) -> None:
    """Load key=value pairs from .env without requiring python-dotenv."""
    try:
        from dotenv import load_dotenv

        load_dotenv(env_path)
        return
    except ImportError:
        pass

    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_env_file(BASE_DIR / ".env")


def _as_bool(value: str, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class Config:
    """Central Flask & AWS configuration."""

    APP_NAME = "City Bus Route Tracking & Alert System"
    SECRET_KEY = os.environ.get(
        "FLASK_SECRET_KEY", "dev-citybus-cloud-tracker-secret-key-change-in-prod"
    )
    DEBUG = _as_bool(os.environ.get("FLASK_DEBUG", "false"), default=False)
    PORT = int(os.environ.get("PORT", "5000"))

    # Secure session cookie defaults
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=6)
    CSRF_ENABLED = _as_bool(os.environ.get("CSRF_ENABLED", "true"), default=True)

    # Admin Authentication (Production must supply ADMIN_PASSWORD_HASH or DB admin)
    ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin@citybus.local").strip().lower()
    ADMIN_NAME = os.environ.get("ADMIN_NAME", "System Administrator").strip()
    ADMIN_PASSWORD_HASH = os.environ.get("ADMIN_PASSWORD_HASH", "").strip()

    # Cloud vs Local Demo Mode
    USE_AWS = _as_bool(os.environ.get("USE_AWS", "false"), default=False)
    AWS_REGION = os.environ.get("AWS_REGION", "ap-south-1")

    # DynamoDB Table Names (matching B.Tech project specification + Admin entities)
    DYNAMODB_USERS_TABLE = os.environ.get("DYNAMODB_USERS_TABLE", "Users")
    DYNAMODB_ROUTES_TABLE = os.environ.get("DYNAMODB_ROUTES_TABLE", "BusRoutes")
    DYNAMODB_TRACKING_TABLE = os.environ.get("DYNAMODB_TRACKING_TABLE", "BusTracking")
    DYNAMODB_HISTORY_TABLE = os.environ.get("DYNAMODB_HISTORY_TABLE", "TravelHistory")
    DYNAMODB_BUS_TYPES_TABLE = os.environ.get("DYNAMODB_BUS_TYPES_TABLE", "BusTypes")
    DYNAMODB_STOPS_TABLE = os.environ.get("DYNAMODB_STOPS_TABLE", "BusStops")
    DYNAMODB_FARES_TABLE = os.environ.get("DYNAMODB_FARES_TABLE", "BusFares")

    # Amazon SNS Topic ARNs
    SNS_USER_ALERTS_TOPIC_ARN = os.environ.get("SNS_USER_ALERTS_TOPIC_ARN", "").strip()
    SNS_BUS_ALERTS_TOPIC_ARN = os.environ.get("SNS_BUS_ALERTS_TOPIC_ARN", "").strip()

    # Local Demo Storage Paths
    DATA_DIR = Path(os.environ.get("DATA_DIR", str(BASE_DIR / "data")))
    DEMO_DB_PATH = DATA_DIR / "demo_db.json"
    NOTIFICATIONS_LOG_PATH = DATA_DIR / "notifications_log.json"
