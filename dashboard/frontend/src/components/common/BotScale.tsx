import { useEffect, useState } from 'react'
import { api } from '../../services/api'

interface Gateway { server_count: number; member_count: number }

export default function BotScale() {
  const [gateway, setGateway] = useState<Gateway | null>(null)
  useEffect(() => {
    let active = true
    api.get<{ gateway: Gateway | null }>('/public/overview').then(r => { if (active) setGateway(r.data.gateway) }).catch(() => {})
    return () => { active = false }
  }, [])
  return gateway ? <>{gateway.server_count.toLocaleString('ko-KR')}개 서버에 연결되어 있으며 서버 멤버 수의 합계는 {gateway.member_count.toLocaleString('ko-KR')}명입니다.</> : <>여러 이터널 리턴 커뮤니티에서 운영되고 있습니다.</>
}
