"""Local presentation authentication; accounts share their root's registered stores."""

import asyncio
from datetime import datetime, timezone
import hashlib
import hmac
import re
import secrets
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from starlette.responses import JSONResponse

from presentation_api.errors import PresentationError
from presentation_api.models import strict_json_loads

ITERATIONS = 600_000
MAX_PASSWORD_LENGTH = 1024
COOKIE_NAME = "ps_presentation_session"
COOKIE_PATH = "/api/presentation/v1"
SESSION_SECONDS = 30 * 24 * 60 * 60
# Unknown users still perform the same password derivation and constant-time check.
DUMMY_HASH = f"pbkdf2_sha256${ITERATIONS}${'00' * 16}${'00' * 32}"


def authentication_required():
    return PresentationError(401, "authentication_required", "\u0412\u043e\u0439\u0434\u0438\u0442\u0435 \u0432 \u0430\u043a\u043a\u0430\u0443\u043d\u0442.")


def account_not_remembered():
    return PresentationError(403, "account_not_remembered", "\u0421\u043d\u0430\u0447\u0430\u043b\u0430 \u0432\u043e\u0439\u0434\u0438\u0442\u0435 \u0432 \u044d\u0442\u043e\u0442 \u0430\u043a\u043a\u0430\u0443\u043d\u0442 \u0441 \u043f\u0430\u0440\u043e\u043b\u0435\u043c.")


def user_dto(row):
    return {"id": str(row["id"]), "login": row["login"], "display_name": row["display_name"], "role": row["role"]}


def token_hash(token: str | None):
    if token is None or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return None
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    valid = bool(re.fullmatch(r"pbkdf2_sha256\$600000\$[a-f0-9]{32}\$[a-f0-9]{64}", encoded))
    _, _, salt, expected = (encoded if valid else DUMMY_HASH).split("$")
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), ITERATIONS)
    return hmac.compare_digest(digest, bytes.fromhex(expected)) and valid


class SeedAccount(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    login: str
    display_name: str
    role: str
    password: str | None = Field(default=None, repr=False, exclude=True, min_length=1, max_length=MAX_PASSWORD_LENGTH)

    @field_validator("login")
    @classmethod
    def valid_login(cls, value):
        value = value.strip().lower()
        if not re.fullmatch(r"[a-z0-9_-]{1,128}", value):
            raise ValueError("Invalid account login")
        return value

    @field_validator("display_name")
    @classmethod
    def valid_name(cls, value):
        value = value.strip()
        if not 1 <= len(value) <= 200 or "\x00" in value:
            raise ValueError("Invalid display name")
        value.encode("utf-8")
        return value

    @field_validator("role")
    @classmethod
    def valid_role(cls, value):
        if value not in {"owner", "admin"}:
            raise ValueError("Invalid presentation role")
        return value

    @field_validator("password")
    @classmethod
    def explicit_password(cls, value):
        if value is None:
            raise ValueError("Omit password to preserve an existing hash")
        value.encode("utf-8")
        return value


class AccountSeed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    accounts: list[SeedAccount] = Field(min_length=1, max_length=100)

    @field_validator("accounts")
    @classmethod
    def unique_logins(cls, value):
        if len({account.login for account in value}) != len(value):
            raise ValueError("Duplicate account login")
        return value


class PresentationAuth:
    def __init__(self, pool, root_workspace_id: str):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", root_workspace_id):
            raise ValueError("Invalid presentation root identifier")
        self.pool = pool
        self.root_workspace_id = root_workspace_id

    async def current_user(self, token: str | None):
        digest = token_hash(token)
        if digest is None:
            raise authentication_required()
        row = await self.pool.fetchrow("""
            SELECT u.id, u.login, u.display_name, u.role
            FROM public.presentation_auth_sessions s
            JOIN public.presentation_auth_accounts a
                ON a.session_id=s.id AND a.user_id=s.active_user_id
            JOIN public.presentation_auth_users u ON u.id=a.user_id
            WHERE s.root_workspace_id=$1 AND s.token_hash=$2
                AND s.expires_at > clock_timestamp()
        """, self.root_workspace_id, digest)
        if row is None:
            raise authentication_required()
        return user_dto(row)

    async def accounts(self, token: str | None):
        digest = token_hash(token)
        rows = [] if digest is None else await self.pool.fetch("""
            SELECT u.id, u.login, u.display_name, u.role, s.active_user_id
            FROM public.presentation_auth_sessions s
            JOIN public.presentation_auth_accounts a ON a.session_id=s.id
            JOIN public.presentation_auth_users u ON u.id=a.user_id
            WHERE s.root_workspace_id=$1 AND s.token_hash=$2
                AND s.expires_at > clock_timestamp()
            ORDER BY a.authenticated_at, u.id
        """, self.root_workspace_id, digest)
        active = rows[0]["active_user_id"] if rows else None
        return {"items": [user_dto(row) for row in rows], "active_user_id": str(active) if active else None}

    async def _locked_session(self, connection, token):
        digest = token_hash(token)
        if digest is None:
            return None
        return await connection.fetchrow("""
            SELECT id, active_user_id, expires_at FROM public.presentation_auth_sessions
            WHERE root_workspace_id=$1 AND token_hash=$2 AND expires_at > clock_timestamp()
            FOR UPDATE
        """, self.root_workspace_id, digest)

    async def _lock_root(self, connection):
        # One lock order for login/switch/logout/reset prevents credential resets
        # from racing membership checks or deadlocking against session/user FKs.
        return await connection.fetchval("""
            SELECT workspace_id FROM public.presentation_workspaces
            WHERE workspace_id=$1 FOR NO KEY UPDATE
        """, self.root_workspace_id)

    async def login(self, login: str, password: str, token: str | None):
        async with self.pool.acquire() as connection, connection.transaction():
            await self._lock_root(connection)
            # Lock the credential through verification to serialize password resets.
            user = await connection.fetchrow("""
                SELECT id, login, display_name, role, password_hash FROM public.presentation_auth_users
                WHERE root_workspace_id=$1 AND login=$2 FOR UPDATE
            """, self.root_workspace_id, login.strip().lower())
            valid = await asyncio.to_thread(verify_password, password, user["password_hash"] if user else DUMMY_HASH)
            if not valid or user is None:
                raise PresentationError(401, "invalid_credentials", "\u041d\u0435\u0432\u0435\u0440\u043d\u044b\u0439 \u043b\u043e\u0433\u0438\u043d \u0438\u043b\u0438 \u043f\u0430\u0440\u043e\u043b\u044c.")
            session = await self._locked_session(connection, token)
            new_token = secrets.token_urlsafe(32)
            if session is None:
                session_id = uuid4()
                expires = await connection.fetchval("""
                    INSERT INTO public.presentation_auth_sessions
                        (id, root_workspace_id, token_hash, active_user_id, expires_at)
                    VALUES ($1,$2,$3,$4,clock_timestamp() + interval '30 days')
                    RETURNING expires_at
                """, session_id, self.root_workspace_id, token_hash(new_token), user["id"])
            else:
                session_id = session["id"]
                expires = await connection.fetchval("""
                    UPDATE public.presentation_auth_sessions
                    SET token_hash=$2, active_user_id=$3, expires_at=clock_timestamp() + interval '30 days'
                    WHERE id=$1 RETURNING expires_at
                """, session_id, token_hash(new_token), user["id"])
            await connection.execute("""
                INSERT INTO public.presentation_auth_accounts (root_workspace_id, session_id, user_id)
                VALUES ($1,$2,$3) ON CONFLICT (session_id, user_id) DO NOTHING
            """, self.root_workspace_id, session_id, user["id"])
        return user_dto(user), new_token, expires

    async def switch(self, token: str | None, user_id: str):
        try:
            selected = UUID(user_id)
        except ValueError:
            raise account_not_remembered() from None
        async with self.pool.acquire() as connection, connection.transaction():
            await self._lock_root(connection)
            session = await self._locked_session(connection, token)
            if session is None:
                raise account_not_remembered()
            user = await connection.fetchrow("""
                SELECT u.id, u.login, u.display_name, u.role
                FROM public.presentation_auth_accounts a
                JOIN public.presentation_auth_users u ON u.id=a.user_id
                WHERE a.root_workspace_id=$1 AND a.session_id=$2 AND a.user_id=$3
            """, self.root_workspace_id, session["id"], selected)
            if user is None:
                raise account_not_remembered()
            new_token = secrets.token_urlsafe(32)
            await connection.execute("""
                UPDATE public.presentation_auth_sessions SET active_user_id=$2, token_hash=$3 WHERE id=$1
            """, session["id"], selected, token_hash(new_token))
        return user_dto(user), new_token, session["expires_at"]

    async def logout(self, token: str | None):
        async with self.pool.acquire() as connection, connection.transaction():
            await self._lock_root(connection)
            session = await self._locked_session(connection, token)
            if session is None:
                return None, None
            await connection.execute("""
                DELETE FROM public.presentation_auth_accounts WHERE session_id=$1 AND user_id=$2
            """, session["id"], session["active_user_id"])
            remaining = await connection.fetchval("""
                SELECT count(*) FROM public.presentation_auth_accounts WHERE session_id=$1
            """, session["id"])
            if not remaining:
                await connection.execute("DELETE FROM public.presentation_auth_sessions WHERE id=$1", session["id"])
                return None, None
            new_token = secrets.token_urlsafe(32)
            await connection.execute("""
                UPDATE public.presentation_auth_sessions SET active_user_id=NULL, token_hash=$2 WHERE id=$1
            """, session["id"], token_hash(new_token))
        return new_token, session["expires_at"]

    async def seed_users(self, document: AccountSeed):
        async with self.pool.acquire() as connection, connection.transaction():
            # Serialize root-scoped seed calls; never implicitly create a workspace.
            root = await self._lock_root(connection)
            if root is None:
                raise ValueError("Seed an existing presentation root first")
            for account in document.accounts:
                existing = await connection.fetchrow("""
                    SELECT id, password_hash FROM public.presentation_auth_users
                    WHERE root_workspace_id=$1 AND login=$2 FOR UPDATE
                """, root, account.login)
                if existing is None and account.password is None:
                    raise ValueError("New accounts require an explicit password")
                password_hash = existing["password_hash"] if existing else None
                changed = account.password is not None and (
                    existing is None or not await asyncio.to_thread(verify_password, account.password, password_hash)
                )
                if changed:
                    password_hash = await asyncio.to_thread(hash_password, account.password)
                user_id = existing["id"] if existing else uuid4()
                await connection.execute("""
                    INSERT INTO public.presentation_auth_users
                        (id, root_workspace_id, login, display_name, role, password_hash)
                    VALUES ($1,$2,$3,$4,$5,$6)
                    ON CONFLICT (root_workspace_id, login) DO UPDATE
                    SET display_name=EXCLUDED.display_name, role=EXCLUDED.role,
                        password_hash=EXCLUDED.password_hash
                """, user_id, root, account.login, account.display_name, account.role, password_hash)
                if existing and changed:
                    # A password reset must not leave a remembered-account bypass.
                    await connection.execute("""
                        UPDATE public.presentation_auth_sessions SET active_user_id=NULL
                        WHERE root_workspace_id=$1 AND active_user_id=$2
                    """, root, user_id)
                    await connection.execute("""
                        DELETE FROM public.presentation_auth_accounts
                        WHERE root_workspace_id=$1 AND user_id=$2
                    """, root, user_id)
        return {"seeded": len(document.accounts)}


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    login: str = Field(max_length=128)
    password: str = Field(max_length=MAX_PASSWORD_LENGTH, repr=False, exclude=True)


class SwitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    user_id: str = Field(max_length=128)


class LogoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


async def auth_body(request, model):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise PresentationError(415, "unsupported_media_type", "\u041e\u0436\u0438\u0434\u0430\u0435\u0442\u0441\u044f application/json.")
    try:
        return model.model_validate(strict_json_loads(await request.body()))
    except (ValueError, ValidationError, UnicodeError, RecursionError):
        raise PresentationError(422, "invalid_document", "\u041d\u0435\u043a\u043e\u0440\u0440\u0435\u043a\u0442\u043d\u044b\u0435 \u0434\u0430\u043d\u043d\u044b\u0435 \u0437\u0430\u043f\u0440\u043e\u0441\u0430.") from None


def auth_response(body):
    return JSONResponse(body, headers={"cache-control": "no-store"})


def session_cookie(response, request, token, expires, *, renewed=False):
    # LocalRequestGuard restricts HTTP hosts to loopback; HTTPS still uses Secure.
    options = dict(path=COOKIE_PATH, httponly=True, samesite="lax", secure=request.url.scheme == "https")
    if token is None:
        response.delete_cookie(COOKIE_NAME, **options)
    else:
        max_age = SESSION_SECONDS if renewed else max(0, int((expires - datetime.now(timezone.utc)).total_seconds()))
        response.set_cookie(COOKIE_NAME, token, max_age=max_age, expires=expires, **options)
    return response


router = APIRouter(prefix=COOKIE_PATH + "/auth")


@router.get("/session")
async def session(request: Request):
    user = await request.app.state.auth.current_user(request.cookies.get(COOKIE_NAME))
    return auth_response({"user": user})


@router.get("/accounts")
async def accounts(request: Request):
    return auth_response(await request.app.state.auth.accounts(request.cookies.get(COOKIE_NAME)))


@router.post("/login")
async def login(request: Request):
    payload = await auth_body(request, LoginRequest)
    user, token, expires = await request.app.state.auth.login(payload.login, payload.password, request.cookies.get(COOKIE_NAME))
    return session_cookie(auth_response({"user": user}), request, token, expires, renewed=True)


@router.post("/switch")
async def switch(request: Request):
    payload = await auth_body(request, SwitchRequest)
    user, token, expires = await request.app.state.auth.switch(request.cookies.get(COOKIE_NAME), payload.user_id)
    return session_cookie(auth_response({"user": user}), request, token, expires)


@router.post("/logout")
async def logout(request: Request):
    await auth_body(request, LogoutRequest)
    token, expires = await request.app.state.auth.logout(request.cookies.get(COOKIE_NAME))
    return session_cookie(auth_response({"ok": True}), request, token, expires)
