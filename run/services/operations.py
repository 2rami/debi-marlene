"""Aggregate product and reliability metrics for the owner dashboard."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from run.core import store

KST = timezone(timedelta(hours=9))


def _timestamp(value):
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(value)
        return dt.replace(tzinfo=KST) if dt.tzinfo is None else dt.astimezone(KST)
    except (TypeError, ValueError):
        return None


def _gateway(conn, now):
    raw = store.get_raw(conn, 'operations', 'gateway')
    if not raw:
        return None
    row = store.decode(raw)
    updated = _timestamp(row.get('updated_at'))
    if updated is None:
        return None
    return {
        'server_count': int(row['server_count']),
        'member_count': int(row['member_count']),
        'updated_at': updated.isoformat(),
        'stale': now - updated > timedelta(minutes=90),
    }


def gateway_summary(now=None):
    with store.read_txn() as conn:
        return _gateway(conn, now or datetime.now(KST))


def _rows(conn, col):
    for key, raw in conn.execute('SELECT id, data FROM docs WHERE col=?', (col,)):
        yield key, store.decode(raw)


def report(days=30, now=None):
    now = now or datetime.now(KST)
    today = now.astimezone(KST).date()
    start = today - timedelta(days=days - 1)
    daily = {(start + timedelta(days=i)).isoformat(): {'commands': 0, 'users': set(), 'guilds': set()} for i in range(days)}
    users, guilds, spenders = set(), set(), set()
    commands, spend, reasons = Counter(), Counter(), Counter()
    feedback, answered, latest = 0, set(), {}
    credit_denials = 0
    metrics = defaultdict(Counter)
    orders = Counter()
    revenue = 0

    def in_range(value):
        dt = _timestamp(value)
        return dt is not None and start <= dt.date() <= today and dt <= now

    with store.read_txn() as conn:
        gateway = _gateway(conn, now)
        for _, data in _rows(conn, 'command_logs'):
            ts = _timestamp(data.get('timestamp'))
            if ts is None or not in_range(ts):
                continue
            day = daily[ts.date().isoformat()]
            day['commands'] += 1
            commands[data.get('command_name') or '기타'] += 1
            if user := data.get('user_id'):
                users.add(user)
                day['users'].add(user)
            if guild := data.get('guild_id'):
                guilds.add(guild)
                day['guilds'].add(guild)
        for _, data in _rows(conn, 'credit_ledger'):
            if data.get('type') != 'debit' or not in_range(data.get('ts')):
                continue
            reason = data.get('reason', '')
            feature = '대화' if reason.startswith('chat') else 'TTS' if reason.startswith('tts') else '기타'
            spend[feature] += abs(int(data.get('amount', 0)))
            if uid := data.get('user_id'):
                spenders.add(uid)
        wallets = {uid: data for uid, data in _rows(conn, 'credits')}
        low_balances = sum(int(wallets.get(uid, {}).get('balance', 0)) < 10 for uid in spenders)
        for _, data in _rows(conn, 'churn_feedback'):
            if not in_range(data.get('timestamp')):
                continue
            feedback += 1
            gid = data.get('guild_id')
            if not gid or not data.get('reasons'):
                continue
            answered.add(gid)
            previous = latest.get(gid)
            if previous is None or _timestamp(data.get('timestamp')) > _timestamp(previous.get('timestamp')):
                latest[gid] = data
        for data in latest.values():
            reasons.update(set(data.get('reasons', [])))
        for doc_id, data in _rows(conn, 'usage_metrics'):
            if '_' not in doc_id:
                continue
            day, feature = doc_id.split('_', 1)
            if start.isoformat() <= day <= today.isoformat():
                metrics[feature].update({key: val for key, val in data.items() if isinstance(val, int)})
                credit_denials += int(data.get('credit_denied', 0))
        for _, data in _rows(conn, 'topup_orders'):
            status = data.get('status') or 'unknown'
            if in_range(data.get('created_at')):
                orders[status] += 1
            if status == 'completed' and not data.get('paid_unapplied') and in_range(data.get('completed_at')):
                revenue += int(data.get('krw', 0))

    reliability = []
    for feature, counts in sorted(metrics.items()):
        timings = []
        for key, value in sorted(counts.items()):
            if key.endswith('_samples') and value:
                name = key[:-8]
                timings.append({'stage': name, 'samples': value, 'mean_ms': round(counts[name + '_sum_ms'] / value)})
        reliability.append({'feature': feature, 'success': counts['success'], 'failure': counts['failure'] + counts['asr_failure'],
                            'pass': counts['pass'], 'credit_denied': counts['credit_denied'], 'timings': timings})
    return {
        'days': days, 'start': start.isoformat(), 'end': today.isoformat(), 'gateway': gateway,
        'activity': {'commands': sum(commands.values()), 'users': len(users), 'guilds': len(guilds)},
        'daily': [{'date': day, 'commands': value['commands'], 'users': len(value['users']), 'guilds': len(value['guilds'])} for day, value in daily.items()],
        'commands': [{'name': name, 'count': count} for name, count in commands.most_common()],
        'credits': {'spenders': len(spenders), 'spent': sum(spend.values()), 'low_balances': low_balances,
                    'denied': credit_denials, 'by_feature': [{'name': name, 'count': count} for name, count in spend.most_common()]},
        'churn': {'sent': feedback, 'answered_guilds': len(answered), 'reasons': [{'name': name, 'count': count} for name, count in reasons.most_common()]},
        'payments': {'orders': [{'name': status, 'count': count} for status, count in orders.most_common()], 'completed_krw': revenue},
        'reliability': reliability,
    }
