import os
import secrets
import string
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Protocol

import boto3

CODE_ALPHABET = string.ascii_letters + string.digits
CODE_LENGTH = 7
MAX_CREATE_ATTEMPTS = 5


@dataclass(frozen=True)
class Link:
    code: str
    url: str
    hits: int
    created_at: str


class CodeTakenError(Exception):
    pass


class LinkStorage(Protocol):
    def put_new(self, link: Link) -> None:
        ...

    def get(self, code: str) -> Link | None:
        ...

    def increment_hits(self, code: str) -> Link | None:
        ...


class MemoryStorage:
    def __init__(self) -> None:
        self._links: dict[str, Link] = {}
        self._lock = threading.Lock()

    def put_new(self, link: Link) -> None:
        with self._lock:
            if link.code in self._links:
                raise CodeTakenError(link.code)
            self._links[link.code] = link

    def get(self, code: str) -> Link | None:
        with self._lock:
            return self._links.get(code)

    def increment_hits(self, code: str) -> Link | None:
        with self._lock:
            link = self._links.get(code)
            if link is None:
                return None
            updated = replace(link, hits=link.hits + 1)
            self._links[code] = updated
            return updated


class DynamoDBStorage:
    def __init__(self, table_name: str, client=None) -> None:
        self._table = table_name
        self._client = client or boto3.client("dynamodb")

    def put_new(self, link: Link) -> None:
        try:
            self._client.put_item(
                TableName=self._table,
                Item={
                    "code": {"S": link.code},
                    "url": {"S": link.url},
                    "hits": {"N": str(link.hits)},
                    "createdAt": {"S": link.created_at},
                },
                ConditionExpression="attribute_not_exists(#code)",
                ExpressionAttributeNames={"#code": "code"},
            )
        except self._client.exceptions.ConditionalCheckFailedException as exc:
            raise CodeTakenError(link.code) from exc

    def get(self, code: str) -> Link | None:
        response = self._client.get_item(
            TableName=self._table,
            Key={"code": {"S": code}},
            ConsistentRead=True,
        )
        item = response.get("Item")
        return _link_from_item(item) if item else None

    def increment_hits(self, code: str) -> Link | None:
        try:
            response = self._client.update_item(
                TableName=self._table,
                Key={"code": {"S": code}},
                UpdateExpression="ADD #hits :one",
                ConditionExpression="attribute_exists(#code)",
                ExpressionAttributeNames={"#hits": "hits", "#code": "code"},
                ExpressionAttributeValues={":one": {"N": "1"}},
                ReturnValues="ALL_NEW",
            )
        except self._client.exceptions.ConditionalCheckFailedException:
            return None
        return _link_from_item(response["Attributes"])


def _link_from_item(item: dict) -> Link:
    return Link(
        code=item["code"]["S"],
        url=item["url"]["S"],
        hits=int(item["hits"]["N"]),
        created_at=item["createdAt"]["S"],
    )


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def create_link(
    storage: LinkStorage,
    url: str,
    code_factory: Callable[[], str] = new_code,
) -> Link:
    for _ in range(MAX_CREATE_ATTEMPTS):
        link = Link(code=code_factory(), url=url, hits=0, created_at=_utc_now())
        try:
            storage.put_new(link)
        except CodeTakenError:
            continue
        return link
    raise RuntimeError(f"No free code after {MAX_CREATE_ATTEMPTS} attempts")


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def storage_from_env() -> LinkStorage:
    backend = os.environ.get("STORAGE")
    if backend == "memory":
        return MemoryStorage()
    if backend == "dynamodb":
        return DynamoDBStorage(os.environ["TABLE_NAME"])
    raise RuntimeError(f"STORAGE must be 'memory' or 'dynamodb', got {backend!r}")
