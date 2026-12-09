"""PortOne V2 card payment adapter. Only provider lookups establish payment state."""

from __future__ import annotations

import os
from urllib.parse import quote

import requests

BASE = 'https://api.portone.io'


class PortOneError(Exception):
    pass


def settings():
    return {
        'store_id': os.getenv('PORTONE_STORE_ID', '').strip(),
        'channel_key': os.getenv('PORTONE_CHANNEL_KEY', '').strip(),
        'channel_type': os.getenv('PORTONE_CHANNEL_TYPE', '').strip().upper(),
    }


def configured():
    config = settings()
    if not all(config.values()) or not os.getenv('PORTONE_API_SECRET', '').strip():
        return False
    return config['channel_type'] == 'LIVE' or (
        config['channel_type'] == 'TEST' and os.getenv('FLASK_ENV') == 'development'
    )


def live_configured():
    return configured() and settings()['channel_type'] == 'LIVE'


def _request(method, order_id, *, store_id, suffix='', body=None):
    if not configured():
        raise PortOneError('provider_not_configured')
    url = f'{BASE}/payments/{quote(order_id, safe="")}{suffix}'
    try:
        if method == 'GET':
            response = requests.get(url, params={'storeId': store_id}, headers={'Authorization': f"PortOne {os.environ['PORTONE_API_SECRET']}"}, timeout=10)
        else:
            response = requests.post(url, json={'storeId': store_id, **(body or {})}, headers={'Authorization': f"PortOne {os.environ['PORTONE_API_SECRET']}"}, timeout=10)
        if not response.ok:
            raise PortOneError(f'provider_http_{response.status_code}')
        if suffix == '/pre-register':
            return {}
        payload = response.json()
        if not isinstance(payload, dict):
            raise PortOneError('provider_invalid_response')
        return payload
    except (requests.RequestException, ValueError) as exc:
        raise PortOneError('provider_unavailable') from exc


def pre_register(order_id, order):
    _request('POST', order_id, store_id=order['store_id'], suffix='/pre-register', body={'totalAmount': order['krw'], 'currency': 'KRW'})


def fetch(order_id, order):
    return _request('GET', order_id, store_id=order['store_id'])


def matches(order_id, order, payment):
    channel = payment.get('channel') or {}
    return (
        order.get('provider') == 'portone'
        and payment.get('id') == order_id
        and payment.get('storeId') == order.get('store_id')
        and payment.get('version') == 'V2'
        and payment.get('currency') == 'KRW'
        and (payment.get('amount') or {}).get('total') == order.get('krw')
        and channel.get('key') == order.get('channel_key')
        and channel.get('type') == order.get('channel_type')
        and (order.get('channel_type') == 'LIVE' or os.getenv('FLASK_ENV') == 'development')
    )


def cancel(order_id, order):
    result = _request('POST', order_id, store_id=order['store_id'], suffix='/cancel', body={
        'amount': order['krw'], 'currentCancellableAmount': order['krw'],
        'reason': '사용자 환불 요청 (미사용 크레딧)', 'requester': 'CUSTOMER',
    })
    cancellation = result.get('cancellation') or {}
    if cancellation.get('status') == 'SUCCEEDED' and cancellation.get('totalAmount') == order['krw']:
        return 'refunded'
    if cancellation.get('status') == 'FAILED':
        return 'failed'
    return 'pending'
