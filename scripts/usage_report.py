#!/usr/bin/env python3
"""Read-only operations report: counts and latency aggregates, no message text."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path)
    parser.add_argument('--days', type=int, default=30)
    args = parser.parse_args()
    if args.days <= 0:
        parser.error('--days must be positive')
    kst = timezone(timedelta(hours=9))
    cutoff = datetime.now(kst) - timedelta(days=args.days)
    db = sqlite3.connect(args.database.resolve().as_uri() + '?mode=ro', uri=True)
    row = db.execute("SELECT data FROM docs WHERE col='operations' AND id='gateway'").fetchone()
    if row:
        print('Gateway:', json.loads(row[0]))
    commands = Counter()
    active_users, active_guilds = set(), set()
    for raw, in db.execute("SELECT data FROM docs WHERE col='command_logs'"):
        entry = json.loads(raw)
        try:
            stamp = datetime.fromisoformat(entry['timestamp'])
        except (KeyError, ValueError):
            continue
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=kst)
        if stamp < cutoff:
            continue
        commands[entry['command_name']] += 1
        if entry.get('user_id'):
            active_users.add(entry['user_id'])
        if entry.get('guild_id'):
            active_guilds.add(entry['guild_id'])
    print(f'{args.days} days: {sum(commands.values())} commands, {len(active_users)} users, {len(active_guilds)} guilds')
    print('Commands:', commands.most_common())
    metrics = defaultdict(Counter)
    for doc_id, raw in db.execute("SELECT id,data FROM docs WHERE col='usage_metrics'"):
        day, feature = doc_id.split('_', 1)
        if day >= cutoff.date().isoformat():
            metrics[feature].update(json.loads(raw))
    for feature, counts in sorted(metrics.items()):
        print(feature, {k: v for k, v in counts.items() if not k.endswith(('_sum_ms', '_samples'))})
        for key in counts:
            if key.endswith('_samples') and counts[key]:
                name = key.removesuffix('_samples')
                print(f'  {name}: mean {counts[name + "_sum_ms"] / counts[key]:.0f} ms ({counts[key]} samples)')


if __name__ == '__main__':
    main()
