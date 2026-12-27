"""FastAPI lifecycle, structured request logs and safe error responses."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from http import HTTPStatus
import json
import logging
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DisconnectionError, OperationalError, TimeoutError
from sqlalchemy.orm import sessionmaker
from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles

from backend.api import router
from backend.auth import Authentication
from backend.config import AuthSettings, GenieSettings, McpSettings, OrderSettings, PROJECT_ROOT, Settings, WebSettings, postgres_url
from backend.database import make_engine
from backend.genie_api import router as genie_router
from backend.genie_llm import GenieProvider
from backend.mcp_server import McpEndpoint, create_mcp_manager
from backend.services import CommerceError


logger = logging.getLogger("twiggy.commerce")


def log_event(level: int, event: str, **fields) -> None:
    logger.log(level, json.dumps({
        "time": datetime.now(timezone.utc).isoformat(),
        "level": logging.getLevelName(level), "event": event, **fields,
    }))


def error_response(status: int, code: str, message: str, *, headers=None, fields=None, details=None):
    detail = {"code": code, "message": message}
    if fields is not None:
        detail["fields"] = fields
    if details is not None:
        detail["details"] = details
    return JSONResponse(status_code=status, content={"error": detail}, headers=headers)


def create_app(engine: Engine | None = None, *, auth_settings: AuthSettings | None = None) -> FastAPI:
    settings = WebSettings()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        configuration = auth_settings if auth_settings is not None else AuthSettings()
        key = configuration.jwt_secret
        application.state.authentication = (
            Authentication(key, configuration.jwt_access_token_minutes) if key is not None else None
        )
        application.state.order_settings = OrderSettings()
        application.state.genie_settings = GenieSettings()
        application.state.genie_provider = GenieProvider(application.state.genie_settings)
        application.state.genie_mcp_local_url = (
            f"https://{settings.render_external_hostname}/mcp" if settings.render_external_hostname else "http://127.0.0.1/mcp"
        )
        application.state.genie_tasks = set()
        db = engine if engine is not None else make_engine(postgres_url(Settings().database_url))
        application.state.session_factory = sessionmaker(bind=db)
        log_event(logging.INFO, "api.started")
        try:
            mcp_settings = McpSettings()
            if settings.render_external_hostname:
                mcp_settings.mcp_allowed_hosts = list(dict.fromkeys([
                    *mcp_settings.mcp_allowed_hosts, settings.render_external_hostname,
                ]))
            application.state.mcp_manager = create_mcp_manager(
                application.state.session_factory, mcp_settings,
                application.state.order_settings.order_confirmation_ttl_seconds,
            )
            async with application.state.mcp_manager.run():
                try:
                    yield
                finally:
                    tasks = tuple(application.state.genie_tasks)
                    for task in tasks:
                        task.cancel()
                    if tasks:
                        await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            if engine is None:
                db.dispose()
            log_event(logging.INFO, "api.stopped")

    application = FastAPI(title="Twiggy Commerce", version="0.1.0", lifespan=lifespan)
    application.include_router(router)
    application.include_router(genie_router)
    application.router.add_route("/mcp", McpEndpoint())
    frontend = PROJECT_ROOT / "frontend" / "dist"
    if frontend.is_dir():
        application.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")

    @application.middleware("http")
    async def request_log(request: Request, call_next):
        start = perf_counter()
        request_id = uuid4().hex
        request.state.request_id = request_id
        response = await call_next(request)
        if request.url.path in {"/", "/index.html"} and response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
            )
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
        if getattr(request.state, "vary_on_authorization", False):
            response.headers.add_vary_header("Authorization")
            if "authorization" in request.headers:
                response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Request-ID"] = request_id
        route = request.scope.get("route")
        log_event(
            logging.INFO, "http.request", request_id=request_id, method=request.method,
            route=getattr(route, "path", None), status=response.status_code,
            elapsed_ms=round((perf_counter() - start) * 1000, 2),
        )
        return response

    @application.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException):
        try:
            code = HTTPStatus(exc.status_code).name.lower()
        except ValueError:
            code = "http_error"
        message = exc.detail if isinstance(exc.detail, str) and exc.status_code < 500 else "Request failed."
        return error_response(exc.status_code, code, message, headers=exc.headers)

    @application.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, exc: RequestValidationError):
        fields = []
        for error in exc.errors():
            location = error["loc"]
            if error["type"] == "extra_forbidden":
                location = location[:-1]
            fields.append(".".join(map(str, location)))
        return error_response(422, "invalid_request", "Request validation failed.", fields=fields)

    @application.exception_handler(CommerceError)
    async def commerce_error(_request: Request, exc: CommerceError):
        return error_response(
            exc.status, exc.code, str(exc),
            headers={"Cache-Control": "no-store"}, details=exc.details,
        )

    async def database_unavailable(request: Request, exc: Exception):
        log_event(
            logging.WARNING, "database.unavailable",
            request_id=request.state.request_id, error_type=type(exc).__name__,
        )
        return error_response(503, "database_unavailable", "Database is temporarily unavailable.")

    for error_type in (OperationalError, DisconnectionError, TimeoutError):
        application.add_exception_handler(error_type, database_unavailable)

    @application.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception):
        request_id = getattr(request.state, "request_id", None)
        route = request.scope.get("route")
        log_event(
            logging.ERROR, "http.internal_error", request_id=request_id, method=request.method,
            route=getattr(route, "path", None), status=500, error_type=type(exc).__name__,
        )
        headers = {"X-Request-ID": request_id} if request_id else None
        return error_response(500, "internal_error", "An unexpected error occurred.", headers=headers)

    if settings.cors_allowed_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_allowed_origins,
            allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "MCP-Protocol-Version", "Mcp-Session-Id", "Last-Event-ID"],
            expose_headers=["Mcp-Session-Id", "X-Request-ID"],
            max_age=600,
        )
    return application


app = create_app()


if __name__ == "__main__":
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    uvicorn.run(app, host="127.0.0.1", port=8000, access_log=False)
