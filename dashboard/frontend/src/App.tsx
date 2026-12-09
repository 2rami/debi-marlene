import { Routes, Route, useLocation, Navigate } from 'react-router-dom'
import { useEffect } from 'react'
import { AuthProvider } from './contexts/AuthContext'
import { ThemeProvider } from './contexts/ThemeContext'
import CookieConsent from './components/common/CookieConsent'
import MerchantFooter from './components/credits/MerchantDisclosure'
import { initGA, trackPageView } from './lib/analytics'
import { pauseAds, removeAdSlots, resumeAds } from './lib/adsBlock'
import CharacterSelect from './pages/CharacterSelect'
import Landing from './pages/Landing'
import Dashboard from './pages/Dashboard'
import ServerManagement from './pages/ServerManagement'
import TopupSuccess from './pages/TopupSuccess'
import TopupFail from './pages/TopupFail'
import Commands from './pages/Commands'
import Docs from './pages/Docs'
import Terms from './pages/Terms'
import Privacy from './pages/Privacy'
import AuthCallback from './pages/AuthCallback'
import ProtectedRoute from './components/auth/ProtectedRoute'
import BotGuide from './pages/BotGuide'
import GuideFAQ from './pages/guide/GuideFAQ'
import GuideAbout from './pages/guide/GuideAbout'
import GuideEternalReturn from './pages/guide/GuideEternalReturn'
import GuideTierSeason from './pages/guide/GuideTierSeason'
import GuideCharacters from './pages/guide/GuideCharacters'
import GuideTTS from './pages/guide/GuideTTS'
import GuideMusic from './pages/guide/GuideMusic'
import GuideWelcome from './pages/guide/GuideWelcome'
import GuideCredits from './pages/guide/GuideCredits'
import GuideRecord from './pages/guide/GuideRecord'
import GuideStats from './pages/guide/GuideStats'
import GuideQuiz from './pages/guide/GuideQuiz'
import GuideServerSetup from './pages/guide/GuideServerSetup'
import MapleChat from './pages/MapleChat'
import PortfolioKrafton from './pages/PortfolioKrafton'
import PortfolioNimbleNeuron from './pages/PortfolioNimbleNeuron'
import PortfolioNimbleNeuronPrint from './pages/PortfolioNimbleNeuronPrint'
import PortfolioSmilegate from './pages/PortfolioSmilegate'
import PortfolioSmilegateCompare from './pages/PortfolioSmilegateCompare'
import PortfolioChrono from './pages/_archive/PortfolioChrono'
import PageLLM from './pages/PortfolioNexon2026/PageLLM'
import PageFrontend from './pages/PortfolioNexon2026/PageFrontend'
import PageFrontendDeck from './pages/PortfolioNexon2026/PageFrontendDeck'
import PageService from './pages/PortfolioNexon2026/PageService'
import PageQA from './pages/PortfolioNexon2026/PageQA'
import PageMotionCatalog from './pages/PortfolioNexon2026/PageMotionCatalog'
import PageSionic from './pages/PortfolioNexon2026/PageSionic'
import PageKokone from './pages/PortfolioNexon2026/PageKokone'
import Feed from './pages/Feed'
import Operations from './pages/Operations'
import Settings from './pages/Settings'
import WhoAmI from './pages/WhoAmI'
import NotFound from './pages/NotFound'

function ScrollToTop() {
  const { pathname } = useLocation()
  useEffect(() => {
    const lenis = (window as any).__lenis
    if (lenis) lenis.scrollTo(0, { immediate: true })
    else window.scrollTo(0, 0)
  }, [pathname])
  return null
}

// 라우트 변경 시 GA page_view 발사. SPA 자동 page_view 는 끄고 여기서만 쏨.
function GAPageTracker() {
  const { pathname, search } = useLocation()
  useEffect(() => {
    if (!pathname.startsWith('/me/operations') && !pathname.startsWith('/payment/')) trackPageView(pathname + search)
  }, [pathname, search])
  return null
}

// /portfolio/* 진입 시 AdSense Auto Ads 차단. NEXON 면접관 노출 페이지 → 광고 마이너스.
// index.html 의 inline 가드가 첫 로드를 막고, 이 컴포넌트가 SPA 네비게이션을 막음.
function AdsRouteGate() {
  const { pathname } = useLocation()
  useEffect(() => {
    const isAdFree = pathname.startsWith('/portfolio/') || pathname.startsWith('/me/operations') || pathname.startsWith('/payment/') || pathname === '/chat'
    if (!isAdFree) {
      resumeAds()
      return
    }
    pauseAds()
    // Auto Ads 가 비동기로 슬롯을 다시 끼울 수 있어 5초간 0.5초마다 청소
    const cleanId = window.setInterval(removeAdSlots, 500)
    const stopId = window.setTimeout(() => window.clearInterval(cleanId), 5000)
    return () => {
      window.clearInterval(cleanId)
      window.clearTimeout(stopId)
    }
  }, [pathname])
  return null
}

// 앱 부팅 시 1회 GA 초기화. consent === granted + PROD + 측정 ID 모두 만족해야 실제 로드.
function GABootstrap() {
  const { pathname } = useLocation()
  useEffect(() => {
    if (!pathname.startsWith('/me/operations') && !pathname.startsWith('/payment/')) initGA()
  }, [pathname])
  return null
}

function App() {
  const { pathname } = useLocation()
  return (
    <ThemeProvider>
    <AuthProvider>
      <div className="min-h-screen bg-discord-darkest">
        <ScrollToTop />
        <GABootstrap />
        <GAPageTracker />
        <AdsRouteGate />
        <Routes>
          {/* Public Routes */}
          <Route path="/" element={<CharacterSelect />} />
          <Route path="/landing" element={<Landing />} />
          <Route path="/auth/callback" element={<AuthCallback />} />
          <Route path="/commands" element={<Commands />} />
          <Route path="/docs" element={<Docs />} />
          <Route path="/bot-guide" element={<BotGuide />} />
          <Route path="/guide/faq" element={<GuideFAQ />} />
          <Route path="/about" element={<GuideAbout />} />
          <Route path="/guide/eternal-return" element={<GuideEternalReturn />} />
          <Route path="/guide/tier-season" element={<GuideTierSeason />} />
          <Route path="/guide/characters" element={<GuideCharacters />} />
          <Route path="/guide/tts" element={<GuideTTS />} />
          <Route path="/guide/music" element={<GuideMusic />} />
          <Route path="/guide/welcome" element={<GuideWelcome />} />
          <Route path="/guide/credits" element={<GuideCredits />} />
          <Route path="/guide/record" element={<GuideRecord />} />
          <Route path="/guide/stats" element={<GuideStats />} />
          <Route path="/guide/quiz" element={<GuideQuiz />} />
          <Route path="/guide/server-setup" element={<GuideServerSetup />} />
          <Route path="/payment/topup/success" element={<TopupSuccess />} />
          <Route path="/payment/topup/fail" element={<TopupFail />} />
          <Route path="/terms" element={<Terms />} />
          <Route path="/privacy" element={<Privacy />} />
          <Route path="/whoami" element={<WhoAmI />} />
          <Route path="/chat" element={<MapleChat />} />
          <Route path="/portfolio/krafton" element={<PortfolioKrafton />} />
          <Route path="/portfolio/nimble-neuron" element={<PortfolioNimbleNeuron />} />
          <Route path="/portfolio/nimble-neuron/print" element={<PortfolioNimbleNeuronPrint />} />
          <Route path="/portfolio/smilegate" element={<PortfolioSmilegate />} />
          <Route path="/portfolio/smilegate-compare" element={<PortfolioSmilegateCompare />} />
          <Route path="/portfolio/chronostudio" element={<PortfolioChrono />} />
          <Route path="/portfolio/nexon" element={<Navigate to="/portfolio/nexon/frontend" replace />} />
          <Route path="/portfolio/nexon/frontend" element={<PageFrontendDeck />} />
          <Route path="/portfolio/nexon/frontend-scroll" element={<PageFrontend />} />
          <Route path="/portfolio/nexon/llm" element={<PageLLM />} />
          <Route path="/portfolio/nexon/service" element={<PageService />} />
          <Route path="/portfolio/nexon/qa" element={<PageQA />} />
          <Route path="/portfolio/nexon/maple-motions" element={<PageMotionCatalog />} />
          <Route path="/portfolio/sionic" element={<PageSionic />} />
          <Route path="/portfolio/kokone" element={<PageKokone />} />

          {/* Protected Routes */}
          <Route element={<ProtectedRoute />}>
            <Route path="/dashboard" element={<Dashboard />} />
            <Route path="/servers/:guildId" element={<ServerManagement />} />
            <Route path="/settings" element={<Settings />} />
          </Route>

          {/* Owner-only hidden route — backend owner_required gate */}
          <Route path="/me/feed" element={<Feed />} />
          <Route path="/me/operations" element={<Operations />} />

          <Route path="*" element={<NotFound />} />
        </Routes>
        {['/landing', '/dashboard', '/terms', '/privacy', '/about'].includes(pathname.replace(/\/$/, '')) || pathname.startsWith('/guide/') || pathname.startsWith('/payment/') || pathname.startsWith('/servers/') ? <MerchantFooter showProducts={pathname.replace(/\/$/, '') === '/landing'} /> : null}
        {!pathname.startsWith('/me/operations') && !pathname.startsWith('/payment/') && <CookieConsent />}
      </div>
    </AuthProvider>
    </ThemeProvider>
  )
}

export default App
