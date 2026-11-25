import io
import json
import urllib.error
import urllib.request

import pytest
from fastapi.testclient import TestClient

from shortener.main import MAX_URL_LENGTH, create_app
from shortener.storage import MemoryStorage

TARGET = "https://example.com/some/page?q=1"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("APP_VERSION", "FAIL_HEALTHCHECK", "ECS_CONTAINER_METADATA_URI_V4"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def client():
    with TestClient(create_app(MemoryStorage())) as test_client:
        yield test_client


def shorten(client, url=TARGET):
    response = client.post("/links", json={"url": url})
    assert response.status_code == 201
    return response.json()


def url_of_length(length):
    prefix = "https://example.com/"
    return prefix + "a" * (length - len(prefix))


def test_create_returns_code_short_url_and_url(client):
    body = shorten(client)
    assert set(body) == {"code", "shortUrl", "url"}
    assert body["shortUrl"] == f"http://testserver/{body['code']}"
    assert body["url"] == TARGET


def test_create_accepts_a_url_of_exactly_max_length(client):
    assert client.post("/links", json={"url": url_of_length(MAX_URL_LENGTH)}).status_code == 201


@pytest.mark.parametrize(
    "payload",
    [
        {"url": "javascript:alert(1)"},
        {"url": "ftp://example.com/file"},
        {"url": "example.com/no-scheme"},
        {"url": "https://"},
        {"url": url_of_length(MAX_URL_LENGTH + 1)},
        {"url": 42},
        {},
    ],
    ids=["javascript", "ftp", "no-scheme", "no-host", "too-long", "not-a-string", "missing-url"],
)
def test_create_rejects_bad_input_with_400(client, payload):
    assert client.post("/links", json=payload).status_code == 400


def test_create_rejects_a_body_that_is_not_json(client):
    response = client.post(
        "/links", content="not json", headers={"content-type": "application/json"}
    )
    assert response.status_code == 400


def test_redirect_sends_302_and_counts_every_hit(client):
    code = shorten(client)["code"]

    for _ in range(3):
        response = client.get(f"/{code}", follow_redirects=False)
        assert response.status_code == 302
        assert response.headers["location"] == TARGET

    stats = client.get(f"/links/{code}")
    assert stats.status_code == 200
    assert stats.json()["hits"] == 3


def test_stats_of_a_new_link(client):
    code = shorten(client)["code"]
    body = client.get(f"/links/{code}").json()
    assert set(body) == {"code", "url", "hits", "createdAt"}
    assert (body["code"], body["url"], body["hits"]) == (code, TARGET, 0)


@pytest.mark.parametrize(
    "path", ["/Zzzzzzz", "/links/Zzzzzzz", "/wp-admin", "/links/wp-admin", "/favicon.ico"]
)
def test_unknown_codes_and_junk_paths_get_404(client, path):
    assert client.get(path, follow_redirects=False).status_code == 404


class CountingStorage(MemoryStorage):
    def __init__(self):
        super().__init__()
        self.calls = 0

    def get(self, code):
        self.calls += 1
        return super().get(code)

    def increment_hits(self, code):
        self.calls += 1
        return super().increment_hits(code)


def test_junk_paths_never_reach_storage():
    storage = CountingStorage()
    with TestClient(create_app(storage)) as client:
        for path in ("/wp-admin", "/links/wp-admin", "/favicon.ico", "/.env"):
            assert client.get(path).status_code == 404
    assert storage.calls == 0


def test_health_reports_ok_version_task_and_az(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "dev", "taskId": "local", "az": "local"}


def test_health_fails_on_purpose_when_asked(monkeypatch):
    monkeypatch.setenv("FAIL_HEALTHCHECK", "true")
    monkeypatch.setenv("APP_VERSION", "v2")
    with TestClient(create_app(MemoryStorage())) as client:
        response = client.get("/health")
    assert response.status_code == 500
    assert response.json() == {"status": "failing", "version": "v2", "taskId": "local", "az": "local"}


def test_health_reads_task_id_and_az_from_ecs_metadata(monkeypatch):
    task = {
        "TaskARN": "arn:aws:ecs:eu-north-1:123456789012:task/shortener/0123456789abcdef",
        "AvailabilityZone": "eu-north-1b",
    }
    requested = []

    def fake_urlopen(url, timeout):
        requested.append(url)
        return io.BytesIO(json.dumps(task).encode())

    monkeypatch.setenv("ECS_CONTAINER_METADATA_URI_V4", "http://169.254.170.2/v4/abc")
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with TestClient(create_app(MemoryStorage())) as client:
        body = client.get("/health").json()
    assert requested == ["http://169.254.170.2/v4/abc/task"]
    assert (body["taskId"], body["az"]) == ("0123456789abcdef", "eu-north-1b")


def test_health_survives_an_unreachable_metadata_endpoint(monkeypatch):
    def refuse(url, timeout):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setenv("ECS_CONTAINER_METADATA_URI_V4", "http://169.254.170.2/v4/abc")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    with TestClient(create_app(MemoryStorage())) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert (response.json()["taskId"], response.json()["az"]) == ("unknown", "unknown")


def test_every_request_writes_one_json_log_line(client, capsys):
    capsys.readouterr()
    client.get("/health")
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert set(entry) == {"time", "method", "path", "status", "durationMs"}
    assert (entry["method"], entry["path"], entry["status"]) == ("GET", "/health", 200)


class BrokenStorage(MemoryStorage):
    def get(self, code):
        raise RuntimeError("storage is down")


def test_a_storage_failure_is_a_500_and_is_logged(capsys):
    with TestClient(create_app(BrokenStorage()), raise_server_exceptions=False) as client:
        capsys.readouterr()
        response = client.get("/links/abc1234")
    assert response.status_code == 500
    entry = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert (entry["path"], entry["status"]) == ("/links/abc1234", 500)
