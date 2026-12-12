"""Signed, short-lived identities for the public portfolio sandbox."""
from dataclasses import dataclass
import hashlib
import hmac
import os
import time
import uuid
from typing import Literal

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

Role = Literal["customer", "agent"]
ISSUER = "support-agent-sandbox"
bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Principal:
    role: Role
    email: str | None
    session_id: str


def jwt_secret() -> str:
    return os.getenv("AUTH_JWT_SECRET", "").strip()


def production_mode(configured=None) -> bool:
    # Any production signal wins; ENV=development must not override APP_ENV.
    return os.getenv('RENDER', '').lower() == 'true' or any(
        str(value).strip().lower() in {'prod', 'production'}
        for value in (configured, os.getenv('APP_ENV'), os.getenv('ENV'))
    )


def access_code_required(role, configured=None):
    return production_mode(configured) or bool(os.getenv(
        'AGENT_ACCESS_CODE' if role == 'agent' else 'REVIEWER_ACCESS_CODE', ''
    ))


def validate_access_code(role, supplied, configured=None):
    if not access_code_required(role, configured):
        return
    reviewer = os.getenv('REVIEWER_ACCESS_CODE', '')
    expected = os.getenv('AGENT_ACCESS_CODE' if role == 'agent' else 'REVIEWER_ACCESS_CODE', '')
    if len(expected) < 16 or (role == 'agent' and expected == reviewer):
        raise HTTPException(403, 'Reviewer access is unavailable. Contact the project owner.')
    if not supplied or not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(403, 'Access code not accepted. Contact the project owner.')


def validate_auth_configuration() -> None:
    if not production_mode():
        return
    missing = []
    if not jwt_secret():
        raise RuntimeError("AUTH_JWT_SECRET is required in production")
    if len(jwt_secret()) < 32 or jwt_secret() == 'local-only-change-me-use-a-random-secret':
        raise RuntimeError('Production requires a random AUTH_JWT_SECRET of at least 32 characters')
    if int(os.getenv('WEB_CONCURRENCY', '1')) != 1:
        raise RuntimeError('Approval recovery currently requires WEB_CONCURRENCY=1')
    if not os.getenv("GOOGLE_API_KEY", "").strip():
        missing.append("GOOGLE_API_KEY")
    if not os.getenv("GROQ_API_KEY", "").strip():
        missing.append("GROQ_API_KEY")
    if missing:
        raise RuntimeError(f"{', '.join(missing)} are required in production")


def token_ttl() -> int:
    return min(max(60, int(os.getenv("SESSION_TOKEN_TTL_SECONDS", "1800"))), 3600)


def issue_token(role: Role, email: str | None = None) -> tuple[str, int]:
    secret = jwt_secret()
    if not secret:
        raise HTTPException(503, detail={"code": "auth_unconfigured", "message": "Sessions are temporarily unavailable."})
    ttl = token_ttl()
    now = int(time.time())
    claims = {"iss": ISSUER, "sub": email or "support-agent", "role": role, "iat": now,
              "exp": now + ttl, "jti": uuid.uuid4().hex, "access_version": 2}
    return jwt.encode(claims, secret, algorithm="HS256"), ttl


def require_principal(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> Principal:
    if credentials is None:
        raise HTTPException(401, detail={"code": "missing_token", "message": "Choose a role to start a secure session."}, headers={"WWW-Authenticate": "Bearer"})
    try:
        claims = jwt.decode(credentials.credentials, jwt_secret(), algorithms=["HS256"], issuer=ISSUER, options={"require": ["sub", "role", "iat", "exp"]})
        if production_mode() and claims.get("access_version") != 2:
            raise jwt.InvalidTokenError("Please start a new reviewer session")
        role = claims.get("role")
        email = claims.get("sub") if role == "customer" else None
        if role not in {"customer", "agent"} or (role == "customer" and not isinstance(email, str)):
            raise jwt.InvalidTokenError("invalid role or subject")
        session_id = hashlib.sha256(credentials.credentials.encode()).hexdigest()
        return Principal(role=role, email=email, session_id=session_id)
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(401, detail={"code": "token_expired", "message": "Your session expired. Please choose a role again."}, headers={"WWW-Authenticate": "Bearer"}) from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(401, detail={"code": "invalid_token", "message": "Your session is invalid. Please choose a role again."}, headers={"WWW-Authenticate": "Bearer"}) from exc


def require_role(*roles: Role):
    def dependency(principal: Principal = Depends(require_principal)) -> Principal:
        if principal.role not in roles:
            raise HTTPException(403, detail={"code": "forbidden", "message": "This action is only available to a support agent."})
        return principal

    return dependency
