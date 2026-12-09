import { useEffect, useState } from 'react'
import { MerchantInfo, topupApi } from '../../lib/topup'

export function MerchantDetails({ merchant }: { merchant: MerchantInfo }) {
  return (
    <div className="space-y-1 text-xs leading-relaxed">
      <p className="font-medium">판매자 정보</p>
      <p>{merchant.name} · 대표 {merchant.representative}</p>
      <p>사업자등록번호 {merchant.registration}{merchant.commerce && ` · 통신판매업 ${merchant.commerce}`}</p>
      <p>{merchant.address}</p>
      <p>고객센터 {merchant.phone}{merchant.email && ` · ${merchant.email}`}</p>
      <p><a className="underline" href="/terms/">이용약관</a> · <a className="underline" href="/privacy/">개인정보처리방침</a> · <a className="underline" href="/guide/credits/">결제 및 환불 안내</a></p>
    </div>
  )
}

export default function MerchantFooter() {
  const [merchant, setMerchant] = useState<MerchantInfo | null>(null)
  useEffect(() => {
    let active = true
    topupApi.packages().then(r => { if (active) setMerchant(r.merchant) }).catch(() => {})
    return () => { active = false }
  }, [])
  if (!merchant) return null
  return (
    <footer className="bg-discord-darkest border-t border-white/10 px-6 py-5 text-discord-muted">
      <div className="mx-auto max-w-6xl"><MerchantDetails merchant={merchant} /></div>
    </footer>
  )
}
