import { useEffect, useState } from 'react'
import { MerchantInfo, TopupPackage, topupApi } from '../../lib/topup'

export function MerchantDetails({ merchant }: { merchant: MerchantInfo }) {
  return (
    <div className="space-y-1 text-xs leading-relaxed">
      <p className="font-medium">사업자 정보</p>
      <p>상호명 {merchant.name} · 대표자명 {merchant.representative}</p>
      <p>사업자등록번호 {merchant.registration}{merchant.commerce && ` · 통신판매업 ${merchant.commerce}`}</p>
      <p>사업장 주소 {merchant.address}</p>
      {merchant.phone && <p>고객센터 전화 {merchant.phone}</p>}
      {merchant.email && <p>고객센터 이메일 <a href={`mailto:${merchant.email}`} className="underline">{merchant.email}</a></p>}
      <p><a className="underline" href="/terms/">이용약관</a> · <a className="underline" href="/privacy/">개인정보처리방침</a> · <a className="underline" href="/guide/credits/">결제 및 환불 안내</a></p>
    </div>
  )
}

function CreditOffer({ packages, available }: { packages: TopupPackage[]; available: boolean }) {
  return (
    <section id="credit-commerce" aria-labelledby="credit-commerce-heading" className="mb-5 space-y-3 text-sm">
      <h2 id="credit-commerce-heading" className="text-base font-semibold">AI 대화 · TTS 크레딧 충전 안내</h2>
      <p>디스코드 봇의 AI 대화와 음성 읽기 기능에 사용되는 서비스 이용량 상품입니다. 크레딧은 현금으로 환전하거나 출금할 수 없습니다.</p>
      <div className="flex flex-wrap gap-3">
        {packages.map(p => <div key={p.id} className="rounded-lg border border-white/10 bg-white/5 px-4 py-3"><p className="font-semibold">{p.credits.toLocaleString()} 크레딧</p><p>{p.krw.toLocaleString()}원{p.bonus > 0 && ` · 보너스 +${p.bonus}%`}</p></div>)}
      </div>
      <p>제공 방식: 결제 확인 후 로그인한 Discord 계정의 크레딧 지갑에 적립됩니다. {available ? '충전 가능' : '판매 준비 중 (현재 결제 불가)'}</p>
      <p>환불 정책: 결제일로부터 7일 이내 미사용 충전 건은 원래 결제수단으로 환불을 요청할 수 있습니다. 법령상 보장된 청약철회 권리를 제한하지 않습니다.</p>
      <p><a href="/guide/credits/" className="underline">상품 상세 및 환불 안내</a> · <a href="/terms/" className="underline">이용약관</a> · <a href="/privacy/" className="underline">개인정보처리방침</a></p>
    </section>
  )
}

export default function MerchantFooter({ showProducts = false }: { showProducts?: boolean }) {
  const [merchant, setMerchant] = useState<MerchantInfo | null>(null)
  const [packages, setPackages] = useState<TopupPackage[]>([])
  const [available, setAvailable] = useState(false)
  useEffect(() => {
    let active = true
    topupApi.packages().then(r => { if (active) { setMerchant(r.merchant); setPackages(r.packages); setAvailable(r.available) } }).catch(() => {})
    return () => { active = false }
  }, [])
  if (!merchant && !showProducts) return null
  return (
    <footer id="merchant-disclosure" className="bg-discord-darkest border-t border-white/10 px-6 py-5 text-discord-muted">
      <div className="mx-auto max-w-6xl">{showProducts && <CreditOffer packages={packages} available={available} />}{merchant && <MerchantDetails merchant={merchant} />}</div>
    </footer>
  )
}
