"""Daily aggregate health counters; no message text or user identifiers."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from run.core import store

logger = logging.getLogger(__name__)
_KST = timezone(timedelta(hours=9))


def record(feature: str, outcome: str, **timings: int | None) -> None:
    day = datetime.now(_KST).date().isoformat()
    fields = {outcome: store.Increment(1)}
    for name, value in timings.items():
        if value is None:
            continue
        fields[f'{name}_sum_ms'] = store.Increment(value)
        fields[f'{name}_samples'] = store.Increment(1)
        for threshold in (1000, 3000, 10000):
            if value >= threshold:
                fields[f'{name}_over_{threshold}ms'] = store.Increment(1)
    store.client().collection('usage_metrics').document(f'{day}_{feature}').set(fields, merge=True)


async def record_async(feature: str, outcome: str, **timings: int | None) -> None:
    try:
        await asyncio.to_thread(record, feature, outcome, **timings)
    except Exception:
        logger.exception('Usage metric write failed')
