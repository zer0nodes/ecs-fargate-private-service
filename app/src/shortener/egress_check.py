import json
import os
import socket
import sys

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

INTERNET_HOST = "example.com"
HTTPS_PORT = 443
TIMEOUT_SECONDS = 5
PROBE_CODE = "egress-check"
EXPECTED = {"internet": "unreachable", "dynamodb": "ok"}


def check_internet(host: str = INTERNET_HOST, timeout: float = TIMEOUT_SECONDS) -> str:
    try:
        address = socket.getaddrinfo(host, HTTPS_PORT, socket.AF_INET, socket.SOCK_STREAM)[0][4]
        with socket.create_connection(address, timeout=timeout):
            return "reachable"
    except OSError:
        return "unreachable"


def check_dynamodb(table_name: str | None, client=None) -> str:
    if not table_name:
        return "error: TABLE_NAME not set"
    try:
        if client is None:
            client = boto3.client(
                "dynamodb",
                config=Config(
                    connect_timeout=TIMEOUT_SECONDS,
                    read_timeout=TIMEOUT_SECONDS,
                    retries={"total_max_attempts": 1},
                ),
            )
        client.get_item(TableName=table_name, Key={"code": {"S": PROBE_CODE}})
    except ClientError as exc:
        return f"error: {exc.response['Error']['Code']}"
    except BotoCoreError as exc:
        return f"error: {type(exc).__name__}"
    return "ok"


def main() -> int:
    result = {
        "internet": check_internet(),
        "dynamodb": check_dynamodb(os.environ.get("TABLE_NAME")),
    }
    print(json.dumps(result), flush=True)
    return 0 if result == EXPECTED else 1


if __name__ == "__main__":
    sys.exit(main())
