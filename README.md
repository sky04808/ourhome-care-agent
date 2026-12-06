# 우리집 돌봄 비서 (ourhome-care-agent)

팀 새벽별 · 2026 Be My Agent 출품작.
"오늘 우리 집 챙길 거 뭐야?" 한 마디에 가족 전체의 급식 알레르기, 공기·날씨, 일반약 병용, 조건이 맞는 지원 후보를 공공데이터로 판정해 한 번에 알려 주는 에이전트입니다.

## 구성
```
ourhome/            MCP 서버(파이썬)
  server.py         도구 5개를 /mcp 로, 아침 알림 화면을 /briefing 으로 내보냄
  tools.py          도구 본체: 판정은 여기서 끝냄
  client.py         공공데이터 호출 · 당일 캐시 · 기준일 저장본 기록/재생
  sources/          기관별 API (NEIS, 에어코리아, 기상청, 식약처, 복지, 특일)
  rules/            판정 규칙 (알레르기, 공기·날씨, 약, 복지)
data/               테스트 가족 1~4, 알레르기 재료 사전
snapshots/<날짜>/   기준일 공공데이터 원본 응답(키는 저장하지 않음)
agent/              빌더에 넣을 에이전트 지시문 초안
scripts/            학교 고르기, 기준일 저장·확인
tests/              인터넷 없이 도는 테스트
```

**원칙:** 판정(알레르기·대기질·약·복지)은 공공데이터와 규칙으로 하고, LLM은 질문 이해와 문장 작성만 합니다. 같은 입력·같은 기준일이면 경고 항목과 근거가 항상 같습니다.

## MCP 도구 5개
| 도구 | 하는 일 | 데이터 |
|---|---|---|
| `check_school_meal` | 급식 알레르기 번호 대조, 학사일정·공휴일, 어린이집 식단 붙여넣기 대조 | NEIS 급식·학사일정, 특일 정보, 재료 사전 |
| `check_air_weather` | 대기질(천식·아토피는 한 단계 엄격), 옷차림, 우산, 기상특보 | 에어코리아, 기상청 단기예보·특보 |
| `check_medicine` | 일반약과 처방약의 같은 주성분 중복, DUR 병용금기·노인주의·연령금기·효능군 중복, 약사 메모, 오늘 드실 약 | 식약처 DUR·허가정보·e약은요 |
| `find_family_support` | 구성원별 복지서비스 후보, 최근 7일 수정된 지자체 서비스는 '새 지원' | 한국사회보장정보원 중앙부처·지자체 복지서비스 |
| `set_morning_briefing` | 아침 알림 시각·질문 저장(유일하게 값을 바꾸는 도구). 그 시각에 서버가 배포된 에이전트 엔드포인트를 불러 받은 답을 `/briefing` 알림 화면에 띄움 | 배포된 에이전트 답 그대로 |

## 준비
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # NEIS 키, 공공데이터포털 Decoding 키를 채움 (.env 는 커밋 금지)
```

## 실행
```bash
python -m ourhome.server            # http://0.0.0.0:8000/mcp
python -m ourhome.server --stdio    # 로컬 MCP 클라이언트로 시험할 때
```

## 배포
`Dockerfile`로 빌드해 국내 리전 서버에 올립니다. 순서와 확인 방법은 [docs/deploy.md](docs/deploy.md).
```bash
python -m scripts.ping_server https://주소/mcp   # 배포한 서버의 도구 응답·시간 확인
```

## 테스트 (키·인터넷 필요 없음)
```bash
python -m pytest -q
```

## 실제 키로 API 점검
```bash
python -m scripts.check_apis
```
API마다 `[OK ]`(정상), `[?? ]`(코드가 쓰는 항목 이름이 응답에 없음), `[ERR]`(호출 실패)를 한 줄씩 보여 주고, 항목 이름과 첫 줄 예시를 `api_check_report.json`에 저장합니다(키는 저장하지 않음, 커밋하지 않음).

## 기준일(2026-12-08) 저장 절차
1. **학교 고르기** (2026-12-01 완료, 12/7에 한 번 더 확인): NEIS 급식 API는 학교 코드가 필수라서, 구 안의 학교를 하나씩 확인합니다. 찾은 학교의 `school` 값을 `data/test_families.json`에 넣습니다.
   - 가족 1: 서울공덕초등학교(7031114) · 가족 3: 서울학동초등학교(7091418, 12/8 땅콩소스참나물샐러드) · 가족 4: 서울경운학교(7010561)
   ```bash
   # 가족 3: 12/8 급식에 땅콩(4번)이 있는 강남구 초등학교
   python -m scripts.find_school --atpt B10 --gu 강남구 --date 2026-12-08 --allergen 4
   # 가족 1: 12/8 급식이 올라온 마포구 초등학교 (--allergen 0 = 번호 상관없음)
   python -m scripts.find_school --atpt B10 --gu 마포구 --date 2026-12-08 --allergen 0
   # 가족 4: 12/8 급식이 올라온 종로구 특수학교
   python -m scripts.find_school --atpt B10 --gu 종로구 --kind 특수학교 --date 2026-12-08 --allergen 0
   ```
2. **12/8 오전 7시 30분쯤 저장** (에어코리아 7시 값, 기상청 5시 발표가 올라온 뒤):
   ```bash
   python -m scripts.scenarios capture
   ```
3. **확인**: 저장본만으로 모든 호출이 끝나고, 두 번 실행해도 같은지 봅니다.
   ```bash
   python -m scripts.scenarios check
   python -m scripts.scenarios show     # 기획서 기대 결과와 대조(JSON)
   python -m scripts.scenarios brief    # 사람이 읽기 쉬운 줄로
   ```
   저장 전에도 `python -m scripts.scenarios brief --date 2026-12-01`처럼 오늘 날짜를 주면 실시간 데이터로 미리 볼 수 있습니다.
4. `snapshots/`를 커밋하고 서버를 다시 배포합니다.

## 확인 필요 (TODO-VERIFY)
`python -m scripts.check_apis` 결과(`api_check_report.json`)로 하나씩 확인합니다.
- [x] 식약처 허가정보: 현재 버전 `DrugPrdtPrmsnInfoService08`, 성분은 `ITEM_INGR_NAME`에 영어로 `/` 구분 (2026-12-01)
- [x] DUR 제품명 검색 방식: 제품명이 `에어탈정(아세클로페낙)` 꼴이고 복합 일반약(판콜에이)은 품목에 없음 → 성분 한글명으로 검색해 성분 단위로 판정 (2026-12-01)
- [x] DUR 응답 항목 이름(`MIXTURE_ITEM_NAME`, `MIXTURE_INGR_KOR_NAME`, `PROHBT_CONTENT`, `EFFECT_NAME`, `INGR_NAME`) (2026-12-01)
- [x] 기상청 특보현황 `t6` 문구: `o 풍랑주의보 : 지역, 지역` 꼴, 줄바꿈 `\r\n` (2026-12-01)
- [x] 복지 지자체 상세 항목(`lastModYmd`, `enfcBgngYmd`, `enfcEndYmd`, `aplyMtdCn`), `lifeArray=006`(노년) 동작. 지자체 목록에 `age`를 넣으면 0건이라 빼고 조회 (2026-12-01)
- [x] 복지 코드표: 지자체 코드표(v1.0)·중앙부처 활용가이드(v2.2)와 대조. 생애주기 001~007, 가구상황 010 다문화·탈북민, 020 다자녀, 030 보훈대상자, 040 장애인, 050 저소득, 060 한부모·조손 모두 코드와 같음 (2026-12-01)
- [x] 테스트 가족 지역의 기상청 격자(nx, ny): 기상청 격자 변환식(LCC, 5km)에 구청 위치를 넣어 대조. 마포구 59,127 · 송파구 62,126 · 강남구 61,126 · 종로구 60,127 모두 일치하고, 기상청 격자 엑셀(2610)과도 같음. 실제 예보 응답도 옴 (2026-12-01)
- [x] 전국 지원: `data/regions.json`(기상청 격자 엑셀 2026-09-30 갱신본, 전국 256개 시군구, 2026 행정구역 개편 반영)으로 격자·특보 구역·복지 지역명을 찾고, 측정소는 에어코리아 측정소 목록에서 시군구청과 가장 가까운 곳, 학교는 NEIS 학교 이름 검색으로 찾는다. 확인: `python -m scripts.scenarios brief --date <오늘> --region "부산 해운대구" --school "해운대초등학교"` (2026-12-01)
- [x] 판콜에이(판콜에이내복액) 주성분에 아세트아미노펜 있음 (2026-12-01)
