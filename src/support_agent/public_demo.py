"""Stateless, fixture-only public previews. No graph, tools, tickets or model calls."""
import hashlib
import os
import re
import time
import uuid
from decimal import Decimal, InvalidOperation

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field, field_validator

from . import database
from .auth import bearer, jwt_secret, token_ttl
from .config import REFUND_AUTO_LIMIT, REFUND_WINDOW_DAYS, TICKET_RATE_LIMIT_PER_IP, TICKET_RATE_LIMIT_PER_SESSION, TICKET_RATE_LIMIT_WINDOW_SECONDS
from .seed import DEMO_ORDERS

router = APIRouter(prefix='/public-demo')
AUDIENCE = 'northstar-public-simulation'


def enabled():
    return os.getenv('PUBLIC_CUSTOMER_DEMO', 'false').strip().lower() == 'true'


def require_enabled():
    if not enabled():
        raise HTTPException(404, 'Public simulation is disabled')


def quota(scope, key, limit, window):
    if not database.consume_quota(scope, key, limit=limit, window_seconds=window):
        raise HTTPException(429, 'Too many requests. Please try again shortly.')


def ip_key(request):
    return hashlib.sha256((request.client.host if request.client else 'unknown').encode()).hexdigest()


class Entry(BaseModel):
    customer_email: str = Field(max_length=200)


class Message(BaseModel):
    model_config = {'extra': 'forbid'}
    message: str = Field(min_length=3, max_length=2000)
    context: str | None = Field(default=None, max_length=4096)

    @field_validator('message', mode='before')
    @classmethod
    def trim(cls, value):
        return value.strip() if isinstance(value, str) else value


def guest(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    require_enabled()
    try:
        if credentials is None:
            raise jwt.InvalidTokenError()
        claims = jwt.decode(credentials.credentials, jwt_secret(), algorithms=['HS256'],
                            audience=AUDIENCE, issuer='northstar-public',
                            options={'require': ['sub', 'exp', 'iat', 'email', 'role']})
        if claims['role'] != 'public_demo' or claims['email'] not in {o['customer_email'] for o in DEMO_ORDERS}:
            raise jwt.InvalidTokenError()
        return claims
    except jwt.InvalidTokenError as exc:
        raise HTTPException(401, 'Public demo session expired or invalid. Start again.') from exc


@router.post('/session')
def session(body: Entry, request: Request):
    require_enabled()
    quota('session_ip', ip_key(request), 10, 60)
    email = body.customer_email.strip().lower()
    if email not in {o['customer_email'] for o in DEMO_ORDERS}:
        raise HTTPException(422, 'Choose a synthetic customer')
    if not jwt_secret():
        raise HTTPException(503, 'Demo sessions unavailable')
    now = int(time.time())
    claims = {'sub': uuid.uuid4().hex, 'role': 'public_demo', 'email': email, 'iat': now,
              'exp': now + token_ttl(), 'iss': 'northstar-public', 'aud': AUDIENCE}
    return {'access_token': jwt.encode(claims, jwt_secret(), algorithm='HS256'),
            'role': 'customer', 'mode': 'public_demo', 'email': email, 'expires_in': token_ttl()}


@router.get('/orders')
def orders(claims=Depends(guest)):
    return [{**o, 'refund_requires_approval': Decimal(str(o['total'])) > REFUND_AUTO_LIMIT}
            for o in DEMO_ORDERS if o['customer_email'] == claims['email']]


@router.post('/message')
def message(body: Message, request: Request, claims=Depends(guest)):
    quota('ticket_ip', ip_key(request), TICKET_RATE_LIMIT_PER_IP, TICKET_RATE_LIMIT_WINDOW_SECONDS)
    quota('ticket_session', hashlib.sha256(claims['sub'].encode()).hexdigest(),
          TICKET_RATE_LIMIT_PER_SESSION, TICKET_RATE_LIMIT_WINDOW_SECONDS)
    state = {}
    if body.context:
        try:
            state = jwt.decode(body.context, jwt_secret(), algorithms=['HS256'], audience=AUDIENCE + '-context',
                               issuer='northstar-public', options={'require': ['sub', 'exp']})
            if state['sub'] != claims['sub']:
                raise jwt.InvalidTokenError()
        except jwt.InvalidTokenError as exc:
            raise HTTPException(400, 'Invalid preview context. Start a new conversation.') from exc
    text = body.message.lower()
    ids = re.findall(r'\b[A-Za-z]\d{4,}\b', body.message.upper())
    intent = ('refund' if 'refund' in text else 'address' if 'address' in text else
              'status' if any(w in text for w in ('track', 'status', 'where', 'deliver', 'order')) else None)
    contextual = bool(re.search(r'\b(it|its|that|this|eligible)\b|how much', text))
    intent = intent or ((state.get('pending') or 'status') if ids else
                        state.get('intent') if contextual else None)
    order_id = ids[0] if ids else state.get('order_id')
    order = next((dict(o) for o in DEMO_ORDERS if o['order_id'] == order_id and o['customer_email'] == claims['email']), None)
    amount_match = re.search(r'(?:only|amount)\s+(\S+)|refund\s+([-+]?\d[^\s]*|nan|infinity)\b', text)
    requested_amount = ((amount_match.group(1) or amount_match.group(2)).rstrip('.,')
                        if amount_match else state.get('pending_amount'))
    pending = None
    status = 'resolved'
    reply = 'This simulation supports order tracking, refund eligibility and address previews.'
    if len(set(ids)) > 1:
        reply = 'Please ask about one order at a time.'
    elif order_id and not order:
        status = 'denied'
        reply = 'No order is available to this customer with that ID. Please verify the order ID.'
    elif intent and not order_id:
        status, pending = 'needs_info', intent
        reply = 'Please provide your order ID to continue this preview.'
    elif order and intent == 'status':
        reply = f"Order {order_id} is {order['status']} in this synthetic fixture."
    elif order and intent == 'refund':
        amount = Decimal(str(order['total']))
        if requested_amount is not None:
            try:
                amount = Decimal(requested_amount)
            except InvalidOperation:
                amount = Decimal('NaN')
        if not amount.is_finite() or amount <= 0:
            status, reply = 'denied', 'Enter a positive refund amount with no more than two decimal places.'
        elif amount > Decimal(str(order['total'])):
            status, reply = 'denied', 'That amount exceeds the refundable balance.'
        elif amount != amount.quantize(Decimal('0.01')):
            status, reply = 'denied', 'Enter a positive refund amount with no more than two decimal places.'
        elif order['status'] != 'delivered':
            status, reply = 'denied', 'Refund preview blocked: the order has not been delivered.'
        elif order['days_since_delivery'] > REFUND_WINDOW_DAYS:
            status, reply = 'denied', f'Refund preview blocked: this order is outside the {REFUND_WINDOW_DAYS}-day refund window.'
        elif amount > REFUND_AUTO_LIMIT:
            reply = f'Approval preview: {amount:,.2f} would require a private support agent. No approval request was submitted.'
        else:
            reply = f'Refund preview: {amount:,.2f} would be eligible. No refund was executed and no balance changed.'
    elif order and intent == 'address':
        status = 'resolved' if order['status'] == 'processing' else 'denied'
        reply = ('Address update would be eligible; no address was changed.' if status == 'resolved' else
                 'Address preview blocked: changes are allowed only before shipping.')
    elif not intent:
        status = 'unsupported'
    state = {'sub': claims['sub'], 'order_id': order['order_id'] if order else None,
             'intent': intent, 'pending': pending,
             'pending_amount': requested_amount if pending == 'refund' else None, 'exp': claims['exp'], 'iss': 'northstar-public',
             'aud': AUDIENCE + '-context'}
    return {'status': status, 'reply': reply, 'order': order,
            'context': jwt.encode(state, jwt_secret(), algorithm='HS256'),
            'trace': ['Simulated: interpret request', 'Simulated: verify fixture ownership',
                      'Simulated: eligibility preview', 'No LangGraph, LLM, tools or real approval executed']}
