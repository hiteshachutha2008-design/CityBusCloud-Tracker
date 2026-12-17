"""Create the four Amazon DynamoDB tables and seed sample routes/buses.

Usage:
    python scripts/setup_dynamodb.py

Prerequisites:
    - AWS credentials configured (via EC2 IAM Role, `aws configure`, or env vars)
    - AWS_REGION set in .env or environment (default: ap-south-1)
"""

import sys
from pathlib import Path

# Allow importing project modules when run directly
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import boto3
from botocore.exceptions import ClientError

from config import Config
from services.seed_data import (
    SAMPLE_BUS_TYPES,
    SAMPLE_FARES,
    SAMPLE_ROUTES,
    SAMPLE_STOPS,
    build_initial_buses,
)
from services.storage import _to_dynamodb


def create_table_if_missing(client, table_params: dict) -> None:
    """Create a DynamoDB table and wait until it becomes ACTIVE."""
    table_name = table_params["TableName"]
    try:
        client.describe_table(TableName=table_name)
        print(f"[OK] Table '{table_name}' already exists.")
        return
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceNotFoundException":
            raise

    print(f"[CREATE] Creating DynamoDB table '{table_name}'...")
    client.create_table(**table_params)
    waiter = client.get_waiter("table_exists")
    waiter.wait(TableName=table_name)
    print(f"[ACTIVE] Table '{table_name}' is ready.")


def main() -> None:
    region = Config.AWS_REGION
    print(f"Connecting to Amazon DynamoDB in region '{region}'...")
    client = boto3.client("dynamodb", region_name=region)
    dynamodb = boto3.resource("dynamodb", region_name=region)

    tables = [
        {
            "TableName": Config.DYNAMODB_USERS_TABLE,
            "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [
                {"AttributeName": "user_id", "AttributeType": "S"},
                {"AttributeName": "email", "AttributeType": "S"},
            ],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "email-index",
                    "KeySchema": [{"AttributeName": "email", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": Config.DYNAMODB_ROUTES_TABLE,
            "KeySchema": [{"AttributeName": "route_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [
                {"AttributeName": "route_id", "AttributeType": "S"}
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": Config.DYNAMODB_TRACKING_TABLE,
            "KeySchema": [{"AttributeName": "bus_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [
                {"AttributeName": "bus_id", "AttributeType": "S"},
                {"AttributeName": "route_id", "AttributeType": "S"},
            ],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "route_id-index",
                    "KeySchema": [{"AttributeName": "route_id", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": Config.DYNAMODB_HISTORY_TABLE,
            "KeySchema": [{"AttributeName": "journey_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [
                {"AttributeName": "journey_id", "AttributeType": "S"},
                {"AttributeName": "user_id", "AttributeType": "S"},
            ],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "user_id-index",
                    "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": Config.DYNAMODB_BUS_TYPES_TABLE,
            "KeySchema": [{"AttributeName": "type_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [
                {"AttributeName": "type_id", "AttributeType": "S"}
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": Config.DYNAMODB_STOPS_TABLE,
            "KeySchema": [{"AttributeName": "stop_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [
                {"AttributeName": "stop_id", "AttributeType": "S"}
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": Config.DYNAMODB_FARES_TABLE,
            "KeySchema": [{"AttributeName": "fare_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [
                {"AttributeName": "fare_id", "AttributeType": "S"}
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
    ]

    for spec in tables:
        create_table_if_missing(client, spec)

    print("Seeding sample BusRoutes...")
    routes_table = dynamodb.Table(Config.DYNAMODB_ROUTES_TABLE)
    with routes_table.batch_writer() as batch:
        for route in SAMPLE_ROUTES:
            batch.put_item(Item=_to_dynamodb(route))
    print(f"[SEEDED] {len(SAMPLE_ROUTES)} routes written to '{Config.DYNAMODB_ROUTES_TABLE}'.")

    print("Seeding sample BusTracking records...")
    tracking_table = dynamodb.Table(Config.DYNAMODB_TRACKING_TABLE)
    buses = build_initial_buses()
    with tracking_table.batch_writer() as batch:
        for bus in buses:
            batch.put_item(Item=_to_dynamodb(bus))
    print(f"[SEEDED] {len(buses)} buses written to '{Config.DYNAMODB_TRACKING_TABLE}'.")

    print("Seeding sample BusTypes...")
    types_table = dynamodb.Table(Config.DYNAMODB_BUS_TYPES_TABLE)
    with types_table.batch_writer() as batch:
        for item in SAMPLE_BUS_TYPES:
            batch.put_item(Item=_to_dynamodb(item))
    print(f"[SEEDED] {len(SAMPLE_BUS_TYPES)} bus types written to '{Config.DYNAMODB_BUS_TYPES_TABLE}'.")

    print("Seeding sample BusStops...")
    stops_table = dynamodb.Table(Config.DYNAMODB_STOPS_TABLE)
    with stops_table.batch_writer() as batch:
        for item in SAMPLE_STOPS:
            batch.put_item(Item=_to_dynamodb(item))
    print(f"[SEEDED] {len(SAMPLE_STOPS)} stops written to '{Config.DYNAMODB_STOPS_TABLE}'.")

    print("Seeding sample BusFares...")
    fares_table = dynamodb.Table(Config.DYNAMODB_FARES_TABLE)
    with fares_table.batch_writer() as batch:
        for item in SAMPLE_FARES:
            batch.put_item(Item=_to_dynamodb(item))
    print(f"[SEEDED] {len(SAMPLE_FARES)} fares written to '{Config.DYNAMODB_FARES_TABLE}'.")

    print("\nDynamoDB setup complete! Remember to set USE_AWS=true in your .env file.")


if __name__ == "__main__":
    main()
