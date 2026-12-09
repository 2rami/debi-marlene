"""Card top-up routes for PortOne V2 and existing Toss orders.

Only provider-verified payment state and transactional ledger changes establish credit balances.
"""

from __future__ import annotations

import base64
import logging
import os
import sys
from uuid import uuid4
from functools import wraps

import requests
from flask import Blueprint, jsonify, request, session

# run.services.credits 임포트를 위해 프로젝트 루트 sys.path 보장.
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from run.services import credits as credits_service  # noqa: E402
from . import portone_payments as portone

logger = logging.getLogger(__name__)
credits_topup_bp = Blueprint('credits_topup', __name__)

TOSS_API_URL = 'https://api.tosspayments.com/v1'

# 충전 패키지 — 점증 보너스형. krw = 결제 금액, credits = 지급 크레딧.
# 이 정의가 금액·크레딧의 단일 진실. checkout/confirm 모두 여기서만 읽는다.
TOPUP_PACKAGES = {
    'pkg_1k':  {'krw': 1000,  'credits': 100,  'label': '100 크레딧',          'bonus': 0},
    'pkg_5k':  {'krw': 5000,  'credits': 600,  'label': '600 크레딧 (+20%)',   'bonus': 20},
}


def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if 'user' not in session:
            return jsonify({'error': 'Unauthorized'}), 401
        return f(*args, **kwargs)
    return wrapper


def _toss_auth_header() -> dict:
    """Toss Basic 인증 헤더. 시크릿은 요청 시점에만 읽고 로그에 남기지 않는다."""
    secret = os.getenv('TOSS_SECRET_KEY')
    if not secret:
        raise RuntimeError('TOSS_SECRET_KEY not configured')
    encoded = base64.b64encode(f'{secret}:'.encode()).decode()
    return {'Authorization': f'Basic {encoded}'}


def _toss_get_payment(payment_key: str) -> dict | None:
    """paymentKey 로 결제 조회. webhook 진위 확인용."""
    try:
        resp = requests.get(
            f'{TOSS_API_URL}/payments/{payment_key}',
            headers=_toss_auth_header(),
            timeout=10,
        )
        if resp.ok:
            return resp.json()
        logger.error('Toss payment lookup failed: %s', resp.status_code)
    except (requests.RequestException, RuntimeError) as e:
        logger.error('Toss payment lookup error: %s', e)
    return None


def payment_provider() -> str:
    return os.getenv("CREDIT_PAYMENT_PROVIDER", "portone").lower()


def provider_configured(provider=None) -> bool:
    provider = provider or payment_provider()
    if provider == "portone":
        return portone.configured()
    if provider != "toss":
        return False
    secret = os.getenv('TOSS_SECRET_KEY', '')
    return secret.startswith('live_') or (
        os.getenv('FLASK_ENV') == 'development' and secret.startswith('test_')
    )


def merchant_info() -> dict | None:
    # A separate explicit switch prevents accidental publication of unreviewed seller details.
    if os.getenv('MERCHANT_DISCLOSURE_ENABLED') != '1':
        return None
    fields = {
        'name': 'MERCHANT_BUSINESS_NAME',
        'registration': 'MERCHANT_BUSINESS_NUMBER',
        'representative': 'MERCHANT_REPRESENTATIVE',
        'address': 'MERCHANT_BUSINESS_ADDRESS',
        'phone': 'MERCHANT_BUSINESS_PHONE',
    }
    info = {key: os.getenv(env, '').strip() for key, env in fields.items()}
    if not all(info[key] for key in ('name', 'registration', 'representative', 'address')):
        return None
    contact = os.getenv('MERCHANT_SUPPORT_EMAIL', '').strip()
    commerce = os.getenv('MERCHANT_COMMERCE_NUMBER', '').strip()
    return {**info, 'email': contact, 'commerce': commerce}


def merchant_disclosure_ready() -> bool:
    info = merchant_info()
    return info is not None and bool(info['phone'])


def _topup_live_ready() -> bool:
    if os.getenv('CREDIT_TOPUP_ENABLED') != '1' or not provider_configured():
        return False
    if provider_live_configured():
        return merchant_disclosure_ready()
    return os.getenv('FLASK_ENV') == 'development'


def provider_live_configured() -> bool:
    return portone.live_configured() if payment_provider() == 'portone' else (
        payment_provider() == 'toss' and os.getenv('TOSS_SECRET_KEY', '').startswith('live_')
    )


@credits_topup_bp.route('/packages', methods=['GET'])
def packages():
    """충전 패키지 목록 (비로그인도 조회 가능 — 가격 안내용)."""
    return jsonify({
        'available': _topup_live_ready(),
        'provider': payment_provider(),
        'merchant': merchant_info(),
        'packages': [
            {'id': pid, 'krw': p['krw'], 'credits': p['credits'],
             'label': p['label'], 'bonus': p['bonus']}
            for pid, p in TOPUP_PACKAGES.items()
        ]
    })


@credits_topup_bp.route('/checkout', methods=['POST'])
@login_required
def checkout():
    """주문 생성. orderId 발급 + 저장소 pending 저장. 금액은 서버가 결정."""
    if not _topup_live_ready():
        return jsonify({'error': '크레딧 충전은 정식 오픈 준비 중입니다. 곧 만나요!'}), 503
    user = session['user']
    body = request.get_json(silent=True) or {}
    pkg_id = body.get('package_id')
    pkg = TOPUP_PACKAGES.get(pkg_id)
    if not pkg:
        return jsonify({'error': 'invalid_package'}), 400

    user_id = str(user['id'])
    order_id = f'topup_{uuid4().hex}'

    provider = payment_provider()
    details = portone.settings() if provider == 'portone' else {}
    res = credits_service.create_topup_order(
        user_id, order_id, pkg_id, pkg['krw'], pkg['credits'], provider=provider, payment_details=details)
    if not res.get('ok'):
        logger.error('create_topup_order failed: %s', res.get('reason'))
        return jsonify({'error': 'order_create_failed'}), 503

    result = {'orderId': order_id, 'amount': pkg['krw'],
              'orderName': f"데비마를렌 {pkg['credits']} 크레딧", 'provider': provider}
    if provider == 'portone':
        try:
            portone.pre_register(order_id, {'krw': pkg['krw'], **details})
        except portone.PortOneError as exc:
            logger.warning('PortOne pre-register failed: %s', exc)
            credits_service.mark_topup_canceled(order_id, 'checkout_failed')
            return jsonify({'error': '결제창을 열지 못했어요. 잠시 후 다시 시도해 주세요.'}), 503
        result.update({'storeId': details['store_id'], 'channelKey': details['channel_key']})
    else:
        result['customerKey'] = f'ckey_{user_id}'
    return jsonify(result)


def _apply_verified_topup(order_id, payment_key):
    res = credits_service.apply_topup(order_id, payment_key=payment_key)
    if not res.get('ok'):
        logger.error('Payment credited unsuccessfully: order=%s', order_id)
        credits_service.mark_topup_apply_failed(order_id, payment_key)
        return jsonify({'error': 'credit_apply_failed', 'message': '결제 확인 후 적립을 다시 시도합니다.'}), 500
    return jsonify({'success': True, 'credits': res.get('credits'), 'balance': res.get('balance'), 'already': res.get('already', False)}), 200


def _confirm_portone(order_id, order):
    try:
        payment = portone.fetch(order_id, order)
    except portone.PortOneError as exc:
        logger.warning('PortOne payment lookup failed: %s', exc)
        return jsonify({'error': 'payment_lookup_failed'}), 502
    if not portone.matches(order_id, order, payment):
        return jsonify({'error': 'payment_verification_failed'}), 400
    status = payment.get('status')
    if status != 'PAID':
        if status == 'FAILED':
            credits_service.mark_topup_canceled(order_id, 'payment_failed')
        elif status == 'CANCELLED':
            credits_service.mark_topup_canceled(order_id)
        return jsonify({'error': 'payment_not_completed'}), 409
    return _apply_verified_topup(order_id, order_id)


@credits_topup_bp.route('/confirm', methods=['POST'])
@login_required
def confirm():
    """결제 승인. 클라가 보낸 amount 는 무시하고 서버가 orderId 로 금액을 결정."""
    user = session['user']
    body = request.get_json(silent=True) or {}
    payment_key = body.get('paymentKey')
    order_id = body.get('orderId')
    if not isinstance(order_id, str) or not order_id:
        return jsonify({'error': 'missing_fields'}), 400

    order = credits_service.get_topup_order(order_id)
    if not order:
        return jsonify({'error': 'order_not_found'}), 404
    if str(order.get('user_id')) != str(user['id']):
        return jsonify({'error': 'forbidden'}), 403

    provider = order.get('provider', 'toss')
    if not provider_configured(provider):
        return jsonify({'error': 'payment_provider_unavailable'}), 503

    # 이미 적립된 주문 — 멱등 응답 (재적립 없음).
    if order.get('status') == 'completed':
        return jsonify({'success': True, 'already': True,
                        'credits': order.get('credits')}), 200
    if order.get('status') != 'pending':
        return jsonify({'error': f"order_{order.get('status')}"}), 409

    if provider == 'portone':
        return _confirm_portone(order_id, order)
    if not payment_key:
        return jsonify({'error': 'missing_fields'}), 400

    # 서버가 결정한 금액만 사용 (클라이언트 amount 무시).
    amount = int(order['krw'])

    try:
        resp = requests.post(
            f'{TOSS_API_URL}/payments/confirm',
            headers={**_toss_auth_header(), 'Content-Type': 'application/json'},
            json={'paymentKey': payment_key, 'orderId': order_id, 'amount': amount},
            timeout=10,
        )
    except RuntimeError:
        logger.error('TOSS_SECRET_KEY missing on confirm')
        return jsonify({'error': 'config_error'}), 500
    except requests.RequestException as e:
        logger.error('Toss confirm request failed: %s', e)
        return jsonify({'error': 'payment_request_failed'}), 502

    if not resp.ok:
        err = resp.json() if resp.content else {}
        logger.error('Toss confirm failed: %s %s', err.get('code'), err.get('message'))
        return jsonify({'error': err.get('message', 'payment_failed'),
                        'code': err.get('code')}), 400

    approved = resp.json()
    if (approved.get('status') != 'DONE' or approved.get('orderId') != order_id
            or approved.get('totalAmount') != amount):
        logger.error('Toss approval result did not match the order: %s', order_id)
        return jsonify({'error': 'payment_verification_failed'}), 502

    return _apply_verified_topup(order_id, payment_key)


@credits_topup_bp.route('/webhook', methods=['POST'])
def webhook():
    """Toss PAYMENT_STATUS_CHANGED. 서명이 없으므로 paymentKey 재조회로 검증."""
    if not provider_configured('toss'):
        return jsonify({'status': 'unavailable'}), 503
    data = request.get_json(silent=True) or {}
    event_type = data.get('eventType')
    if event_type != 'PAYMENT_STATUS_CHANGED':
        return jsonify({'status': 'ignored'}), 200

    payment = data.get('data', {})
    order_id = payment.get('orderId')
    payment_key = payment.get('paymentKey')
    if not order_id or not payment_key:
        return jsonify({'status': 'ignored'}), 200

    # 우리 주문이 아니면 무시.
    order = credits_service.get_topup_order(order_id)
    if not order or order.get('provider', 'toss') != 'toss':
        return jsonify({'status': 'unknown_order'}), 200

    # webhook payload 를 신뢰하지 않고 Toss 에 실제 상태를 재조회.
    verified = _toss_get_payment(payment_key)
    if not verified or verified.get('orderId') != order_id or verified.get('totalAmount') != order.get('krw'):
        logger.warning('webhook verify mismatch: order=%s', order_id)
        return jsonify({'status': 'verify_failed'}), 200

    status = verified.get('status')
    if status == 'DONE':
        res = credits_service.apply_topup(order_id, payment_key=payment_key)
        logger.info('webhook topup applied: order=%s ok=%s already=%s',
                    order_id, res.get('ok'), res.get('already'))
    elif status in ('CANCELED', 'PARTIAL_CANCELED'):
        credits_service.mark_topup_canceled(order_id, status.lower())

    return jsonify({'status': 'success'}), 200


@credits_topup_bp.route('/portone/webhook', methods=['POST'])
def portone_webhook():
    if not provider_configured('portone'):
        return jsonify({'status': 'unavailable'}), 503
    data = request.get_json(silent=True) or {}
    event = data.get('data') if isinstance(data, dict) else None
    if not isinstance(event, dict):
        return jsonify({'status': 'ignored'}), 200
    order_id = event.get('paymentId')
    if not isinstance(order_id, str):
        return jsonify({'status': 'ignored'}), 200
    order = credits_service.get_topup_order(order_id)
    if not order or order.get('provider') != 'portone':
        return jsonify({'status': 'ignored'}), 200
    try:
        payment = portone.fetch(order_id, order)
    except portone.PortOneError:
        return jsonify({'status': 'retry'}), 503
    if not portone.matches(order_id, order, payment):
        return jsonify({'status': 'verification_failed'}), 400
    if payment.get('status') == 'PAID' and order.get('status') == 'pending':
        return _apply_verified_topup(order_id, order_id)
    if payment.get('status') == 'FAILED' and order.get('status') == 'pending':
        credits_service.mark_topup_canceled(order_id, 'payment_failed')
    if payment.get('status') in ('CANCELLED', 'PARTIAL_CANCELLED'):
        if order.get('status') == 'refund_pending' and payment.get('status') == 'CANCELLED':
            credits_service.finish_reserved_refund(order_id, 'refunded')
        elif order.get('status') == 'pending':
            credits_service.mark_topup_canceled(order_id)
        elif order.get('status') == 'completed':
            logger.error('Provider-side cancellation requires reconciliation: order=%s', order_id)
            credits_service.mark_topup_refund_review(order_id)
    return jsonify({'status': 'success'}), 200


def _refund_portone(order_id, order):
    if not provider_configured('portone'):
        return jsonify({'ok': False, 'reason': 'payment_provider_unavailable'}), 503
    try:
        payment = portone.fetch(order_id, order)
    except portone.PortOneError:
        return jsonify({'ok': False, 'reason': 'payment_lookup_failed'}), 502
    if not portone.matches(order_id, order, payment):
        return jsonify({'ok': False, 'reason': 'payment_verification_failed'}), 400
    if order.get('status') == 'refund_pending':
        if payment.get('status') == 'CANCELLED':
            return jsonify(credits_service.finish_reserved_refund(order_id, 'refunded'))
        return jsonify({'ok': False, 'reason': 'refund_pending'}), 202
    if payment.get('status') != 'PAID':
        return jsonify({'ok': False, 'reason': 'not_refundable_status'}), 200
    reserved = credits_service.refund_topup(order_id, reserve=True)
    if not reserved.get('ok'):
        return jsonify(reserved), 200
    try:
        outcome = portone.cancel(order_id, order)
    except portone.PortOneError:
        outcome = 'pending'
    if outcome == 'pending':
        return jsonify({'ok': False, 'reason': 'refund_pending'}), 202
    result = credits_service.finish_reserved_refund(order_id, outcome)
    if outcome == 'failed':
        return jsonify({'ok': False, 'reason': 'cancel_failed'}), 400
    if not result.get('ok'):
        return jsonify({'ok': False, 'reason': 'refund_pending'}), 202
    return jsonify({'ok': True, 'refunded_credits': reserved['refund_credits'], 'balance': reserved['balance'], 'krw': reserved['krw']})


@credits_topup_bp.route('/refund', methods=['POST'])
@login_required
def refund():
    """미사용분 환불. 크레딧 차감 → Toss 취소 → 실패 시 크레딧 복구."""
    user = session['user']
    body = request.get_json(silent=True) or {}
    order_id = body.get('orderId')
    if not order_id:
        return jsonify({'error': 'missing_orderId'}), 400

    order = credits_service.get_topup_order(order_id)
    if not order:
        return jsonify({'error': 'order_not_found'}), 404
    if str(order.get('user_id')) != str(user['id']):
        return jsonify({'error': 'forbidden'}), 403

    if order.get('provider', 'toss') == 'portone':
        return _refund_portone(order_id, order)

    # 1) 크레딧 차감 + 상태 refunded (트랜잭션). 미사용분 아니면 ok:false.
    res = credits_service.refund_topup(order_id)
    if not res.get('ok'):
        # 정책 위반(사용함/기간만료 등)은 200 + ok:false 로 클라가 안내.
        return jsonify(res), 200

    payment_key = res.get('payment_key')
    refund_credits = int(res.get('refund_credits', 0))
    user_id = str(user['id'])

    # 2) Toss 결제 취소.
    if payment_key:
        try:
            cancel_resp = requests.post(
                f'{TOSS_API_URL}/payments/{payment_key}/cancel',
                headers={**_toss_auth_header(), 'Content-Type': 'application/json'},
                json={'cancelReason': '사용자 환불 요청 (미사용 크레딧)'},
                timeout=10,
            )
        except (requests.RequestException, RuntimeError) as e:
            # Toss 취소 호출 자체 실패 → 크레딧 복구 (보상).
            logger.error('Toss cancel request failed: %s — reverting credits', e)
            credits_service.revert_refund(order_id, user_id, refund_credits)
            return jsonify({'ok': False, 'reason': 'cancel_request_failed'}), 502

        if not cancel_resp.ok:
            err = cancel_resp.json() if cancel_resp.content else {}
            logger.error('Toss cancel failed: %s — reverting credits', err.get('message'))
            credits_service.revert_refund(order_id, user_id, refund_credits)
            return jsonify({'ok': False, 'reason': 'cancel_failed',
                            'message': err.get('message')}), 400

    return jsonify({'ok': True, 'refunded_credits': refund_credits,
                    'balance': res.get('balance'), 'krw': res.get('krw')}), 200
