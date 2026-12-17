"""Amazon SNS email notification service with Local Demo Mode logging."""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import boto3
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from config import Config

logger = logging.getLogger(__name__)


class NotificationService:
    """Dispatches email notifications via Amazon SNS or logs them in Demo Mode."""

    def __init__(self, config=Config):
        self.config = config
        self.use_aws = config.USE_AWS
        self.log_path: Path = config.NOTIFICATIONS_LOG_PATH
        self._sns_client = None

    @property
    def sns_client(self):
        if self._sns_client is None and self.use_aws:
            self._sns_client = boto3.client("sns", region_name=self.config.AWS_REGION)
        return self._sns_client

    def _record_log(self, entry: Dict[str, Any]) -> None:
        """Persist recent notification events for demo inspection and auditing."""
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        existing: List[Dict[str, Any]] = []
        if self.log_path.exists():
            try:
                existing = json.loads(self.log_path.read_text(encoding="utf-8"))
                if not isinstance(existing, list):
                    existing = []
            except (json.JSONDecodeError, OSError):
                existing = []

        existing.insert(0, entry)
        existing = existing[:50]
        try:
            self.log_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")
        except OSError as exc:
            logger.warning("Unable to write notification log: %s", exc)

    def get_recent_notifications(self, limit: int = 8) -> List[Dict[str, Any]]:
        """Return recent logged notifications."""
        if not self.log_path.exists():
            return []
        try:
            data = json.loads(self.log_path.read_text(encoding="utf-8"))
            return data[:limit] if isinstance(data, list) else []
        except (json.JSONDecodeError, OSError):
            return []

    def subscribe_email(self, email: str, topic_arn: str) -> Dict[str, Any]:
        """Subscribe an email address to an SNS topic if AWS is enabled."""
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        if not self.use_aws or not topic_arn:
            result = {
                "status": "demo_simulated",
                "message": (
                    f"Demo Mode: Email subscription simulated for {email}. "
                    "Enable USE_AWS=true with SNS Topic ARNs for real email confirmation."
                ),
                "timestamp": timestamp,
            }
            self._record_log(
                {
                    "event": "SNS_SUBSCRIBE_SIMULATED",
                    "recipient": email,
                    "subject": "Email Subscription Simulated",
                    "status": "demo_simulated",
                    "timestamp": timestamp,
                }
            )
            return result

        try:
            # Check if already subscribed/pending to avoid duplicate requests
            existing = self.get_email_subscription_status(email, topic_arn)
            if existing in ("Confirmed", "PendingConfirmation"):
                return {
                    "status": existing.lower(),
                    "message": (
                        "Email subscription is active."
                        if existing == "Confirmed"
                        else "Subscription pending: please click the confirmation link sent by AWS SNS in your inbox."
                    ),
                    "timestamp": timestamp,
                }

            response = self.sns_client.subscribe(
                TopicArn=topic_arn,
                Protocol="email",
                Endpoint=email,
                ReturnSubscriptionArn=True,
            )
            sub_arn = response.get("SubscriptionArn", "pending confirmation")
            result = {
                "status": "pending_confirmation",
                "subscription_arn": sub_arn,
                "message": (
                    f"AWS SNS confirmation email sent to {email}. "
                    "Please confirm the subscription in your inbox to receive alerts."
                ),
                "timestamp": timestamp,
            }
            self._record_log(
                {
                    "event": "SNS_SUBSCRIBE",
                    "recipient": email,
                    "subject": "AWS SNS Email Subscription Requested",
                    "status": "pending_confirmation",
                    "timestamp": timestamp,
                }
            )
            return result
        except (ClientError, NoCredentialsError, BotoCoreError) as exc:
            logger.error("SNS subscribe error for %s: %s", email, exc)
            return {
                "status": "aws_error",
                "message": f"Could not subscribe {email} to AWS SNS: {exc}",
                "timestamp": timestamp,
            }

    def get_email_subscription_status(self, email: str, topic_arn: str) -> str:
        """Return Confirmed, PendingConfirmation, NotSubscribed, or DemoMode."""
        if not self.use_aws or not topic_arn:
            return "DemoMode"
        try:
            paginator = self.sns_client.get_paginator("list_subscriptions_by_topic")
            for page in paginator.paginate(TopicArn=topic_arn):
                for sub in page.get("Subscriptions", []):
                    if sub.get("Endpoint", "").lower() == email.lower():
                        arn = sub.get("SubscriptionArn", "")
                        if arn == "PendingConfirmation":
                            return "PendingConfirmation"
                        if arn.startswith("arn:aws:sns:"):
                            return "Confirmed"
            return "NotSubscribed"
        except (ClientError, NoCredentialsError, BotoCoreError) as exc:
            logger.warning("Failed to inspect SNS subscriptions: %s", exc)
            return "Unavailable"

    def _publish(
        self, event_type: str, topic_arn: str, subject: str, message: str, recipient: str
    ) -> Dict[str, Any]:
        """Publish message to Amazon SNS or record in demo log."""
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        if not self.use_aws or not topic_arn:
            entry = {
                "event": event_type,
                "recipient": recipient,
                "subject": subject,
                "message": message,
                "status": "demo_simulated",
                "timestamp": timestamp,
            }
            self._record_log(entry)
            logger.info("[Demo SNS] %s -> %s: %s", event_type, recipient, subject)
            return {
                "sent": True,
                "mode": "demo",
                "status": "demo_simulated",
                "message": "Simulated SNS email alert recorded in local log.",
            }

        try:
            sub_status = self.get_email_subscription_status(recipient, topic_arn)
            response = self.sns_client.publish(
                TopicArn=topic_arn,
                Subject=subject[:100],
                Message=message,
            )
            msg_id = response.get("MessageId", "")
            status_note = (
                "Published to SNS (note: recipient must confirm subscription email to receive delivery)."
                if sub_status == "PendingConfirmation"
                else "Published to Amazon SNS successfully."
            )
            entry = {
                "event": event_type,
                "recipient": recipient,
                "subject": subject,
                "message_id": msg_id,
                "subscription_status": sub_status,
                "status": "aws_published",
                "timestamp": timestamp,
            }
            self._record_log(entry)
            return {
                "sent": True,
                "mode": "aws",
                "status": "aws_published",
                "subscription_status": sub_status,
                "message_id": msg_id,
                "message": status_note,
            }
        except (ClientError, NoCredentialsError, BotoCoreError) as exc:
            logger.error("Amazon SNS publish error (%s): %s", event_type, exc)
            entry = {
                "event": event_type,
                "recipient": recipient,
                "subject": subject,
                "error": str(exc),
                "status": "aws_error",
                "timestamp": timestamp,
            }
            self._record_log(entry)
            return {
                "sent": False,
                "mode": "aws",
                "status": "aws_error",
                "message": f"AWS SNS error: {exc}",
            }

    def send_registration_alert(self, name: str, email: str) -> Dict[str, Any]:
        """Notify new user on registration and attempt email subscription."""
        topic_arn = self.config.SNS_USER_ALERTS_TOPIC_ARN
        sub_result = self.subscribe_email(email, topic_arn)

        subject = "Welcome to City Bus Route Tracking & Alert System"
        body = (
            f"Hello {name},\n\n"
            "Welcome to the City Bus Route Tracking & Alert System!\n"
            "Your account has been created successfully.\n\n"
            "You can now log in to track city buses, view bus routes, manage your travel history, "
            "and receive transit notifications.\n\n"
            "- City Bus Cloud Tracker Team"
        )
        pub_result = self._publish(
            event_type="USER_REGISTRATION",
            topic_arn=topic_arn,
            subject=subject,
            message=body,
            recipient=email,
        )
        return {"subscription": sub_result, "publish": pub_result}

    def send_login_alert(self, name: str, email: str) -> Dict[str, Any]:
        """Send login security notification."""
        topic_arn = self.config.SNS_USER_ALERTS_TOPIC_ARN
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        subject = "City Bus Tracker - Login Alert"
        body = (
            f"Hello {name},\n\n"
            f"A new login to your City Bus Tracker account ({email}) occurred at {now}.\n"
            "If this was you, no action is needed.\n\n"
            "- City Bus Cloud Tracker Security"
        )
        return self._publish(
            event_type="USER_LOGIN",
            topic_arn=topic_arn,
            subject=subject,
            message=body,
            recipient=email,
        )

    def send_bus_update_alert(
        self, recipient_email: str, bus: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Send bus location / ETA update notification."""
        topic_arn = self.config.SNS_BUS_ALERTS_TOPIC_ARN or self.config.SNS_USER_ALERTS_TOPIC_ARN
        subject = f"Bus Update: {bus.get('bus_number')} ({bus.get('route_id')})"
        body = (
            "City Bus Route Tracking & Alert System - Bus Status Notification\n\n"
            f"Bus Number: {bus.get('bus_number')}\n"
            f"Route ID: {bus.get('route_id')}\n"
            f"Current Location (Demo GPS): {bus.get('current_location')}\n"
            f"Destination: {bus.get('destination')}\n"
            f"Status: {bus.get('status')}\n"
            f"Estimated Arrival: {bus.get('eta', 'N/A')}\n"
            f"Updated At: {bus.get('updated_at')}\n\n"
            "Note: Coordinates shown in demo mode are simulated sample positions."
        )
        return self._publish(
            event_type="BUS_LOCATION_UPDATE",
            topic_arn=topic_arn,
            subject=subject,
            message=body,
            recipient=recipient_email,
        )
