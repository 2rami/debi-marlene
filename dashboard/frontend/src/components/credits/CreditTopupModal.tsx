import { useEffect, useState } from 'react'
import { loadTossPayments } from '@tosspayments/tosspayments-sdk'
import { useAuth } from '../../contexts/AuthContext'
import { topupApi, TopupPackage, PaymentProvider, MerchantInfo } from '../../lib/topup'
import { trackEvent } from '../../lib/analytics'
import CreditIcon from './CreditIcon'
import { MerchantDetails } from './MerchantDisclosure'

const CLIENT_KEY = import.meta.env.VITE_TOSS_CLIENT_KEY || ''

interface Props {
  isOpen: boolean
  onClose: () => void
}

export default function CreditTopupModal({ isOpen, onClose }: Props) {
  const { user } = useAuth()
  const [merchant, setMerchant] = useState<MerchantInfo | null>(null)
  const [packages, setPackages] = useState<TopupPackage[]>([])
  const [available, setAvailable] = useState(false)
  const [provider, setProvider] = useState<PaymentProvider>('portone')
  const [name, setName] = useState('')
  const [phone, setPhone] = useState('')
  const [email, setEmail] = useState('')
  const canPay = available && (provider === 'portone' || !!CLIENT_KEY)
  const customerReady = provider !== 'portone' || (
    name.trim().length > 0 && /^01[0-9]{8,9}$/.test(phone.replace(/[\s-]/g, '')) &&
    /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())
  )
  const [selected, setSelected] = useState<TopupPackage | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!isOpen) return
    setError(null)
    setSelected(null)
    setAvailable(false)
    setMerchant(null)
    setName('')
    setPhone('')
    setEmail(user?.email || '')
    topupApi.packages().then(result => {
      setPackages(result.packages)
      setMerchant(result.merchant)
      setAvailable(result.available)
      setProvider(result.provider)
    }).catch(() => { setPackages([]); setAvailable(false) })
  }, [isOpen, user?.email])

  const handlePay = async () => {
    if (!selected || busy || !user || !canPay || !customerReady) return
    setBusy(true)
    setError(null)
    try {
      // 서버가 orderId·금액을 결정 (클라이언트 금액 신뢰 안 함).
      const order = await topupApi.checkout(selected.id)
      trackEvent('credit_topup_checkout', { pkg: selected.id, krw: selected.krw })

      if (order.provider === 'portone') {
        const PortOne = await import('@portone/browser-sdk/v2')
        const redirectUrl = window.location.origin + '/payment/topup/success?provider=portone'
        const result = await PortOne.requestPayment({
          storeId: order.storeId,
          channelKey: order.channelKey,
          paymentId: order.orderId,
          orderName: order.orderName,
          totalAmount: order.amount,
          currency: 'CURRENCY_KRW',
          payMethod: 'CARD',
          customer: { fullName: name.trim(), phoneNumber: phone.replace(/[\s-]/g, ''), email: email.trim() },
          redirectUrl,
          forceRedirect: true,
        })
        if (result?.code) throw new Error(result.message || '결제가 완료되지 않았습니다.')
        if (result?.paymentId) window.location.assign(redirectUrl + '&paymentId=' + encodeURIComponent(result.paymentId))
        else setBusy(false)
        return
      }
      const tossPayments = await loadTossPayments(CLIENT_KEY)
      const payment = tossPayments.payment({ customerKey: order.customerKey })
      await payment.requestPayment({
        method: 'CARD', // 카드 + 간편결제(카카오/네이버/토스페이)
        amount: { currency: 'KRW', value: order.amount },
        orderId: order.orderId,
        orderName: order.orderName,
        successUrl: window.location.origin + '/payment/topup/success',
        failUrl: window.location.origin + '/payment/topup/fail',
      })
      // requestPayment 는 결제창으로 이동 — 정상 흐름에선 이 아래로 안 옴
    } catch (e: unknown) {
      setError((e as Error)?.message ?? '결제 요청에 실패했습니다.')
      setBusy(false)
    }
  }

  if (!isOpen) return null

  return (
    <div className="fixed inset-0 z-[1100] flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-black/60 backdrop-blur-sm" onClick={onClose} />
      <div className="relative w-full max-w-md bg-[#1a1b1e] rounded-3xl border border-white/10 shadow-2xl p-6 max-h-[90dvh] overflow-y-auto">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-bold text-white flex items-center gap-2">
            <CreditIcon size={20} />
            크레딧 충전
          </h2>
          <button onClick={onClose} className="text-gray-400 hover:text-white text-2xl leading-none">×</button>
        </div>

        {/* 패키지 선택 */}
        <div className="grid grid-cols-2 gap-2 mb-4">
          {packages.map(p => {
            const active = selected?.id === p.id
            return (
              <button
                key={p.id}
                onClick={() => setSelected(p)}
                className={`rounded-2xl px-3 py-3 text-left border transition
                  ${active
                    ? 'bg-[#326D1B] border-[#326D1B] text-[#E5FC8A]'
                    : 'bg-white/5 border-white/10 text-gray-200 hover:bg-white/10'}`}
              >
                <div className="flex items-center gap-1.5 text-base font-extrabold tabular-nums">
                  <CreditIcon size={16} />
                  {p.credits.toLocaleString()}
                  {p.bonus > 0 && (
                    <span className={`text-[10px] font-bold ${active ? 'text-[#E5FC8A]' : 'text-emerald-400'}`}>
                      +{p.bonus}%
                    </span>
                  )}
                </div>
                <div className={`text-xs mt-0.5 ${active ? 'text-[#E5FC8A]/80' : 'text-gray-400'}`}>
                  {p.krw.toLocaleString()}원
                </div>
              </button>
            )
          })}
        </div>

        {!canPay && (
          <div className="mb-3 px-3 py-2 rounded-xl bg-white/5 border border-white/10 text-gray-300 text-sm">
            크레딧 충전은 정식 오픈 준비 중이에요. 지금은 결제할 수 없어요.
          </div>
        )}

        {canPay && provider === 'portone' && (
          <fieldset className="mb-3 space-y-2 text-sm text-gray-300">
            <legend className="mb-2 font-medium">결제자 정보</legend>
            <label className="block">이름
              <input autoComplete="name" value={name} onChange={e => setName(e.target.value)} required maxLength={40} className="mt-1 w-full rounded-lg bg-white/5 border border-white/10 px-3 py-2 text-white" />
            </label>
            <label className="block">휴대전화 번호
              <input type="tel" autoComplete="tel" value={phone} onChange={e => setPhone(e.target.value)} required maxLength={20} className="mt-1 w-full rounded-lg bg-white/5 border border-white/10 px-3 py-2 text-white" />
            </label>
            <label className="block">이메일
              <input type="email" autoComplete="email" value={email} onChange={e => setEmail(e.target.value)} required maxLength={100} className="mt-1 w-full rounded-lg bg-white/5 border border-white/10 px-3 py-2 text-white" />
            </label>
            <p className="text-xs text-gray-400">결제 처리에 필요한 정보는 결제창으로 직접 전달되며, 봇 서버의 주문 기록에는 저장하지 않습니다.</p>
          </fieldset>
        )}

        {error && (
          <div className="mb-3 px-3 py-2 rounded-xl bg-red-500/15 border border-red-400/30 text-red-300 text-sm">
            {error}
          </div>
        )}

        <button
          onClick={handlePay}
          disabled={busy || !selected || !canPay || !customerReady}
          className="w-full py-3 rounded-xl bg-[#326D1B] text-[#E5FC8A] font-bold disabled:bg-white/5 disabled:text-white/30"
        >
          {!canPay ? '오픈 준비 중' : busy ? '결제창 여는 중…' : selected ? `${selected.krw.toLocaleString()}원 결제` : '패키지를 선택하세요'}
        </button>

        <p className="mt-3 text-[11px] text-gray-500 text-center leading-relaxed">
          {provider === 'portone' ? '카드 결제 · 포트원 결제창' : '카드 결제 · 토스페이먼츠 결제창'}
        </p>
        {merchant && <div className="mt-4 border-t border-white/10 pt-3 text-gray-400"><MerchantDetails merchant={merchant} /></div>}
      </div>
    </div>
  )
}
