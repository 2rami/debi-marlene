# 포트원 V2 카드 충전

## 비용과 개방 조건

- [포트원 자체 요금](https://help.portone.io/content/content200031): 월 순거래액 5천만 원 미만 무료.
- [국내 PG 요금표](https://help.portone.io/category/pricing/pg?location=domestic&page=1): KG이니시스 가입비 무료, 일반 카드 3.2% (VAT 별도)로 안내. 실제 계약 조건이 우선한다.
- [포인트·크레딧 충전 업종 조건](https://help.portone.io/content/point-service): 별도 업종 심사가 필요하다. 가입비, 연관리비, 월 최소 이용료, 보증보험료 등 고정비 0원 여부를 서면 견적으로 확인 후 계약한다.
- 캐릭터 IP 및 음성의 상업 이용 권리, 결제·환불 약관, 사업자 표시와 PG 심사 요건을 확인한 후 실제 결제를 개방한다.

## 환경 변수

[포트원 콘솔](https://admin.portone.io)에서 V2 스토어 및 KG이니시스 채널을 준비한다. 처음에는 별도 개발 DB 및 테스트 채널에서 진행한다. 키는 서버 환경 설정에만 저장한다.

```dotenv
CREDIT_PAYMENT_PROVIDER=portone
CREDIT_TOPUP_ENABLED=0
PORTONE_STORE_ID=
PORTONE_CHANNEL_KEY=
PORTONE_CHANNEL_TYPE=TEST
PORTONE_API_SECRET=
MERCHANT_DISCLOSURE_ENABLED=0
MERCHANT_BUSINESS_NAME=
MERCHANT_BUSINESS_NUMBER=
MERCHANT_REPRESENTATIVE=
MERCHANT_BUSINESS_ADDRESS=
MERCHANT_BUSINESS_PHONE=
MERCHANT_SUPPORT_EMAIL=
MERCHANT_COMMERCE_NUMBER=
```

테스트 채널은 `FLASK_ENV=development`에서만 사용할 수 있다. 운영에서는 라이브 채널과 API 시크릿이 있어야 하며, 위 사전 조건을 충족한 후 `PORTONE_CHANNEL_TYPE=LIVE`와 `CREDIT_TOPUP_ENABLED=1`로 명시적으로 개방한다. 사업자등록증과 일치하는 공개용 판매자 정보를 입력·검토하고 `MERCHANT_DISCLOSURE_ENABLED=1`로 공개해야 한다. 주소 공개 동의를 받은 경우 전화번호가 미등록이어도 승인된 사업자 정보는 표시할 수 있으나, 공개 고객센터 전화가 설정되기 전에는 신규 라이브 주문을 차단한다. 대표자 신분증·계좌 정보는 이 공개 설정에 포함하지 않는다. [심사 필수 구축요건](https://help.portone.io/content/requirements)을 참고한다. 주문은 운영 DB에서 테스트하지 않는다. 이미 배포된 정적 랜딩 HTML을 유지하는 선택 배포에서는 API 설정 반영 후 `python3 scripts/render_portone_landing.py --landing <static>/landing/index.html`로 공개 상품·사업자 정보 블록을 갱신한다. 웹훅 URL은 `https://debimarlene.com/api/credits/topup/portone/webhook`이다. 서버는 웹훅의 결제 ID로 포트원 API를 재조회해 주문의 가격, 스토어, 채널, 환경, 결제 완료 상태를 대조한다.

- [V2 결제창 연동](https://developers.portone.io/opi/ko/integration/start/v2/checkout)
- [KG이니시스 V2 채널 연동](https://developers.portone.io/opi/ko/integration/pg/v2/inicis-v2)
- [V2 웹훅](https://developers.portone.io/opi/ko/integration/webhook/readme-v2)

## 운영 확인

- `/api/credits/topup/packages`의 `available`로 신규 주문 개방 여부를 확인한다.
- `/me/operations/`에서 라이브 키 설정 여부와 주문 상태를 확인한다.
- 결제 완료 후 적립은 서버 주문 ID 기준으로 한 번만 실행된다. 기존 토스페이먼츠 주문은 기존 공급자 경로로 유지한다.
- 환불은 결제일로부터 7일 이내이고, 사용하지 않은 충전만 가능하다. 사용자 환불 요청은 인증된 `POST /api/credits/topup/refund`에서 주문 ID로 처리한다.
- `refund_pending`은 취소 결과 확인 대기 상태다. 결제사의 확정 취소 응답 또는 검증된 웹훅이 들어오기 전에는 유보한 크레딧을 복구하거나 취소를 재요청하지 않는다. 장기간 대기하면 콘솔에서 결제 상태를 대사한다.
- `refund_review`는 결제사에서 직접 취소한 결제의 수동 대사가 필요한 상태다. 운영자는 결제사 상태와 장부를 확인한다.

## 검증

단위 테스트는 별도 임시 SQLite DB와 모의 결제사 응답만 사용한다.

```sh
python -m unittest discover -s tests -p test_relaunch.py -v
npm --prefix dashboard/frontend run build:noprerender
```

실제 결제창과 테스트 채널의 종단 간 연동 검증은 별도 테스트 키 발급 후 진행한다. [KG이니시스 테스트 채널](https://help.portone.io/content/inicis)은 일반결제용 INIpayTest를 사용한다. 테스트 카드 결제라도 실제 출금 후 자동 취소될 수 있으므로 실제 승인 단계는 카드 소유자의 별도 확인을 받고 진행한다.

## PG 상담 요청 초안 (발송 전)

제목: 디스코드 AI 기능 크레딧 충전 가맹점 가입 및 무고정비 조건 문의

안녕하세요. https://debimarlene.com 에서 디스코드 봇의 AI 대화 및 TTS 기능을 운영하고 있습니다. 봇 기능 이용량에 사용하는 크레딧 충전(1,000원에 100크레딧, 5,000원에 600크레딧)의 카드 결제 연동을 준비하고 있습니다. 결제된 크레딧은 서비스 내 AI 기능에만 사용되며 현금 출금이나 환전은 지원하지 않습니다. 개인 지갑에서 서버 공동 지갑으로 크레딧을 기부할 수 있습니다. 결제일로부터 7일 이내의 미사용 충전 건에 대해 원 결제수단으로 환불을 요청할 수 있도록 구현하고 있습니다.

아래 조건을 확인 부탁드립니다.

1. KG이니시스의 크레딧 충전 형태 서비스 심사 가능 여부와 필요한 서류, 양도·공동 지갑 및 이용 기간에 대한 조건
2. 가입비, 연관리비, 월 최소 이용료, 휴면비, 보증보험료를 포함한 고정 비용이 0원인 계약 가능 여부
3. 실제 카드 결제 발생 시 수수료, 부가세 및 정산 주기
4. 가입 신청 이후 PG사 및 카드사 심사 절차와 통신판매업 신고번호 관련 조건

감사합니다.
