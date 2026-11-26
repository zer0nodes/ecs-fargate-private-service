import contextlib
import errno
import json
import socket

import boto3
import pytest
from botocore.exceptions import ConnectTimeoutError, NoRegionError
from botocore.stub import Stubber

from shortener import egress_check
from shortener.egress_check import (
    PROBE_CODE,
    TIMEOUT_SECONDS,
    check_dynamodb,
    check_internet,
    main,
)

TABLE = "links-test"
FIRST = ("203.0.113.10", 443)
SECOND = ("203.0.113.11", 443)


class FakeNetwork:
    def __init__(self):
        self.dns_error = None
        self.connect_error = None
        self.lookups = []
        self.attempts = []

    def getaddrinfo(self, host, port, family, kind):
        self.lookups.append((host, port, family, kind))
        if self.dns_error:
            raise self.dns_error
        return [(family, kind, 6, "", FIRST), (family, kind, 6, "", SECOND)]

    def create_connection(self, address, timeout):
        self.attempts.append((address, timeout))
        if self.connect_error:
            raise self.connect_error
        return contextlib.nullcontext()


@pytest.fixture
def network(monkeypatch):
    fake = FakeNetwork()
    monkeypatch.setattr(socket, "getaddrinfo", fake.getaddrinfo)
    monkeypatch.setattr(socket, "create_connection", fake.create_connection)
    return fake


def test_internet_reachable_when_a_connection_opens(network):
    assert check_internet() == "reachable"
    assert network.lookups == [("example.com", 443, socket.AF_INET, socket.SOCK_STREAM)]
    assert network.attempts == [(FIRST, TIMEOUT_SECONDS)]


@pytest.mark.parametrize(
    "error",
    [TimeoutError("timed out"), OSError(errno.ENETUNREACH, "Network is unreachable")],
    ids=["timeout", "no-route"],
)
def test_internet_unreachable_when_the_connection_fails(network, error):
    network.connect_error = error
    assert check_internet() == "unreachable"
    assert network.attempts == [(FIRST, TIMEOUT_SECONDS)]


def test_internet_unreachable_when_the_name_does_not_resolve(network):
    network.dns_error = socket.gaierror("Name or service not known")
    assert check_internet() == "unreachable"
    assert network.attempts == []


@pytest.fixture
def dynamo():
    client = boto3.client("dynamodb")
    with Stubber(client) as stubber:
        yield client, stubber
        stubber.assert_no_pending_responses()


def test_dynamodb_ok_after_one_get_item(dynamo):
    client, stubber = dynamo
    stubber.add_response(
        "get_item", {}, expected_params={"TableName": TABLE, "Key": {"code": {"S": PROBE_CODE}}}
    )
    assert check_dynamodb(TABLE, client=client) == "ok"


def test_dynamodb_names_the_error_it_got_back(dynamo):
    client, stubber = dynamo
    stubber.add_client_error("get_item", service_error_code="AccessDeniedException")
    assert check_dynamodb(TABLE, client=client) == "error: AccessDeniedException"


class NoAnswer:
    def get_item(self, **kwargs):
        raise ConnectTimeoutError(endpoint_url="https://dynamodb.eu-north-1.amazonaws.com")


def test_dynamodb_names_a_connection_timeout():
    assert check_dynamodb(TABLE, client=NoAnswer()) == "error: ConnectTimeoutError"


def test_dynamodb_default_client_fails_fast(monkeypatch):
    created = []

    def fake_client(service, config):
        created.append((service, config))
        return NoAnswer()

    monkeypatch.setattr(boto3, "client", fake_client)
    check_dynamodb(TABLE)
    assert len(created) == 1
    service, config = created[0]
    assert service == "dynamodb"
    assert (config.connect_timeout, config.read_timeout) == (TIMEOUT_SECONDS, TIMEOUT_SECONDS)
    assert config.retries == {"total_max_attempts": 1}


def test_dynamodb_names_a_missing_region(monkeypatch):
    def no_region(*args, **kwargs):
        raise NoRegionError()

    monkeypatch.setattr(boto3, "client", no_region)
    assert check_dynamodb(TABLE) == "error: NoRegionError"


@pytest.mark.parametrize("table_name", [None, ""])
def test_dynamodb_without_a_table_name_never_creates_a_client(monkeypatch, table_name):
    def must_not_be_called(*args, **kwargs):
        raise AssertionError("no AWS client without a table name")

    monkeypatch.setattr(boto3, "client", must_not_be_called)
    assert check_dynamodb(table_name) == "error: TABLE_NAME not set"


def fake_checks(monkeypatch, internet, dynamodb):
    monkeypatch.setattr(egress_check, "check_internet", lambda: internet)
    monkeypatch.setattr(egress_check, "check_dynamodb", lambda table_name: dynamodb)


def test_main_prints_the_expected_line_and_exits_0_when_isolated(monkeypatch, capsys):
    fake_checks(monkeypatch, internet="unreachable", dynamodb="ok")
    assert main() == 0
    assert capsys.readouterr().out == '{"internet": "unreachable", "dynamodb": "ok"}\n'


@pytest.mark.parametrize(
    "internet, dynamodb",
    [("reachable", "ok"), ("unreachable", "error: ConnectTimeoutError")],
    ids=["internet-reachable", "dynamodb-failing"],
)
def test_main_exits_1_for_any_other_result(monkeypatch, capsys, internet, dynamodb):
    fake_checks(monkeypatch, internet=internet, dynamodb=dynamodb)
    assert main() == 1
    assert json.loads(capsys.readouterr().out) == {"internet": internet, "dynamodb": dynamodb}


def test_main_passes_the_table_name_from_the_environment(monkeypatch):
    seen = []

    def record(table_name):
        seen.append(table_name)
        return "ok"

    monkeypatch.setenv("TABLE_NAME", TABLE)
    monkeypatch.setattr(egress_check, "check_internet", lambda: "unreachable")
    monkeypatch.setattr(egress_check, "check_dynamodb", record)
    main()
    assert seen == [TABLE]
