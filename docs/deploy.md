# 서버 배포 안내

빌더(12/4 오픈)가 MCP 서버를 **주소(URL)로 연결**하는 방식이면, 이 서버를 인터넷에 올려 두어야 합니다.
심사(12/15~18)와 결과 발표(12/21)까지 **꺼지지 않고** 떠 있어야 합니다.

## 서버가 갖춰야 할 것
| 항목 | 이유 |
|---|---|
| 공개 HTTPS 주소 (예: `https://ourhome.example.com/mcp`) | 빌더가 밖에서 부름 |
| 항상 켜짐 | 심사위원이 아무 때나 실행함. 일정 시간 안 쓰면 잠드는 무료 요금제는 첫 응답이 늦거나 실패할 수 있음 |
| 국내 리전 권장 | 공공 API 중 해외 접속을 막는 곳이 있을 수 있음. 배포 뒤 `ping_server`로 꼭 확인 |
| 환경변수 2개 | `NEIS_API_KEY`, `DATA_GO_KR_API_KEY`(공공데이터포털 Decoding 키). 키는 저장소·이미지에 넣지 않음 |

## 두는 곳 후보
- **Cloudtype** (국내 PaaS): GitHub 저장소를 연결하면 `Dockerfile`로 바로 빌드됨. 가장 간단함. 요금제별로 항상 켜짐 여부를 확인하세요.
- **AWS Lightsail 서울 리전**: 작은 서버를 빌려 `docker run`으로 실행. HTTPS 연결은 직접 설정해야 해서 손이 더 감.
- 그 밖에 Dockerfile을 받는 곳이면 어디든 됩니다(국내 리전 여부만 확인).

## 배포 순서 (어디든 같음)
1. 저장소(`sky04808/ourhome-care-agent`, main 브랜치) 연결, 빌드 방식은 **Dockerfile**
2. 포트 **8000** (서비스가 `PORT`를 정해 주면 그 값을 자동으로 씀)
3. 환경변수
   - `NEIS_API_KEY` = NEIS 인증키
   - `DATA_GO_KR_API_KEY` = 공공데이터포털 Decoding 키
   - `OURHOME_SNAPSHOT_MODE` = `auto` (기준일 저장본이 있으면 그것으로 답함)
   - 아침 알림(빌더 에이전트 배포 뒤에 넣음)
     - `OURHOME_AGENT_URL` = 배포된 에이전트 호출 주소(`…/agent/v1/run`)
     - `OURHOME_AGENT_KEY` = 그 호출용 x-api-key
     - `OURHOME_BRIEF_TOKEN` = `/briefing/run`(지금 바로 만들기)용 비밀 값. 아무 긴 글자
     - `OURHOME_PUBLIC_URL` = 이 서버 주소(`https://…cloudtype.app`, 끝에 `/mcp` 없이). 알림 설정 답에 알림 화면 주소를 보여 줌
     - `OURHOME_BRIEF_DAILY_RESET` = `1` (심사 기간: 누가 알림을 바꿔도 날이 바뀌면 07:00·테스트 가족 3으로 되돌림)
     - 요청 본문 모양이 다르면 `OURHOME_AGENT_BODY` 로 바꿈(`{question}` 자리에 질문)
   - 알림 화면: `https://주소/briefing` (휴대폰용), `https://주소/briefing.json`
4. 배포 후 브라우저로 `https://주소/health` 열기
   - `neis_key_set`, `data_go_kr_key_set` 가 `true` 인지
   - `today_kst` 가 한국 날짜인지
5. PC에서 실제 도구 호출 확인
   ```bash
   python -m scripts.ping_server https://주소/mcp
   python -m scripts.ping_server https://주소/mcp --family 3 --date 2026-12-08   # 12/8 저장 뒤
   ```
   - 모두 `[OK ]`면 끝. 오류에 `응답 없음`이 보이면 그 서버 위치에서 공공 API에 닿지 못하는 것이라 다른 리전으로 옮겨야 함
   - 20초가 넘는 도구가 있으면 표시됨. 빌더가 도구 응답을 얼마나 기다려 주는지 12/4에 확인

빌더에 넣을 주소는 `https://주소/mcp` 입니다.

## 12/8 저장 뒤
1. PC에서 `python -m scripts.scenarios capture` → `check`
2. `snapshots/2026-12-08/` 을 저장소에 올림(PR)
3. 서버 다시 배포 → `/health` 의 `snapshots` 에 `2026-12-08` 이 보이는지 확인

## 알아 둘 것
- 공공데이터포털 개발계정은 하루 호출 수 제한이 있습니다. 서버는 같은 날 같은 요청을 다시 부르지 않도록 당일 캐시를 쓰고, 기준일 질문은 저장본으로 답해서 호출을 아낍니다.
- 결과 발표 전까지 제출물은 고칠 수 없으니, 제출 뒤에는 서버 설정을 바꾸지 마세요.

## Be My Agent 플랫폼 안에서 띄우기 (MCP Server 배포, Git 빌드)

에이전트 릴리즈 검수에서 '외부 MCP 연결'은 반려되었다(12/7). 같은 저장소를 플랫폼 안에서 빌드한다.

- 리소스 → MCP Server → MCP Server 생성 → 유형 **Git 소스 빌드**
- Git URL: 이 저장소, 브랜치 `main`, Dockerfile 경로 `Dockerfile`, 컨테이너 포트 `8000`(비우면 8000)
- 시크릿: `NEIS_API_KEY`, `DATA_GO_KR_API_KEY` (아침 알림을 쓰면 `OURHOME_AGENT_KEY`, `OURHOME_BRIEF_TOKEN`)
- 환경 변수: `OURHOME_SNAPSHOT_SYNC_URL=https://codeload.github.com/sky04808/ourhome-care-agent/tar.gz/main`,
  `OURHOME_BRIEF_DAILY_RESET=1`
- 서버가 켜지면 `snapshots/2026-12-08/` 이 저장소에 생길 때까지 30분마다 확인해 한 번 받는다.
  한 번 받으면 서버가 꺼질 때까지 바뀌지 않는다. 그래서 12/8 저장본을 커밋해도 서버 릴리즈를 다시 할 필요가 없다.
