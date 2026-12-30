"""Authenticated account bootstrap. No worker, storage client, model or task router."""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from .auth import JwtVerifier, verify_bearer
from .config import Settings
from .database import session_factory
from .errors import CoworkerError
from .repository import Repository


def mount_account(app: FastAPI, settings: Settings) -> None:
    verifier = JwtVerifier(settings.auth_issuer, settings.auth_audience)
    repository = Repository(session_factory(settings.database_url), settings)
    previous_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        try:
            async with previous_lifespan(application) as state:
                yield state
        finally:
            repository.sessions.kw["bind"].dispose()

    app.router.lifespan_context = lifespan

    @app.get("/api/v1/me")
    async def account(request: Request):
        headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        try:
            principal = await verify_bearer(request, verifier)
            profile = await run_in_threadpool(repository.ensure_account, principal)
        except CoworkerError as error:
            return JSONResponse({"error": {"code": error.code, "message": error.message}},
                                status_code=error.status_code, headers=headers)
        except SQLAlchemyError:
            return JSONResponse({"error": {"code": "account_unavailable",
                                           "message": "Your account is temporarily unavailable."}},
                                status_code=503, headers=headers)
        # An absent access projection means legacy access for older clients.
        # Never derive an execution grant from a successful account lookup.
        return JSONResponse({
            **profile, "account_only": True,
            "access": {"enabled": True, "status": "unknown", "tier": "unknown",
                       "allowed_reply_modes": [], "default_reply_mode": None, "can_start_work": False},
        }, headers=headers)
