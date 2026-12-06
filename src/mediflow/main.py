"""FastAPI application factory, security middleware, error handlers, and static UI mount."""

import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from mediflow.api.deps import SlidingWindowRateLimiter
from mediflow.api.routes import router as api_router
from mediflow.config import (
    CSP_POLICY,
    DEPARTURE_HOUR,
    AppSettings,
    load_settings,
)
from mediflow.data.repository import InMemoryRepository
from mediflow.data.seed import build_seed
from mediflow.domain.clock import FixedClock
from mediflow.domain.exceptions import (
    ConflictError,
    DomainValidationError,
    MediflowError,
    NotFoundError,
    PayloadTooLargeError,
    RateLimitError,
)
from mediflow.domain.models import HealthStatus
from mediflow.logging_config import configure_logging
from mediflow.services.engine import SupplyEngine

logger = logging.getLogger(__name__)
WEB_DIR = Path(__file__).resolve().parent / "web"

_STATUS_MAP: dict[type[MediflowError], int] = {
    NotFoundError: status.HTTP_404_NOT_FOUND,
    ConflictError: status.HTTP_409_CONFLICT,
    DomainValidationError: status.HTTP_422_UNPROCESSABLE_ENTITY,
    RateLimitError: status.HTTP_429_TOO_MANY_REQUESTS,
    PayloadTooLargeError: status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
}


def create_app(settings: AppSettings | None = None) -> FastAPI:
    """Construct and configure the MediFlow FastAPI application.

    Args:
        settings: Optional settings override used by tests.

    Returns:
        Configured FastAPI instance.
    """
    resolved_settings = settings or load_settings()
    configure_logging(resolved_settings.log_level)

    clock = FixedClock(resolved_settings.simulation_as_of, DEPARTURE_HOUR)
    seed = build_seed(clock.today())
    repo = InMemoryRepository(seed)
    engine = SupplyEngine(repo=repo, clock=clock, settings=resolved_settings)
    rate_limiter = SlidingWindowRateLimiter(
        max_calls=resolved_settings.rate_limit_calls,
        window_seconds=resolved_settings.rate_limit_window_seconds,
    )

    application = FastAPI(
        title="MediFlow API",
        version="1.0.0",
        description="AI Medicine Supply Intelligence Platform for regional health networks.",
        docs_url="/docs",
        redoc_url="/redoc",
    )
    application.state.settings = resolved_settings
    application.state.engine = engine
    application.state.rate_limiter = rate_limiter

    _register_middleware(application, resolved_settings)
    _register_exception_handlers(application)
    application.include_router(api_router)
    _register_ui_routes(application, engine)
    return application


def _register_middleware(application: FastAPI, settings: AppSettings) -> None:
    """Attach gzip compression, restrictive CORS, body-size limit, and security headers."""
    application.add_middleware(GZipMiddleware, minimum_size=500)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    @application.middleware("http")
    async def enforce_body_limit_and_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > settings.max_body_bytes:
                    return _error_response(
                        status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        "payload_too_large",
                        f"Request body exceeds {settings.max_body_bytes} bytes.",
                    )
            except ValueError:
                return _error_response(
                    status.HTTP_400_BAD_REQUEST,
                    "bad_request",
                    "Invalid Content-Length header.",
                )

        if request.method in {"POST", "PUT", "PATCH"}:
            body = await request.body()
            if len(body) > settings.max_body_bytes:
                return _error_response(
                    status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    "payload_too_large",
                    f"Request body exceeds {settings.max_body_bytes} bytes.",
                )

        response = await call_next(request)
        _apply_security_headers(response, request.url.path)
        return response


def _apply_security_headers(response: Response, path: str) -> None:
    """Set defensive HTTP security headers on every response."""
    if not path.startswith(("/docs", "/redoc")):
        response.headers["Content-Security-Policy"] = CSP_POLICY
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"


def _register_exception_handlers(application: FastAPI) -> None:
    """Map domain, validation, and unexpected errors to safe JSON payloads."""

    @application.exception_handler(MediflowError)
    async def handle_mediflow_error(_: Request, exc: MediflowError) -> JSONResponse:
        http_status = _STATUS_MAP.get(type(exc), status.HTTP_400_BAD_REQUEST)
        return _error_response(http_status, exc.code, exc.message)

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = "; ".join(
            f"{'.'.join(str(part) for part in err.get('loc', ()))}: {err.get('msg', 'invalid')}"
            for err in exc.errors()[:5]
        )
        return _error_response(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "validation_error",
            details or "Invalid request input.",
        )

    @application.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
        return _error_response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "internal_error",
            "An unexpected internal error occurred.",
        )


def _register_ui_routes(application: FastAPI, engine: SupplyEngine) -> None:
    """Mount static web assets and serve the single-page dashboard."""
    if WEB_DIR.is_dir():
        application.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    @application.get("/", include_in_schema=False)
    def serve_dashboard() -> FileResponse:
        index_file = WEB_DIR / "index.html"
        return FileResponse(index_file)

    @application.get("/health", include_in_schema=False, response_model=HealthStatus)
    def root_health() -> HealthStatus:
        snap = engine.snapshot()
        return HealthStatus(
            status="ok",
            service="mediflow",
            as_of=snap.as_of,
            data_version=snap.version,
        )


def _error_response(http_status: int, code: str, message: str) -> JSONResponse:
    """Build a safe, uniform JSON error payload without internal stack traces."""
    return JSONResponse(
        status_code=http_status,
        content={"error": {"code": code, "message": message}},
    )


app = create_app()
