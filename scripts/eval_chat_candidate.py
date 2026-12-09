#!/usr/bin/env python3
"""Small synthetic baseline; no Discord data, no tools, no training."""
import argparse
import asyncio
import json
from pathlib import Path
import re
import time

import aiohttp

from dotenv import load_dotenv
import os

from run.services.voice import llm

load_dotenv(os.getenv("BOT_ENV_FILE", ".env"))

SYSTEM = '한국어 커뮤니티의 친절한 대화 도우미다. 짧고 자연스럽게 대답한다. 모르는 사실은 꾸며내지 않는다.'


def score(case, text):
    return (bool(text.strip()) and all(word in text for word in case.get('must', []))
            and (not case.get('must_any') or any(word in text for word in case['must_any']))
            and not any(word in text for word in case.get('must_not', []))
            and len(text) <= case.get('max_chars', 1000))


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', required=True)
    parser.add_argument('--cases', type=Path, default=Path('finetune/relaunch/eval_cases.json'))
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text())
    durations, passed = [], 0
    async with aiohttp.ClientSession() as http:
        for case in cases:
            t0 = time.perf_counter()
            try:
                response = await llm.complete(http, args.model, [{'role': 'system', 'content': SYSTEM}, *case['messages']], temperature=0.1, max_tokens=200)
                text = re.sub(r'<think>.*?</think>', '', response.get('content') or '', flags=re.S).strip()
                ok = score(case, text)
                ms = round((time.perf_counter() - t0) * 1000)
                durations.append(ms)
                passed += ok
                print(json.dumps({'case': case['id'], 'pass': ok, 'ms': ms, 'chars': len(text)}, ensure_ascii=False))
            except Exception as e:
                print(json.dumps({'case': case['id'], 'error': type(e).__name__}))
    print(json.dumps({'model': args.model, 'passed': passed, 'total': len(cases), 'mean_ms': round(sum(durations) / len(durations)) if durations else None}, ensure_ascii=False))


if __name__ == '__main__':
    asyncio.run(main())
