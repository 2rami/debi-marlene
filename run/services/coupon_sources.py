"""공식 한국어 공지의 명시적 코드·기한만 수집한다. 게임 내 사용 여부 검증은 아니다."""
from __future__ import annotations

import asyncio
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import aiohttp
from bs4 import BeautifulSoup

KST = timezone(timedelta(hours=9))
NEWS_API = "https://playeternalreturn.com/api/v1/posts/news"
NEWS_BASE = "https://playeternalreturn.com/posts/news/"
STEAM_RSS = "https://steamcommunity.com/games/1049590/rss/?l=koreana"
HEADERS = {"User-Agent": "DebiMarlene-Coupons/1.0", "Accept-Language": "ko-KR"}
CODE = re.compile(r"쿠폰\s*(?:번호|코드)\s*[:：]\s*([A-Z0-9][A-Z0-9_-]{3,63})(?![A-Za-z0-9_-])")
EXPIRY = re.compile(r"쿠폰\s*(?:유효\s*기간|사용\s*기간|기한)\s*[:：]\s*(.+)")
REWARD = re.compile(r"쿠폰\s*(?:리워드|보상)\s*[:：]\s*(.+)")
DATE = re.compile(r"(?:(20\d{2})\s*[년./-]\s*)?(\d{1,2})\s*[월./-]\s*(\d{1,2})\s*일?")


def timestamp(value: str) -> datetime | None:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return result if result.tzinfo else None
    except (ValueError, TypeError, AttributeError):
        return None


def parse_expiry(text: str, published: datetime) -> datetime | None:
    """연도 생략은 게시일 기준. 범위·점검 전·불명확한 시간은 추측하지 않는다."""
    dates = list(DATE.finditer(text))
    clock = re.search(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)", text)
    if len(dates) != 1 or not clock or re.search(r"점검|UTC|PST|PDT|오전|오후|~|부터", text):
        return None
    year, month, day = dates[0].groups()
    published = published.astimezone(KST)
    month = int(month)
    year = int(year) if year else published.year + int(published.month == 12 and month == 1)
    try:
        expiry = datetime(year, month, int(day), int(clock[1]), int(clock[2]), tzinfo=KST)
        return expiry if expiry >= published else None
    except ValueError:
        return None


def parse_coupons(body: str, url: str, published: datetime, checked: datetime) -> list[dict]:
    soup = BeautifulSoup(body, "html.parser")
    for node in soup.select("script, style, del, s"):
        node.decompose()
    # Inline spans must not split a label from its value. Block boundaries must.
    for node in soup.find_all(["br", "p", "li", "div", "h5"]):
        if node.name == "br":
            node.replace_with("\n")
        else:
            node.insert_before("\n")
            node.append("\n")
    rows, current = [], None
    for line in soup.get_text().splitlines():
        line = line.strip()
        match = CODE.search(line)
        if match:
            if current:
                rows.append(current)
            current = {"code": match[1], "reward": "", "expiry": ""}
        elif current:
            if match := EXPIRY.search(line):
                current["expiry"] = match[1]
            elif match := REWARD.search(line):
                current["reward"] = match[1]
    if current:
        rows.append(current)
    for row in rows:
        expiry = parse_expiry(row["expiry"], published)
        row.update(expires_at=expiry.isoformat() if expiry else None,
                   source_url=url, published_at=published.isoformat(), checked_at=checked.isoformat())
    return rows


def active_coupons(items: list[dict], now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(KST)
    return sorted((c for c in items if (timestamp(c.get("expires_at")) or now) > now),
                  key=lambda c: (timestamp(c["expires_at"]), c["code"]))


class CouponSources:
    async def _get(self, session, url, **kwargs):
        async with session.get(url, **kwargs) as response:
            response.raise_for_status()
            return await response.text()

    async def official(self, session, checked):
        import json
        articles = {}
        # Search title AND body: codes can also occur in event/patch announcements.
        for page in range(1, 7):
            raw = await self._get(session, NEWS_API, params={
                "hl": "ko-KR", "search_type": "title_content", "search_text": "쿠폰", "page": page})
            data = json.loads(raw)
            if not isinstance(data.get("articles"), list):
                raise ValueError("공식 공지 목록 형식 변경")
            for article in data["articles"]:
                published = timestamp(article.get("created_at"))
                if published and not article.get("is_hidden"):
                    articles[int(article["id"])] = published
            if page >= data.get("total_page", 1):
                break
            # Recent 180 days on initial scan; older cached active sources rechecked separately.
            unpinned = [a for a in data["articles"] if not a.get("is_pinned")]
            if unpinned and all(
                (timestamp(a.get("created_at")) or checked) < checked - timedelta(days=180)
                for a in unpinned
            ):
                break
        return articles

    async def fetch(self, previous: list[dict], now: datetime | None = None) -> dict:
        now = now or datetime.now(KST)
        rows, failed, examined = [], [], set()
        successes = 0
        async with aiohttp.ClientSession(headers=HEADERS, timeout=aiohttp.ClientTimeout(total=20)) as session:
            try:
                raw = await self._get(session, STEAM_RSS)
                root = ET.fromstring(raw)
                if root.find("channel") is None:
                    raise ValueError("Steam 공지 형식 변경")
                for item in root.findall("./channel/item"):
                    url = item.findtext("link", "")
                    if not url.startswith("https://steamcommunity.com/games/1049590/announcements/detail/"):
                        continue
                    published = parsedate_to_datetime(item.findtext("pubDate"))
                    rows.extend(parse_coupons(item.findtext("description", ""), url, published, now))
                    examined.add(url)
                successes += 1
            except Exception as exc:
                failed.append("Steam 공지")
                print(f"[쿠폰] Steam 수집 실패: {type(exc).__name__}", flush=True)
            try:
                articles = await self.official(session, now)
                successes += 1
            except Exception as exc:
                articles = {}
                failed.append("공식 공지 목록")
                print(f"[쿠폰] 공식 목록 수집 실패: {type(exc).__name__}", flush=True)
            for old in active_coupons(previous, now):
                match = re.fullmatch(re.escape(NEWS_BASE) + r"(\d+)\?hl=ko-KR", old.get("source_url", ""))
                published = timestamp(old.get("published_at"))
                if match and published:
                    articles.setdefault(int(match[1]), published)
            gate = asyncio.Semaphore(4)

            async def read_article(post_id, published):
                async with gate:
                    url = f"{NEWS_BASE}{post_id}?hl=ko-KR"
                    try:
                        raw = await self._get(session, url)
                        body = BeautifulSoup(raw, "html.parser").select_one(".er-article-detail__content")
                        if body is None:
                            raise ValueError("공지 본문 형식 변경")
                        return url, parse_coupons(str(body), url, published, now)
                    except Exception as exc:
                        failed.append(f"공식 공지 {post_id}")
                        print(f"[쿠폰] 공지 {post_id} 수집 실패: {type(exc).__name__}", flush=True)
                        return None

            for result in await asyncio.gather(*(read_article(k, v) for k, v in articles.items())):
                if result:
                    url, coupons = result
                    examined.add(url)
                    rows.extend(coupons)  # official website takes priority over its Steam mirror
        # Keep failures, but replace successfully checked sources, including removed codes.
        merged = {c["code"]: c for c in previous if c.get("source_url") not in examined}
        # Each source lists newest first. An older announcement must not overwrite
        # a newer reuse/extension of the same code. Prefer website for same-day mirrors.
        rows.sort(key=lambda c: (timestamp(c["published_at"]).astimezone(KST).date(),
                                 c["source_url"].startswith(NEWS_BASE), c["published_at"]))
        official_codes = {c["code"] for c in rows if c["source_url"].startswith(NEWS_BASE)}
        withdrawn = {c["code"] for c in previous if c.get("source_url", "").startswith(NEWS_BASE)
                     and c["source_url"] in examined and c["code"] not in official_codes}
        for row in rows:
            if row["code"] not in withdrawn:
                merged[row["code"]] = row
        # Keep unparsed rows for review, but never show them as active. Bound storage.
        items = [c for c in merged.values() if not timestamp(c.get("expires_at"))
                 or timestamp(c["expires_at"]) > now - timedelta(days=7)]
        return {"items": items[-500:], "failed_sources": failed,
                "checked_at": now.isoformat() if successes else None}
