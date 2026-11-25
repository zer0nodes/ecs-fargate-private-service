import re
from dataclasses import replace

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber

from shortener.storage import (
    CODE_ALPHABET,
    CODE_LENGTH,
    MAX_CREATE_ATTEMPTS,
    CodeTakenError,
    DynamoDBStorage,
    Link,
    MemoryStorage,
    create_link,
    new_code,
    storage_from_env,
)

TABLE = "links-test"
LINK = Link(code="abc1234", url="https://example.com", hits=0, created_at="2026-11-25T12:00:00Z")
ITEM = {
    "code": {"S": "abc1234"},
    "url": {"S": "https://example.com"},
    "hits": {"N": "0"},
    "createdAt": {"S": "2026-11-25T12:00:00Z"},
}


@pytest.fixture(autouse=True)
def fake_aws(monkeypatch, tmp_path):
    for name in ("AWS_PROFILE", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-north-1")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "credentials"))
    monkeypatch.setattr(boto3, "DEFAULT_SESSION", None)


@pytest.fixture
def dynamo():
    client = boto3.client("dynamodb")
    with Stubber(client) as stubber:
        yield DynamoDBStorage(TABLE, client=client), stubber
        stubber.assert_no_pending_responses()


def test_memory_saves_and_reads_a_link():
    storage = MemoryStorage()
    storage.put_new(LINK)
    assert storage.get(LINK.code) == LINK


def test_memory_refuses_to_overwrite_a_code():
    storage = MemoryStorage()
    storage.put_new(LINK)
    with pytest.raises(CodeTakenError):
        storage.put_new(LINK)


def test_memory_counts_hits():
    storage = MemoryStorage()
    storage.put_new(LINK)
    assert storage.increment_hits(LINK.code).hits == 1
    assert storage.increment_hits(LINK.code).hits == 2
    assert storage.get(LINK.code).hits == 2


def test_memory_unknown_code():
    storage = MemoryStorage()
    assert storage.get("unknown") is None
    assert storage.increment_hits("unknown") is None


def test_new_code_is_seven_base62_characters():
    code = new_code()
    assert len(code) == CODE_LENGTH
    assert set(code) <= set(CODE_ALPHABET)


def test_create_link_retries_when_the_code_is_taken():
    storage = MemoryStorage()
    storage.put_new(LINK)
    codes = iter([LINK.code, "xyz7890"])

    link = create_link(storage, "https://example.org", code_factory=lambda: next(codes))

    assert link.code == "xyz7890"
    assert link.hits == 0
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", link.created_at)
    assert storage.get("xyz7890") == link


def test_create_link_gives_up_after_max_attempts():
    storage = MemoryStorage()
    storage.put_new(LINK)
    attempts = []

    def always_taken() -> str:
        attempts.append(LINK.code)
        return LINK.code

    with pytest.raises(RuntimeError):
        create_link(storage, "https://example.org", code_factory=always_taken)
    assert len(attempts) == MAX_CREATE_ATTEMPTS


def test_dynamodb_put_new_sends_a_conditional_write(dynamo):
    storage, stubber = dynamo
    stubber.add_response(
        "put_item",
        {},
        expected_params={
            "TableName": TABLE,
            "Item": ITEM,
            "ConditionExpression": "attribute_not_exists(#code)",
            "ExpressionAttributeNames": {"#code": "code"},
        },
    )
    storage.put_new(LINK)


def test_dynamodb_put_new_maps_a_failed_condition_to_code_taken(dynamo):
    storage, stubber = dynamo
    stubber.add_client_error("put_item", service_error_code="ConditionalCheckFailedException")
    with pytest.raises(CodeTakenError):
        storage.put_new(LINK)


def test_dynamodb_get_reads_consistently(dynamo):
    storage, stubber = dynamo
    stubber.add_response(
        "get_item",
        {"Item": ITEM},
        expected_params={
            "TableName": TABLE,
            "Key": {"code": {"S": LINK.code}},
            "ConsistentRead": True,
        },
    )
    assert storage.get(LINK.code) == LINK


def test_dynamodb_get_unknown_code(dynamo):
    storage, stubber = dynamo
    stubber.add_response("get_item", {})
    assert storage.get("unknown") is None


def test_dynamodb_increment_hits_is_one_atomic_update(dynamo):
    storage, stubber = dynamo
    stubber.add_response(
        "update_item",
        {"Attributes": {**ITEM, "hits": {"N": "1"}}},
        expected_params={
            "TableName": TABLE,
            "Key": {"code": {"S": LINK.code}},
            "UpdateExpression": "ADD #hits :one",
            "ConditionExpression": "attribute_exists(#code)",
            "ExpressionAttributeNames": {"#hits": "hits", "#code": "code"},
            "ExpressionAttributeValues": {":one": {"N": "1"}},
            "ReturnValues": "ALL_NEW",
        },
    )
    assert storage.increment_hits(LINK.code) == replace(LINK, hits=1)


def test_dynamodb_increment_unknown_code(dynamo):
    storage, stubber = dynamo
    stubber.add_client_error("update_item", service_error_code="ConditionalCheckFailedException")
    assert storage.increment_hits("unknown") is None


def test_dynamodb_other_errors_are_not_swallowed(dynamo):
    storage, stubber = dynamo
    stubber.add_client_error("get_item", service_error_code="AccessDeniedException")
    with pytest.raises(ClientError):
        storage.get(LINK.code)


def test_storage_from_env_memory(monkeypatch):
    monkeypatch.setenv("STORAGE", "memory")
    assert isinstance(storage_from_env(), MemoryStorage)


def test_storage_from_env_dynamodb(monkeypatch):
    monkeypatch.setenv("STORAGE", "dynamodb")
    monkeypatch.setenv("TABLE_NAME", TABLE)
    assert isinstance(storage_from_env(), DynamoDBStorage)


def test_storage_from_env_dynamodb_needs_a_table_name(monkeypatch):
    monkeypatch.setenv("STORAGE", "dynamodb")
    monkeypatch.delenv("TABLE_NAME", raising=False)
    with pytest.raises(KeyError, match="TABLE_NAME"):
        storage_from_env()


@pytest.mark.parametrize("value", [None, "", "Memory", "postgres"])
def test_storage_from_env_rejects_anything_else(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("STORAGE", raising=False)
    else:
        monkeypatch.setenv("STORAGE", value)
    with pytest.raises(RuntimeError, match="STORAGE must be"):
        storage_from_env()
