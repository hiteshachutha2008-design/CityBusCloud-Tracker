"""Create Amazon SNS topics for user alerts and bus tracking updates.

Usage:
    python scripts/setup_sns.py
    python scripts/setup_sns.py --email student@example.com
"""

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from config import Config


def main() -> None:
    parser = argparse.ArgumentParser(description="Create SNS topics for City Bus Tracker.")
    parser.add_argument(
        "--email",
        help="Optional email address to subscribe to both SNS topics.",
        default="",
    )
    args = parser.parse_args()

    region = Config.AWS_REGION
    sns = boto3.client("sns", region_name=region)

    try:
        user_topic = sns.create_topic(Name="CityBusTracker-UserAlerts")
        bus_topic = sns.create_topic(Name="CityBusTracker-BusUpdates")

        user_arn = user_topic["TopicArn"]
        bus_arn = bus_topic["TopicArn"]

        print("\n[SUCCESS] SNS Topics ready:")
        print(f"SNS_USER_ALERTS_TOPIC_ARN={user_arn}")
        print(f"SNS_BUS_ALERTS_TOPIC_ARN={bus_arn}")
        print("\nAdd the two lines above to your .env file.")

        if args.email:
            for label, arn in [("User Alerts", user_arn), ("Bus Updates", bus_arn)]:
                resp = sns.subscribe(
                    TopicArn=arn, Protocol="email", Endpoint=args.email
                )
                print(
                    f"[SUBSCRIBED] {label} -> {args.email} "
                    f"(Status: {resp.get('SubscriptionArn')})"
                )
            print(
                "\nIMPORTANT: Check your email inbox and click 'Confirm subscription' "
                "in both AWS Notification emails before testing alerts."
            )
    except (ClientError, BotoCoreError) as exc:
        print(f"[ERROR] Failed to configure Amazon SNS: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
