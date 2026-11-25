import json
import os
import time
import urllib.request
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel

from shortener.storage import (
    CODE_ALPHABET,
    CODE_LENGTH,
    LinkStorage,
    create_link,
    storage_from_env,
)

MAX_URL_LENGTH = 2048


class CreateLinkRequest(BaseModel):
    url: str


def create_app(storage: LinkStorage | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.storage = storage if storage is not None else storage_from_env()
        app.state.version = os.environ.get("APP_VERSION", "dev")
        app.state.fail_healthcheck = os.environ.get("FAIL_HEALTHCHECK", "false").lower() == "true"
        app.state.task_id, app.state.az = read_task_metadata()
        yield

    app = FastAPI(title="shortener", lifespan=lifespan)

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            log_request(request, status, start)

    @app.exception_handler(RequestValidationError)
    async def bad_request(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=400, content={"detail": "Invalid request body"})

    @app.get("/health")
    def health():
        body = {
            "status": "ok",
            "version": app.state.version,
            "taskId": app.state.task_id,
            "az": app.state.az,
        }
        if app.state.fail_healthcheck:
            return JSONResponse(status_code=500, content={**body, "status": "failing"})
        return body

    @app.post("/links", status_code=201)
    def shorten(payload: CreateLinkRequest, request: Request):
        if not is_valid_target(payload.url):
            raise HTTPException(
                status_code=400,
                detail=f"url must use http or https and be at most {MAX_URL_LENGTH} characters",
            )
        link = create_link(app.state.storage, payload.url)
        return {
            "code": link.code,
            "shortUrl": f"{request.base_url}{link.code}",
            "url": link.url,
        }

    @app.get("/links/{code}")
    def stats(code: str):
        link = app.state.storage.get(code) if is_code(code) else None
        if link is None:
            raise HTTPException(status_code=404, detail="Unknown code")
        return {
            "code": link.code,
            "url": link.url,
            "hits": link.hits,
            "createdAt": link.created_at,
        }

    @app.get("/{code}")
    def follow(code: str):
        link = app.state.storage.increment_hits(code) if is_code(code) else None
        if link is None:
            raise HTTPException(status_code=404, detail="Unknown code")
        return RedirectResponse(link.url, status_code=302)

    return app


def is_valid_target(url: str) -> bool:
    if len(url) > MAX_URL_LENGTH:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def is_code(value: str) -> bool:
    return len(value) == CODE_LENGTH and all(c in CODE_ALPHABET for c in value)


def read_task_metadata() -> tuple[str, str]:
    base = os.environ.get("ECS_CONTAINER_METADATA_URI_V4")
    if not base:
        return "local", "local"
    try:
        with urllib.request.urlopen(f"{base}/task", timeout=2) as response:
            task = json.load(response)
    except (OSError, ValueError):
        return "unknown", "unknown"
    task_arn = task.get("TaskARN", "unknown")
    return task_arn.rsplit("/", 1)[-1], task.get("AvailabilityZone", "unknown")


def log_request(request: Request, status: int, start: float) -> None:
    print(
        json.dumps(
            {
                "time": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                "method": request.method,
                "path": request.url.path,
                "status": status,
                "durationMs": round((time.perf_counter() - start) * 1000, 1),
            }
        ),
        flush=True,
    )


app = create_app()
