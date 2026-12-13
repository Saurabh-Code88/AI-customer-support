"""FastAPI backend + tiny web UI for the support resolution agent.

Run:  python -m uvicorn support_agent.api:app --reload      (from the project folder, with PYTHONPATH=src)
Open: http://127.0.0.1:8000
"""
import hashlib
import os
import json
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Lock
from typing import Literal

# Load env and strict checkpoint settings before importing LangGraph modules.
from .config import (
    APP_ENV,
    DEMO_RESET_COOLDOWN_SECONDS,
    FRONTEND_ORIGIN,
    LANGGRAPH_STRICT_MSGPACK as _strict_msgpack,  # noqa: F401
    MAX_REQUEST_BODY_BYTES,
    TICKET_RATE_LIMIT_PER_IP,
    TICKET_RATE_LIMIT_PER_SESSION,
    TICKET_RATE_LIMIT_WINDOW_SECONDS,
)

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from langgraph.types import Command
from pydantic import BaseModel, Field, field_validator

from . import tools
from . import database
from . import conversations
from . import public_demo
from .database import database_ready
from .logging_config import configure_logging, redact_emails, ticket_context
from .auth import Principal, issue_token, require_principal, require_role, validate_auth_configuration, production_mode, access_code_required, validate_access_code
from .security import RequestSizeLimitMiddleware
from .presentation import customer_ticket, FAILED

STATIC = Path(__file__).parent / "static"
logger = configure_logging()


class TicketIn(BaseModel):
    model_config = {"extra": "forbid"}
    message: str = Field(min_length=3, max_length=2000)
    conversation_id: str | None = Field(default=None, max_length=64)

    @field_validator('message', mode='before')
    @classmethod
    def normalize_message(cls, value):
        return value.strip() if isinstance(value, str) else value


def _valid_customer_email(email: str | None) -> bool:
    return bool(email and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email))


def _invalid_customer_email() -> JSONResponse:
    return JSONResponse(status_code=422, content={"error": {
        "code": "validation_error", "message": "Invalid request.",
        "fields": [{"field": "email", "code": "invalid_email"}],
    }})


class SessionIn(BaseModel):
    access_code: str | None = Field(default=None, max_length=256, repr=False)
    role: Literal["customer", "agent"]
    customer_email: str | None = Field(default=None, min_length=3, max_length=200)


class ApprovalIn(BaseModel):
    decision: Literal["approve", "reject"]


def _shape(ticket_id: str, values: dict, pending_payload=None) -> dict:
    """One consistent response format for every endpoint."""
    return {
        "ticket_id": ticket_id,
        "status": "pending_approval" if pending_payload else values.get("resolution"),
        "reply": None if pending_payload else values.get("reply"),
        "approval": pending_payload,
        "audit": redact_emails(values.get("audit", [])),
    }


def _approval_error(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
    )


def create_app(graph=None) -> FastAPI:
    """Pass a prebuilt graph for tests. Otherwise the real graph is built on first use."""
    holder = {
        "graph": graph,
        "checkpointer": None,
        "approval_locks": {},
        "approval_locks_guard": Lock(),
    }

    @asynccontextmanager
    async def lifespan(_app):
        validate_auth_configuration()
        database.run_migrations()
        database.recover_abandoned_tickets()
        from .seed import seed_orders

        seed_orders()
        if holder["graph"] is not None:
            yield
            return
        with database.checkpointer_context() as checkpointer:
            holder["checkpointer"] = checkpointer
            yield

    app = FastAPI(title="Support Resolution Agent", lifespan=lifespan)
    app.include_router(public_demo.router)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    app.add_middleware(CORSMiddleware, allow_origins=[FRONTEND_ORIGIN], allow_credentials=True,
                       allow_methods=["GET", "POST", "OPTIONS"], allow_headers=["Authorization", "Content-Type", "Idempotency-Key"])
    app.add_middleware(
        RequestSizeLimitMiddleware, max_bytes=MAX_REQUEST_BODY_BYTES,
        secure_hsts=production_mode(APP_ENV),
    )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError):
        fields = [{"field": ".".join(map(str, error.get("loc", ())[1:])), "code": error.get("type", "invalid")}
                  for error in exc.errors()]
        return JSONResponse(status_code=422, content={"error": {
            "code": "validation_error", "message": "Invalid request.", "fields": fields,
        }})

    def get_graph():
        if holder["graph"] is None:
            try:
                from .config import get_fast_llm, get_main_llm, get_other_provider_llm, MAIN_PROVIDER
                from .graph import build_graph

                holder["graph"] = build_graph(
                    get_fast_llm(), get_main_llm(), holder["checkpointer"],
                    fast_fallback=get_other_provider_llm("groq"),
                    main_fallback=get_other_provider_llm(MAIN_PROVIDER),
                )
            except Exception as e:  # noqa: BLE001 - usually missing API keys
                raise HTTPException(503, f"Could not start the agent (check API keys in .env): {e}")
        return holder["graph"]

    def cfg(ticket_id: str):
        return {"configurable": {"thread_id": ticket_id}}

    def approval_lock(ticket_id: str):
        with holder["approval_locks_guard"]:
            return holder["approval_locks"].setdefault(ticket_id, Lock())

    def ticket_rate_limit(request: Request, principal: Principal) -> JSONResponse | None:
        ip = request.client.host if request.client else "unknown"
        ip_key = hashlib.sha256(ip.encode()).hexdigest()
        allowed_ip = database.consume_quota(
            "ticket_ip", ip_key, limit=TICKET_RATE_LIMIT_PER_IP,
            window_seconds=TICKET_RATE_LIMIT_WINDOW_SECONDS,
        )
        allowed_session = database.consume_quota(
            "ticket_session", principal.session_id, limit=TICKET_RATE_LIMIT_PER_SESSION,
            window_seconds=TICKET_RATE_LIMIT_WINDOW_SECONDS,
        ) if allowed_ip else False
        if allowed_ip and allowed_session:
            return None
        return JSONResponse(status_code=429, content={"error": {
            "code": "ticket_rate_limited", "message": "Too many ticket submissions. Please try again shortly.",
        }})

    def demo_limit_response() -> JSONResponse:
        return JSONResponse(status_code=429, content={"error": {
            "code": "demo_limit_reached", "message": "Demo limit reached. Try again later.",
        }})

    def remember(ticket_id: str, values: dict, *, created_at=None, steps=None):
        pending = values.get("approval") == "pending" or bool(values.get("__interrupt__"))
        status = "pending_approval" if pending else values.get("resolution", "processing")
        database.upsert_ticket(
            ticket_id,
            values.get("message", ""),
            values.get("customer_email", ""),
            status=status,
            values=values,
            steps=steps,
            created_at=created_at,
            audit=values.get("audit", []),
        )

    def current_values(g, ticket_id: str, fallback=None):
        snap = g.get_state(cfg(ticket_id))
        values = dict(snap.values or fallback or {})
        if snap.next and snap.tasks and snap.tasks[0].interrupts:
            values["__interrupt__"] = [{"value": snap.tasks[0].interrupts[0].value}]
        return values

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/ready")
    def ready():
        if not database_ready():
            logger.warning("Readiness probe failed: database unavailable")
            raise HTTPException(status_code=503, detail="Database unavailable")
        return {"ok": True, "database": "ready"}

    @app.post('/conversations')
    def new_conversation(principal: Principal = Depends(require_role('customer'))):
        return conversations.create(principal.email)

    @app.get('/conversations')
    def conversation_list(principal: Principal = Depends(require_role('customer'))):
        return conversations.list_owned(principal.email)

    @app.get('/conversations/{conversation_id}')
    def conversation_detail(conversation_id: str, principal: Principal = Depends(require_role('customer'))):
        return conversations.detail(conversation_id, principal.email)

    @app.get('/customer/orders')
    def customer_orders(principal: Principal = Depends(require_role('customer'))):
        from sqlalchemy import select, func
        from .models import Order
        from .config import REFUND_AUTO_LIMIT
        with database.get_session_factory()() as session:
            rows = session.scalars(select(Order).where(func.lower(Order.customer_email) == principal.email.lower()))
            return [{'order_id': r.order_id, 'status': r.status, 'total': str(r.total),
                     'refunded': str(r.refunded), 'days_since_delivery': r.days_since_delivery,
                     'refund_requires_approval': r.total - r.refunded > REFUND_AUTO_LIMIT} for r in rows]

    @app.get("/auth/customers")
    def auth_customers():
        if public_demo.enabled():
            return sorted({o['customer_email'] for o in public_demo.DEMO_ORDERS})
        ensure_demo_auth()
        return sorted({order["customer_email"] for order in tools.list_orders()})

    def ensure_demo_auth():
        if production_mode(APP_ENV) and not os.getenv('REVIEWER_ACCESS_CODE'):
            raise HTTPException(403, 'Reviewer access is not configured')

    @app.get('/auth/access')
    def auth_access():
        return {'public_customer_demo': public_demo.enabled(),
                **{role + '_code_required': access_code_required(role, APP_ENV)
                   for role in ('customer', 'agent')}}

    @app.post("/auth/session")
    def create_session(body: SessionIn, request: Request):
        ensure_demo_auth()
        ip = request.client.host if request.client else 'unknown'
        if not database.consume_quota('session_ip', hashlib.sha256(ip.encode()).hexdigest(), limit=10, window_seconds=60):
            raise HTTPException(429, 'Too many session requests')
        validate_access_code(body.role, body.access_code, APP_ENV)
        email = None
        if body.role == "customer":
            email = (body.customer_email or "").strip().lower()
            if not any(order["customer_email"].lower() == email for order in tools.list_orders()):
                raise HTTPException(422, detail={"code": "unknown_customer", "message": "Choose one of the demo customers."})
        elif body.customer_email:
            raise HTTPException(422, detail={"code": "invalid_session", "message": "A support agent session does not use a customer email."})
        token, ttl = issue_token(body.role, email)
        return {"access_token": token, "token_type": "bearer", "expires_in": ttl, "role": body.role, "email": email}

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    def ticket_response(ticket_id, principal):
        info = database.get_ticket(ticket_id)
        if info is None or (principal.role == 'customer' and info['email'].lower() != principal.email.lower()):
            raise HTTPException(404, 'Ticket not found')
        values = info['values']
        pending = {'proposed_action': values.get('decision', {})} if info['status'] == 'pending_approval' else None
        if principal.role == 'customer':
            return {**customer_ticket(ticket_id, values, principal.email, status=info['status'], pending=pending, info=info),
                    'conversation_id': info['conversation_id']}
        return {**_shape(ticket_id, values, pending), **{key: info[key] for key in
                ('message', 'email', 'steps', 'created_at', 'resolved_at')},
                'status': info['status'], 'audit': info['audit'],
                'order': values.get('order'), 'decision': values.get('decision'),
                'policy_result': values.get('policy_result')}

    def prepare_submission(request, body, principal):
        if not _valid_customer_email(principal.email):
            return _invalid_customer_email()
        if body.conversation_id:
            conversations.detail(body.conversation_id, principal.email)
        key = request.headers.get('Idempotency-Key') or uuid.uuid4().hex
        if not re.fullmatch(r'[A-Za-z0-9_-]{8,128}', key):
            raise HTTPException(422, 'Invalid Idempotency-Key')
        try:
            existing = database.find_submission(principal.email, key, body.message, body.conversation_id)
            if existing and database.get_ticket(existing)['status'] != 'failed':
                return existing, False, False
            if existing and database.recorded_refund(existing):
                return existing, database.claim_failed_ticket(existing), True
            if not database.daily_llm_capacity_available():
                return demo_limit_response()
            limited = ticket_rate_limit(request, principal)
            if limited:
                return limited
            if existing:
                return existing, database.claim_failed_ticket(existing), True
            ticket_id, execute = (conversations.reserve(principal.email, key, body.message, body.conversation_id)
                                  if body.conversation_id else database.reserve_submission(principal.email, key, body.message))
            return ticket_id, execute, False
        except database.SubmissionConflict as exc:
            raise HTTPException(409, str(exc)) from exc

    def execute_submission(ticket_id, body, principal, retry):
        initial = {'ticket_id': ticket_id, 'message': database.get_ticket(ticket_id)['values'].get('input_message', body.message),
                   'customer_email': principal.email, 'resolution': None, 'approval': None, 'llm_failure': None,
                   'intent_hint': database.get_ticket(ticket_id)['values'].get('intent_hint')}
        if retry:
            refund = database.recorded_refund(ticket_id)
            if refund:
                # A commit may have succeeded before a response/checkpoint failed.
                # The ledger is authoritative: never ask the model to invent another action.
                return {**initial, 'order_id': refund['order_id'],
                        'order': tools.get_customer_order(refund['order_id'], principal.email),
                        'decision': {'action': 'use_tool', 'tool_name': 'issue_refund',
                                     'order_id': refund['order_id'], 'amount': str(refund['refunded'])},
                        'tool_result': refund, 'resolution': 'resolved',
                        'reply': f"Your refund of {refund['refunded_text']} was recorded. It has not been repeated.",
                        'audit': ['tool: recorded refund recovered', 'log: audit record written']}
        g = get_graph()
        if retry:
            snap = g.get_state(cfg(ticket_id))
            values = dict(snap.values or {})
            old_order = values.get('order') or {}
            if old_order and not tools.get_customer_order(old_order.get('order_id'), principal.email):
                raise RuntimeError('Legacy checkpoint requires support review')
            if values.get('resolution') and not snap.next:
                if values['resolution'] == 'needs_info' and database.get_ticket(ticket_id)['values'].get('input_message'):
                    return g.invoke(initial, cfg(ticket_id))
                return values
            if values:
                # Resume the same saved action, not a newly classified financial request.
                return g.invoke(None, cfg(ticket_id))
        return g.invoke(initial, cfg(ticket_id))

    def save_result(ticket_id, result, body, principal):
        pending = result.get('__interrupt__')
        remember(ticket_id, {**result, 'message': body.message, 'customer_email': principal.email,
                             'approval': 'pending' if pending else result.get('approval')})
        conversations.record_reply(ticket_id, ticket_response(ticket_id, principal))

    @app.post('/tickets')
    def create_ticket(request: Request, body: TicketIn, principal: Principal = Depends(require_role('customer'))):
        prepared = prepare_submission(request, body, principal)
        if isinstance(prepared, JSONResponse):
            return prepared
        ticket_id, execute, retry = prepared
        if execute:
            try:
                with ticket_context(ticket_id):
                    result = execute_submission(ticket_id, body, principal, retry)
                    save_result(ticket_id, result, body, principal)
            except Exception as exc:
                database.fail_ticket(ticket_id)
                conversations.record_reply(ticket_id, ticket_response(ticket_id, principal))
                logger.error('Ticket processing failed', extra={'ticket_id': ticket_id, 'error_type': type(exc).__name__})
                return JSONResponse(status_code=503, content={**ticket_response(ticket_id, principal),
                                    'error': {'code': 'processing_failed', 'message': FAILED}})
        packet = ticket_response(ticket_id, principal)
        return JSONResponse(status_code=202 if packet['status'] == 'processing' else 200, content=packet)

    @app.post('/tickets/stream')
    def create_ticket_stream(request: Request, body: TicketIn, principal: Principal = Depends(require_role('customer'))):
        prepared = prepare_submission(request, body, principal)
        if isinstance(prepared, JSONResponse):
            return prepared
        ticket_id, execute, retry = prepared

        def events():
            try:
                yield f'event: ticket\ndata: {json.dumps({"ticket_id": ticket_id})}\n\n'
                if execute:
                    if retry:
                        result = execute_submission(ticket_id, body, principal, True)
                    else:
                        g = get_graph()
                        initial = {'ticket_id': ticket_id, 'message': database.get_ticket(ticket_id)['values'].get('input_message', body.message),
                   'customer_email': principal.email, 'resolution': None, 'approval': None, 'llm_failure': None,
                   'intent_hint': database.get_ticket(ticket_id)['values'].get('intent_hint')}
                        for update in g.stream(initial, cfg(ticket_id), stream_mode='updates'):
                            for node in update:
                                if node not in {'classify', 'retrieve_context', 'decide', 'policy_check', 'human_approval', 'execute_tool', 'respond', 'escalate', 'log'}:
                                    continue
                                step = {'name': node, 'label': node.replace('_', ' ').title(),
                                        'status': 'complete', 'at': time.time()}
                                yield f'event: progress\ndata: {json.dumps(step)}\n\n'
                        result = current_values(g, ticket_id)
                    save_result(ticket_id, result, body, principal)
                yield f'event: complete\ndata: {json.dumps(ticket_response(ticket_id, principal))}\n\n'
            except Exception as exc:
                if execute:
                    database.fail_ticket(ticket_id)
                conversations.record_reply(ticket_id, ticket_response(ticket_id, principal))
                logger.error('Ticket streaming failed', extra={'ticket_id': ticket_id, 'error_type': type(exc).__name__})
                yield f'event: error\ndata: {json.dumps({"ticket_id": ticket_id, "status": "failed", "message": FAILED})}\n\n'
            finally:
                if execute:
                    database.fail_ticket(ticket_id)

        return StreamingResponse(events(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})

    @app.get('/tickets/{ticket_id}')
    def get_ticket(ticket_id: str, principal: Principal = Depends(require_principal)):
        return ticket_response(ticket_id, principal)

    @app.post("/tickets/{ticket_id}/approval")
    def decide_approval(ticket_id: str, body: ApprovalIn, _principal: Principal = Depends(require_role("agent"))):
        with approval_lock(ticket_id):
            info = database.get_ticket(ticket_id)
            if info is None:
                return _approval_error(404, "ticket_not_found", "Ticket not found")
            if info.get("status") != "pending_approval":
                return _approval_error(409, "approval_not_pending", "Ticket is not awaiting approval")

            with ticket_context(ticket_id):
                g = get_graph()
                snap = g.get_state(cfg(ticket_id))
                awaiting_interrupt = bool(
                    snap.next
                    and snap.tasks
                    and snap.tasks[0].interrupts
                )
                if not awaiting_interrupt:
                    return _approval_error(409, "approval_not_pending", "Ticket is not awaiting approval")

                result = g.invoke(Command(resume=body.decision), cfg(ticket_id))
                pending = result["__interrupt__"][0].value if "__interrupt__" in result else None
                values = current_values(g, ticket_id, result)
                if pending:
                    values["approval"] = "pending"
                remember(ticket_id, values)
                customer = Principal(role='customer', email=info['email'], session_id='approval')
                conversations.record_reply(ticket_id, ticket_response(ticket_id, customer), approval=True)
                logger.info("Approval decision recorded", extra={"approval_decision": body.decision})
        return _shape(ticket_id, result, pending)

    @app.get("/agent/approvals")
    def approval_queue(_principal: Principal = Depends(require_role("agent"))):
        items = []
        for info in database.list_tickets(status="pending_approval"):
            values = info["values"]
            decision = values.get("decision", {})
            items.append({"ticket_id": info["ticket_id"], "message": info["message"], "email": info["email"], "created_at": info["created_at"], "decision": decision, "policy_result": values.get("policy_result"), "order": values.get("order")})
        return items

    @app.get("/tickets")
    def list_tickets(principal: Principal = Depends(require_principal)):
        records = database.list_tickets()
        if principal.role == "customer":
            records = [x for x in records if x["email"].lower() == (principal.email or "").lower()]
        return [{"ticket_id": x["ticket_id"], "message": x["message"], "email": x["email"], "status": x["status"], "created_at": x["created_at"]} for x in records]

    @app.get("/analytics")
    def analytics(_principal: Principal = Depends(require_role("agent"))):
        return database.analytics()

    # ---- demo helpers (mock data only) ----
    @app.get("/demo/orders")
    def demo_orders(_principal: Principal = Depends(require_role("agent"))):
        return [
            {
                key: order[key]
                for key in ("order_id", "customer_email", "status", "total", "refunded")
            }
            for order in tools.list_orders()
        ]

    @app.post("/demo/reset")
    def demo_reset(_principal: Principal = Depends(require_role("agent"))):
        if production_mode(APP_ENV):
            raise HTTPException(403, 'Reset is disabled in production')
        if not database.consume_quota(
            "demo_reset_session", 'global', limit=1,
            window_seconds=DEMO_RESET_COOLDOWN_SECONDS,
        ):
            return JSONResponse(status_code=429, content={"error": {
                "code": "reset_rate_limited", "message": "Demo data was recently reset. Please wait a minute before resetting again.",
            }})
        tools.reset()
        return {"ok": True}

    return app


app = create_app()
