import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useAuth } from '../contexts/AuthContext'
import { api } from '../services/api'

interface Count { name: string; count: number }
interface Report {
  days: number; start: string; end: string
  gateway: { server_count: number; member_count: number; updated_at: string; stale: boolean } | null
  activity: { commands: number; users: number; guilds: number }
  daily: { date: string; commands: number; users: number; guilds: number }[]
  commands: Count[]
  credits: { spenders: number; spent: number; low_balances: number; denied: number; by_feature: Count[] }
  churn: { sent: number; answered_guilds: number; reasons: Count[] }
  payments: { provider?: string; available: boolean; provider_configured?: boolean; merchant_ready?: boolean; completed_krw: number; orders: Count[] }
  reliability: { feature: string; success: number; failure: number; pass: number; credit_denied: number; timings: { stage: string; mean_ms: number; samples: number }[] }[]
}
const reasons: Record<string, string> = { no_feature: '기능 부족', not_working: '작동 문제', not_needed: '더 이상 필요 없음', too_complex: '사용법 어려움', etc: '기타' }
const features: Record<string, string> = { chat: '대화', voice: '실시간 음성', tts: 'TTS' }
const stages: Record<string, string> = { response: '응답', first_text: '첫 글자', first_audio: '첫 소리', asr: '받아쓰기', generation: '합성' }
const statuses: Record<string, string> = { pending: '승인 대기', completed: '완료', refunded: '환불', canceled: '취소', refund_failed: '환불 실패', refund_pending: '환불 확인 대기', refund_review: '환불 대사 필요', checkout_failed: '결제창 생성 실패', payment_failed: '결제 실패·중단' }
const fmt = (n: number) => n.toLocaleString('ko-KR')

function Values({ rows }: { rows: [string, string | number][] }) {
  return <dl className="divide-y divide-discord-light/20">{rows.map(([name, count]) => <div key={name} className="flex justify-between gap-4 py-3 text-sm"><dt className="min-w-0 text-zinc-300">{name}</dt><dd className="shrink-0 tabular-nums font-medium text-white">{typeof count === 'number' ? fmt(count) : count}</dd></div>)}</dl>
}

function CountList({ rows, labels = {} }: { rows: Count[]; labels?: Record<string, string> }) {
  return rows.length ? <Values rows={rows.map(row => [labels[row.name] ?? row.name, row.count])} /> : <p className="py-3 text-sm text-zinc-400">이 기간 기록 없음</p>
}

export default function Operations() {
  const { user, loading: authLoading, login } = useAuth()
  const [days, setDays] = useState(30)
  const [data, setData] = useState<Report | null>(null)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    if (!user) return
    let active = true
    setData(null); setError('')
    api.get<Report>(`/me/operations?days=${days}`).then(r => { if (active) setData(r.data) }).catch(e => { if (active) setError(e.message === 'Forbidden' ? '운영자 계정 전용 페이지입니다.' : '운영 통계를 불러오지 못했어요.') })
    return () => { active = false }
  }, [user, days, revision])
  return <main className="min-h-screen bg-discord-darkest text-white max-w-6xl mx-auto px-5 sm:px-8 py-8 md:py-12">
    <header className="flex flex-wrap items-center justify-between gap-3 pb-5 border-b border-discord-light/20">
      <h1 className="text-2xl md:text-3xl font-bold">뎁마봇 운영 현황</h1>
      <Link to="/dashboard" className="text-sm text-zinc-400 hover:text-white min-h-11 min-w-11 flex items-center justify-center">내 서버</Link>
    </header>
    {authLoading ? <p className="py-8 text-zinc-400">로그인 확인 중</p> : !user ? <div className="py-8"><p className="text-zinc-300 mb-4">운영자 계정으로 로그인해 주세요.</p><button className="min-h-11 px-5 rounded-lg bg-discord-blurple text-white" onClick={login}>Discord 로그인</button></div> : <>
      <div className="flex items-center gap-2 py-4"><div className="flex border border-discord-light/30 rounded-lg overflow-hidden" aria-label="집계 기간">{[7,30].map(n => <button key={n} aria-pressed={days===n} onClick={() => setDays(n)} className={`min-h-11 min-w-16 px-3 text-sm ${days===n ? 'bg-discord-light text-white' : 'text-zinc-400 hover:text-white'}`}>{n}일</button>)}</div><button className="ml-auto min-h-11 px-3 text-sm text-zinc-300 hover:text-white" onClick={() => setRevision(v=>v+1)}>새로고침</button></div>
      {error ? <p role="alert" className="py-5 text-zinc-300">{error}</p> : !data ? <p className="py-5 text-zinc-400">집계 중</p> : <>
        <p className="text-sm text-zinc-400 mb-3">{data.start} ~ {data.end} · 한국 시간</p>
        <section className="pb-6 border-b border-discord-light/20" aria-label="명령어 사용량">
          <div className="flex flex-wrap gap-x-6 gap-y-1 text-sm text-zinc-300 mb-4"><span>연결 {data.gateway ? `${fmt(data.gateway.server_count)}개 서버` : '확인 대기'}{data.gateway?.stale ? ' (갱신 지연)' : ''}</span><span>서버 멤버 합계 {data.gateway ? fmt(data.gateway.member_count) : '—'}명</span><span>명령 {fmt(data.activity.commands)}건 · {fmt(data.activity.users)}명 · {fmt(data.activity.guilds)}개 서버</span></div>
          <h2 className="font-semibold mb-3">일별 명령 실행</h2>
          <div className="w-full h-56 min-w-0"><ResponsiveContainer width="100%" height="100%"><BarChart data={data.daily} margin={{left:-24,right:4,top:5,bottom:0}}><CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#353840"/><XAxis dataKey="date" tickFormatter={v=>String(v).slice(5)} tick={{fontSize:11,fill:'#a1a1aa'}} minTickGap={20}/><YAxis allowDecimals={false} tick={{fontSize:11,fill:'#a1a1aa'}}/><Tooltip contentStyle={{background:'#202225',border:'1px solid #40444b'}} labelStyle={{color:'#fff'}} formatter={value=>[`${value}건`,'명령']}/><Bar dataKey="commands" fill="#5865f2" radius={[3,3,0,0]} isAnimationActive={false}/></BarChart></ResponsiveContainer></div>
          <p className="text-xs text-zinc-500 mt-2">명령 기록 기준 · 기간 중 탈퇴한 서버 및 개인 설치 사용이 포함될 수 있음</p>
        </section>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-x-12">
          <section className="py-6 border-b border-discord-light/20"><h2 className="font-semibold text-lg mb-2">기능별 명령</h2><CountList rows={data.commands}/></section>
          <div><section className="py-6 border-b border-discord-light/20"><h2 className="font-semibold text-lg mb-2">크레딧 소비</h2><Values rows={[["소비자",`${data.credits.spenders}명`],["차감량",`${fmt(data.credits.spent)} C`],["소비자 중 잔고 10 미만",`${data.credits.low_balances}명`],["잔고 부족 거절",`${data.credits.denied}건`]]}/><CountList rows={data.credits.by_feature}/></section>
          <section className="py-6 border-b border-discord-light/20"><h2 className="font-semibold text-lg mb-2">이탈 설문</h2><p className="text-sm text-zinc-400 mb-2">발송 {data.churn.sent}건 · 응답 {data.churn.answered_guilds}개 서버</p><CountList rows={data.churn.reasons} labels={reasons}/><p className="text-xs text-zinc-500 mt-2">서버별 최신 응답 · 복수 선택 가능</p></section></div>
          <section className="py-6 border-b border-discord-light/20"><h2 className="font-semibold text-lg mb-2">대화·음성 상태</h2>{data.reliability.length ? data.reliability.map(row=><div key={row.feature} className="mb-5"><h3 className="text-sm font-bold text-zinc-200 py-2">{features[row.feature]??row.feature}</h3><Values rows={[["성공 / 실패",`${row.success} / ${row.failure}`],["잔고 부족",`${row.credit_denied}건`],...row.timings.map(t=>[`${stages[t.stage]??t.stage} · ${t.samples}회`,`${fmt(t.mean_ms)}ms`] as [string,string])]} /></div>) : <p className="text-sm text-zinc-400 py-3">새로운 측정 기록이 쌓이는 중이에요.</p>}</section>
          <section className="py-6 border-b border-discord-light/20"><h2 className="font-semibold text-lg mb-2">결제 준비</h2><Values rows={[["결제 공급자",data.payments.provider==='portone'?'포트원':data.payments.provider==='toss'?'토스페이먼츠':'—'],["결제 개방",data.payments.available?'활성':'비활성'],["라이브 결제 키",data.payments.provider_configured?'설정됨':'미설정'],["사업자 공개 정보",data.payments.merchant_ready?'설정됨':'미설정'],["기간 내 완료 결제 금액",`${fmt(data.payments.completed_krw)}원`]]}/><CountList rows={data.payments.orders} labels={statuses}/></section>
        </div>
        {data.gateway && <p className="py-5 text-xs text-zinc-500">실제 연결 집계: {new Date(data.gateway.updated_at).toLocaleString('ko-KR', { timeZone:'Asia/Seoul' })}</p>}
      </>}
    </>}
  </main>
}
