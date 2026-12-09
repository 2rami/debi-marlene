"""Offline release checks; all writes target a fresh temporary SQLite database."""
import asyncio
import os
import tempfile
import threading
import unittest
from datetime import datetime
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace

from flask import Flask
from run.core import store
from run.cogs.stats import _persist_stats, KST
from run.cogs.chat import _restore_failed_chat
from run.core.bot import _persist_gateway_snapshot
from run.services import credits
from run.services.patchnote_service import PatchNoteChecker
from run.utils.usage_metrics import record
from dashboard.backend.routes.credits import credits_bp
from dashboard.backend.routes.credits_topup import credits_topup_bp, portone
from dashboard.backend.routes.me import me_bp
from run.services.operations import report, gateway_summary


class RelaunchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='relaunch-test-')
        self.env = patch.dict(os.environ, {'STORE_CREATE': '1', 'CREDIT_TOPUP_ENABLED': '0', 'FLASK_ENV': 'production', 'TOSS_SECRET_KEY': '', 'CREDIT_PAYMENT_PROVIDER': 'toss', 'MERCHANT_DISCLOSURE_ENABLED': '0'})
        self.env.start()
        self.store = patch.multiple(store, DB_PATH=os.path.join(self.tmp.name, 'isolated.db'), _local=threading.local(), _schema_ready_pid=None)
        self.store.start()
        self.db = store.client()
        self.app = Flask(__name__)
        self.app.secret_key = 'offline-unit-tests'
        self.app.register_blueprint(credits_bp, url_prefix='/api/credits')
        self.app.register_blueprint(credits_topup_bp, url_prefix='/api/credits/topup')
        self.app.register_blueprint(me_bp, url_prefix='/api/me')
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session['user'] = {'id': 'local-test-user'}

    def tearDown(self):
        conn = getattr(store._local, 'conn', None)
        if conn:
            conn.close()
        self.store.stop()
        self.env.stop()
        self.tmp.cleanup()

    def test_stats_keep_settings_and_count_daily_unique_members(self):
        day = datetime.now(KST).date().isoformat()
        ref = self.db.collection('guilds').document('1')
        ref.set({'chat_enabled': True, 'notification_settings': {'patchNote': {'enabled': True}}})
        _persist_stats({'1': {day: {'u': (2, 'A')}}}, {}, {'1': 7})
        ref.update({'chat_enabled': False})
        _persist_stats({'1': {day: {'u': (3, 'A'), 'v': (1, 'B')}}}, {}, {'1': 7})
        value = ref.get().to_dict()
        self.assertFalse(value['chat_enabled'])
        self.assertTrue(value['notification_settings']['patchNote']['enabled'])
        self.assertEqual(value['stats']['daily'][day]['messages'], 6)
        self.assertEqual(value['stats']['daily'][day]['active_users'], 2)
        self.assertEqual(value['stats']['members']['u']['messages'], 5)

    def test_gateway_snapshot_preserves_settings(self):
        ref = self.db.collection('guilds').document('1')
        ref.set({'chat_enabled': False, 'stats': {'daily': {}}})
        _persist_gateway_snapshot([{'id': '1', 'name': 'test', 'members': 7, 'joined_at': '2026-12-09'}])
        self.assertFalse(ref.get().to_dict()['chat_enabled'])
        self.assertEqual(ref.get().to_dict()['멤버수'], 7)
        self.assertEqual(self.db.collection('operations').document('gateway').get().to_dict()['server_count'], 1)

    def test_failed_chat_restores_credits(self):
        credits.credit('local-test-user', 2, 'test')
        charge = credits.debit('local-test-user', 2, 'chat_message')
        self.assertTrue(charge['ok'])
        asyncio.run(_restore_failed_chat('local-test-user', {'mode': 'paid', 'charged': charge['charged']}))
        self.assertEqual(credits.get_balance('local-test-user')['personal'], 2)

    def test_credit_denials_and_latency_are_aggregates(self):
        self.assertFalse(credits.debit('local-test-user', 2, 'chat_message')['ok'])
        self.assertFalse(credits.debit('another-test-user', 2, 'chat_message')['ok'])
        record('chat', 'success', response=4000)
        doc = self.db.collection('usage_metrics').document(datetime.now(KST).date().isoformat() + '_chat').get().to_dict()
        self.assertEqual(doc['credit_denied'], 2)
        self.assertEqual(doc['success'], 1)
        self.assertEqual(doc['response_sum_ms'], 4000)
        self.assertNotIn('user_id', doc)

    def test_topup_explicit_rollout_and_betting_retired(self):
        with patch.dict(os.environ, {'TOSS_SECRET_KEY': 'live_unused_test_placeholder'}):
            self.assertFalse(self.client.get('/api/credits/topup/packages').json['available'])
            self.assertEqual(self.client.post('/api/credits/topup/checkout', json={'package_id': 'pkg_1k'}).status_code, 503)
        credits.credit('local-test-user', 50, 'fixture_credit')
        before = credits.get_balance('local-test-user')['personal']
        self.assertEqual(self.client.post('/api/credits/gacha', json={'bet': 5}).status_code, 410)
        self.assertEqual(credits.get_balance('local-test-user')['personal'], before)
        credits.debit('local-test-user', before, 'fixture_cleanup')
        with patch.dict(os.environ, {'TOSS_SECRET_KEY': 'test_unused_test_placeholder', 'CREDIT_TOPUP_ENABLED': '1', 'FLASK_ENV': 'production'}):
            self.assertFalse(self.client.get('/api/credits/topup/packages').json['available'])
            self.assertEqual(self.client.post('/api/credits/topup/webhook', json={}).status_code, 503)
        with patch.dict(os.environ, {'TOSS_SECRET_KEY': 'test_unused_test_placeholder', 'CREDIT_TOPUP_ENABLED': '1', 'FLASK_ENV': 'development'}):
            packages = self.client.get('/api/credits/topup/packages').json
            self.assertTrue(packages['available'])
            self.assertEqual([p['krw'] for p in packages['packages']], [1000, 5000])
            one = self.client.post('/api/credits/topup/checkout', json={'package_id': 'pkg_1k'}).json
            two = self.client.post('/api/credits/topup/checkout', json={'package_id': 'pkg_1k'}).json
            self.assertNotEqual(one['orderId'], two['orderId'])
            self.assertEqual(one['amount'], 1000)
            # Only simulate a legitimate successful provider response; no provider requests are sent.
            response = SimpleNamespace(ok=True, json=lambda: {'status': 'DONE', 'orderId': one['orderId'], 'totalAmount': 1000})
            with patch('dashboard.backend.routes.credits_topup.requests.post', return_value=response):
                for _ in range(2):
                    r = self.client.post('/api/credits/topup/confirm', json={'orderId': one['orderId'], 'paymentKey': 'test-payment'})
                    self.assertEqual(r.status_code, 200)
            self.assertEqual(credits.get_balance('local-test-user')['personal'], 100)
            cancel_response = SimpleNamespace(ok=True)
            with patch('dashboard.backend.routes.credits_topup.requests.post', return_value=cancel_response):
                refunded = self.client.post('/api/credits/topup/refund', json={'orderId': one['orderId']})
                self.assertEqual(refunded.status_code, 200)
                self.assertTrue(refunded.json['ok'])
            self.assertEqual(credits.get_balance('local-test-user')['personal'], 0)

    def test_live_checkout_requires_reviewed_merchant_disclosure(self):
        config = {
            'CREDIT_PAYMENT_PROVIDER': 'portone', 'CREDIT_TOPUP_ENABLED': '1',
            'PORTONE_STORE_ID': 'fixture-store', 'PORTONE_CHANNEL_KEY': 'fixture-channel',
            'PORTONE_CHANNEL_TYPE': 'LIVE', 'PORTONE_API_SECRET': 'local-fixture',
            'MERCHANT_BUSINESS_NAME': 'Fixture Merchant', 'MERCHANT_BUSINESS_NUMBER': 'fixture-registration',
            'MERCHANT_REPRESENTATIVE': 'Fixture Owner', 'MERCHANT_BUSINESS_ADDRESS': 'Fixture Address',
            'MERCHANT_BUSINESS_PHONE': 'fixture-contact', 'MERCHANT_SUPPORT_EMAIL': 'help@example.invalid',
            'MERCHANT_COMMERCE_NUMBER': '',
        }
        with patch.dict(os.environ, config):
            unavailable = self.client.get('/api/credits/topup/packages').json
            self.assertFalse(unavailable['available'])
            self.assertIsNone(unavailable['merchant'])
            self.assertEqual(self.client.post('/api/credits/topup/checkout', json={'package_id': 'pkg_1k'}).status_code, 503)
            with patch.dict(os.environ, {'MERCHANT_DISCLOSURE_ENABLED': '1'}):
                available = self.client.get('/api/credits/topup/packages').json
                self.assertTrue(available['available'])
                self.assertEqual(available['merchant']['name'], 'Fixture Merchant')
                self.assertNotIn('local-fixture', str(available))
                with patch.dict(os.environ, {'MERCHANT_BUSINESS_PHONE': ''}):
                    partial = self.client.get('/api/credits/topup/packages').json
                    self.assertFalse(partial['available'])
                    self.assertEqual(partial['merchant']['name'], 'Fixture Merchant')
                    self.assertEqual(partial['merchant']['phone'], '')
                with patch.dict(os.environ, {'MERCHANT_BUSINESS_ADDRESS': ''}):
                    incomplete = self.client.get('/api/credits/topup/packages').json
                    self.assertFalse(incomplete['available'])
                    self.assertIsNone(incomplete['merchant'])

    def test_portone_checkout_confirmation_and_refund(self):
        config = {
            'CREDIT_PAYMENT_PROVIDER': 'portone', 'CREDIT_TOPUP_ENABLED': '1',
            'PORTONE_STORE_ID': 'test-store', 'PORTONE_CHANNEL_KEY': 'test-channel',
            'PORTONE_CHANNEL_TYPE': 'TEST', 'PORTONE_API_SECRET': 'local-fixture',
        }
        with patch.dict(os.environ, config):
            self.assertFalse(self.client.get('/api/credits/topup/packages').json['available'])
            with patch.dict(os.environ, {'FLASK_ENV': 'development'}):
                packages = self.client.get('/api/credits/topup/packages').json
                self.assertTrue(packages['available'])
                self.assertEqual(packages['provider'], 'portone')
                with patch.object(portone.requests, 'post', return_value=SimpleNamespace(ok=True)) as pre_register:
                    checkout = self.client.post('/api/credits/topup/checkout', json={'package_id': 'pkg_1k'})
                self.assertEqual(checkout.status_code, 200)
                order = checkout.json
                self.assertEqual(order['amount'], 1000)
                self.assertEqual(order['channelKey'], 'test-channel')
                self.assertEqual(pre_register.call_args.kwargs['json']['totalAmount'], 1000)
                order_id = order['orderId']
                payment = {'id': order_id, 'storeId': 'test-store', 'version': 'V2',
                           'currency': 'KRW', 'amount': {'total': 1000},
                           'channel': {'key': 'test-channel', 'type': 'TEST'}, 'status': 'PAID'}
                event = {'type': 'Transaction.Paid', 'data': {'paymentId': order_id}}
                with patch.object(portone.requests, 'get', return_value=SimpleNamespace(ok=True, json=lambda: payment)):
                    for _ in range(2):
                        result = self.client.post('/api/credits/topup/confirm', json={'orderId': order_id})
                        self.assertEqual(result.status_code, 200)
                        self.assertTrue(result.json['success'])
                    self.assertEqual(self.client.post('/api/credits/topup/portone/webhook', json=event).status_code, 200)
                    self.assertEqual(credits.get_balance('local-test-user')['personal'], 100)
                    cancel = SimpleNamespace(ok=True, json=lambda: {'cancellation': {'status': 'SUCCEEDED', 'totalAmount': 1000}})
                    with patch.object(portone.requests, 'post', return_value=cancel):
                        refunded = self.client.post('/api/credits/topup/refund', json={'orderId': order_id})
                    self.assertTrue(refunded.json['ok'])
                self.assertEqual(credits.get_topup_order(order_id)['status'], 'refunded')
                self.assertEqual(credits.get_balance('local-test-user')['personal'], 0)

    def test_portone_failed_checkout_does_not_credit(self):
        config = {
            'CREDIT_PAYMENT_PROVIDER': 'portone', 'CREDIT_TOPUP_ENABLED': '1',
            'PORTONE_STORE_ID': 'test-store', 'PORTONE_CHANNEL_KEY': 'test-channel',
            'PORTONE_CHANNEL_TYPE': 'TEST', 'PORTONE_API_SECRET': 'local-fixture', 'FLASK_ENV': 'development',
        }
        with patch.dict(os.environ, config):
            with patch.object(portone, 'pre_register'):
                order_ids = [self.client.post('/api/credits/topup/checkout', json={'package_id': 'pkg_1k'}).json['orderId'] for _ in range(2)]
            def failed_payment(order_id, order):
                return {'id': order_id, 'storeId': 'test-store', 'version': 'V2',
                        'currency': 'KRW', 'amount': {'total': 1000},
                        'channel': {'key': 'test-channel', 'type': 'TEST'}, 'status': 'FAILED'}
            with patch.object(portone, 'fetch', side_effect=failed_payment):
                result = self.client.post('/api/credits/topup/confirm', json={'orderId': order_ids[0]})
                self.assertEqual(result.status_code, 409)
                event = {'type': 'Transaction.Failed', 'data': {'paymentId': order_ids[1]}}
                self.assertEqual(self.client.post('/api/credits/topup/portone/webhook', json=event).status_code, 200)
            for order_id in order_ids:
                self.assertEqual(credits.get_topup_order(order_id)['status'], 'payment_failed')
            self.assertEqual(credits.get_balance('local-test-user')['personal'], 0)

    def test_portone_refund_waits_for_confirmed_cancellation(self):
        config = {
            'CREDIT_PAYMENT_PROVIDER': 'portone', 'CREDIT_TOPUP_ENABLED': '1',
            'PORTONE_STORE_ID': 'test-store', 'PORTONE_CHANNEL_KEY': 'test-channel',
            'PORTONE_CHANNEL_TYPE': 'TEST', 'PORTONE_API_SECRET': 'local-fixture', 'FLASK_ENV': 'development',
        }
        with patch.dict(os.environ, config):
            with patch.object(portone, 'pre_register'):
                order_id = self.client.post('/api/credits/topup/checkout', json={'package_id': 'pkg_1k'}).json['orderId']
            payment = {'id': order_id, 'storeId': 'test-store', 'version': 'V2',
                       'currency': 'KRW', 'amount': {'total': 1000},
                       'channel': {'key': 'test-channel', 'type': 'TEST'}, 'status': 'PAID'}
            with patch.object(portone, 'fetch', return_value=payment):
                self.assertEqual(self.client.post('/api/credits/topup/confirm', json={'orderId': order_id}).status_code, 200)
                with patch.object(portone, 'cancel', side_effect=portone.PortOneError('provider_unavailable')) as cancel:
                    for _ in range(2):
                        result = self.client.post('/api/credits/topup/refund', json={'orderId': order_id})
                        self.assertEqual(result.status_code, 202)
                cancel.assert_called_once()
            self.assertEqual(credits.get_topup_order(order_id)['status'], 'refund_pending')
            self.assertEqual(credits.get_balance('local-test-user')['personal'], 0)
            with patch.object(portone, 'fetch', return_value={**payment, 'status': 'CANCELLED'}):
                event = {'type': 'Transaction.Cancelled', 'data': {'paymentId': order_id}}
                for _ in range(2):
                    self.assertEqual(self.client.post('/api/credits/topup/portone/webhook', json=event).status_code, 200)
            self.assertEqual(credits.get_topup_order(order_id)['status'], 'refunded')
            self.assertEqual(credits.get_balance('local-test-user')['personal'], 0)

    def test_operations_report_owner_only_and_aggregated(self):
        now = datetime.now(KST)
        ts = now.isoformat()
        self.db.collection('operations').document('gateway').set({'server_count': 3, 'member_count': 42, 'updated_at': ts})
        for n in range(2):
            self.db.collection('command_logs').document(str(n)).set({'timestamp': ts, 'command_name': '대화', 'user_id': 'private-id', 'guild_id': 'private-guild', 'args': {'text': 'private text'}})
            self.db.collection('churn_feedback').document(str(n)).set({'timestamp': ts, 'guild_id': 'private-guild', 'reasons': ['not_working']})
        self.db.collection('topup_orders').document('paid').set({'created_at': ts, 'completed_at': ts, 'status': 'completed', 'krw': 1000, 'payment_key': 'private-payment'})
        record('voice', 'success', first_audio=800)
        with patch.dict(os.environ, {'OWNER_ID': 'another-user'}):
            self.assertEqual(self.client.get('/api/me/operations').status_code, 403)
        with patch.dict(os.environ, {'OWNER_ID': 'local-test-user'}):
            response = self.client.get('/api/me/operations?days=7')
            self.assertEqual(response.status_code, 200)
            data = response.json
            self.assertEqual(data['activity'], {'commands': 2, 'users': 1, 'guilds': 1})
            self.assertEqual(data['churn']['answered_guilds'], 1)
            self.assertEqual(data['churn']['reasons'], [{'name': 'not_working', 'count': 1}])
            self.assertEqual(data['payments']['completed_krw'], 1000)
            self.assertEqual(data['reliability'][0]['timings'][0]['mean_ms'], 800)
            self.assertNotIn('private-', response.get_data(as_text=True))
            self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
        with self.client.session_transaction() as session:
            session.clear()
        self.assertEqual(self.client.get('/api/me/operations').status_code, 401)
        self.assertEqual(gateway_summary(now)['server_count'], 3)

    def test_patchnote_one_delivery_per_channel_and_post(self):
        ref = self.db.collection('guilds').document('1')
        ref.set({'notification_settings': {'patchNote': {'enabled': True}}})
        channel = SimpleNamespace(guild=SimpleNamespace(id=1, name='Local Test'), id=2, name='test', send=AsyncMock())
        checker = PatchNoteChecker(None)
        post = {'id': '3', 'title': 'Test', 'description': 'Test update', 'url': 'https://example.invalid/3'}
        async def run():
            self.assertTrue(await checker.send_notification(channel, post))
            self.assertTrue(await checker.send_notification(channel, post))
        asyncio.run(run())
        self.assertEqual(channel.send.await_count, 1)
        self.assertTrue(ref.get().to_dict()['notification_settings']['patchNote']['enabled'])


if __name__ == '__main__':
    unittest.main()
