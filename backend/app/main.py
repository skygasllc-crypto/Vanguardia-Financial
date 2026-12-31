import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.logging_config import configure_logging
from app.core.rate_limit import limiter
from app.services.simulated_market_service import engine as market_engine
from app.websocket.bridge import start_bridge_task
from app.websocket.router import router as websocket_router

configure_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    bridge_task = start_bridge_task()
    market_engine.start()
    logger.info("%s starting up in %s mode", settings.APP_NAME, settings.ENVIRONMENT)
    yield
    await market_engine.stop()
    bridge_task.cancel()
    logger.info("%s shutting down", settings.APP_NAME)


app = FastAPI(
    title=settings.APP_NAME,
    version="0.1.0",
    docs_url="/api/docs" if settings.DEBUG else None,
    redoc_url="/api/redoc" if settings.DEBUG else None,
    lifespan=lifespan,
)

app.state.limiter = limiter


@app.exception_handler(RateLimitExceeded)
async def rate_limit_handler(request: Request, exc: RateLimitExceeded):
    return JSONResponse(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        content={"error": {"code": "RATE_LIMITED", "message": "Too many requests. Please slow down."}},
    )


def _validation_details(exc: RequestValidationError) -> tuple[list[dict], str | None]:
    """Make validation errors JSON-safe and return the first message.

    Pydantic puts the raw ValueError inside `ctx` for custom validators (for
    example the password-strength check). That object cannot be serialized by
    JSONResponse, which turned a weak-password 422 into an unhandled 500.
    """
    details: list[dict] = []
    first_message: str | None = None
    for err in exc.errors():
        item = {k: v for k, v in err.items() if k != "ctx"}
        ctx = err.get("ctx")
        if ctx:
            item["ctx"] = {k: str(v) for k, v in ctx.items()}
        details.append(item)
        msg = err.get("msg")
        if first_message is None and isinstance(msg, str):
            first_message = msg.removeprefix("Value error, ")
    return details, first_message


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    details, first_message = _validation_details(exc)
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": first_message or "Invalid request.",
                "details": details,
            }
        },
    )


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(SlowAPIMiddleware)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    if settings.ENVIRONMENT == "production":
        response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    return response


app.include_router(api_router, prefix=settings.API_V1_PREFIX)
app.include_router(websocket_router)


@app.get("/api/health", tags=["Health"])
async def health_check():
    return {"status": "ok", "environment": settings.ENVIRONMENT}


@app.get("/test-markets", tags=["Testing"])
async def serve_test_page():
    from fastapi.responses import FileResponse
    import os
    test_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "test-markets.html")
    return FileResponse(test_file, media_type="text/html")
