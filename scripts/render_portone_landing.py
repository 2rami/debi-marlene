"""Refresh the public landing HTML fallback from the dashboard's public product API."""
import argparse
import html
import json
import re
from pathlib import Path
from urllib.request import urlopen

MARKER_START = '<!-- merchant-disclosure:start -->'
MARKER_END = '<!-- merchant-disclosure:end -->'


def render(data):
    esc = lambda value: html.escape(str(value), quote=True)
    offers = ''.join(
        f'<div class="rounded-lg border border-white/10 bg-white/5 px-4 py-3"><p class="font-semibold">{int(p["credits"]):,} 크레딧</p><p>{int(p["krw"]):,}원</p></div>'
        for p in data['packages']
    )
    merchant = data.get('merchant')
    details = ''
    if merchant:
        fields = [('상호명', 'name'), ('대표자명', 'representative'), ('사업자등록번호', 'registration'),
                  ('사업장 주소', 'address'), ('고객센터 전화', 'phone'), ('고객센터 이메일', 'email'), ('통신판매업', 'commerce')]
        details = '<div class="space-y-1 text-xs leading-relaxed"><h2 class="font-medium">사업자 정보</h2>' + ''.join(
            f'<p>{label} {esc(merchant[key])}</p>' for label, key in fields if merchant.get(key)
        ) + '</div>'
    state = '충전 가능' if data['available'] else '판매 준비 중 (현재 결제 불가)'
    return (MARKER_START + '<footer id="merchant-disclosure" class="bg-discord-darkest border-t border-white/10 px-6 py-5 text-discord-muted"><div class="mx-auto max-w-6xl">'
            '<section id="credit-commerce" class="mb-5 space-y-3 text-sm"><h2 class="text-base font-semibold">AI 대화 · TTS 크레딧 충전 안내</h2>'
            '<p>디스코드 봇의 AI 대화와 음성 읽기 기능에 사용되는 서비스 이용량 상품입니다. 크레딧은 현금으로 환전하거나 출금할 수 없습니다.</p>'
            '<div class="flex flex-wrap gap-3">' + offers + '</div>'
            f'<p>제공 방식: 결제 확인 후 로그인한 Discord 계정의 크레딧 지갑에 적립됩니다. {state}</p>'
            '<p>환불 정책: 결제일로부터 7일 이내 미사용 충전 건은 원래 결제수단으로 환불을 요청할 수 있습니다. 법령상 보장된 청약철회 권리를 제한하지 않습니다.</p>'
            '<p><a href="/guide/credits/" class="underline">상품 상세 및 환불 안내</a> · <a href="/terms/" class="underline">이용약관</a> · <a href="/privacy/" class="underline">개인정보처리방침</a></p></section>'
            + details + '</div></footer>' + MARKER_END)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--landing', required=True, type=Path)
    parser.add_argument('--api-url', default='http://127.0.0.1:8081/api/credits/topup/packages')
    args = parser.parse_args()
    if args.landing.name != 'index.html' or args.landing.parent.name != 'landing':
        raise SystemExit('Expected landing/index.html')
    with urlopen(args.api_url, timeout=10) as response:
        data = json.load(response)
    section = render(data)
    original = args.landing.read_text()
    if MARKER_START in original:
        result, count = re.subn(re.escape(MARKER_START) + '.*?' + re.escape(MARKER_END), lambda _: section, original, flags=re.S)
        if count != 1:
            raise SystemExit('Unexpected disclosure markers')
    else:
        anchor = '</footer></div>'
        if original.count(anchor) != 1:
            raise SystemExit('Expected one landing footer')
        result = original.replace(anchor, anchor + section, 1)
    tmp = args.landing.with_name(args.landing.name + '.merchant-new')
    tmp.write_text(result)
    tmp.replace(args.landing)
    print('Landing payment disclosure refreshed from the public API')


if __name__ == '__main__':
    main()
