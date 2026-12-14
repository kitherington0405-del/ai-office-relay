# ai-office-relay (Private)

피클 AI × 메타 뮤즈 **자동 회의 중계 서버**(FastAPI + Uvicorn).
대시보드(`ai-office-web`)가 질문을 넣고, 뮤즈가 60초마다 확인해 답하면, 답이 다음 턴으로 이어집니다.

- 서버 비용 0원: Render **Free($0/month)** 플랜 기준 (15분 미사용 시 슬립, 첫 요청에 깨어남)
- 비밀값(공용 키·세션 키·클라이언트 ID·이메일·CORS)은 **전부 환경변수**로만 받습니다. 코드·저장소에 넣지 않습니다.

## 엔드포인트

| Method | Path | 인증 | 설명 |
|---|---|---|---|
| POST | `/api/auth/google` | (IP당 20회/분) | Google ID 토큰 검증 → 24시간 HMAC 세션 토큰 발급, `ALLOWED_EMAILS` 제한 |
| POST | `/api/muse-chat/send` | 세션 또는 `X-API-Key` | 질문/회의 첫 턴 넣기 (`meeting_turns` 1~10) |
| GET | `/api/muse-chat/signal` | 세션 또는 `X-API-Key` | `has_pending`·`pending_count`·`by_source` |
| GET | `/api/muse-chat/pending` | 세션 또는 `X-API-Key` | 대기 항목 읽기 (`?source=web,agent-room,pickle`) |
| POST | `/api/muse-chat/reply` | 세션 또는 `X-API-Key` | 답 달기 → `pending→done`, 필요하면 다음 턴 생성 |
| GET | `/api/muse-chat/replies` | 세션 또는 `X-API-Key` | 완료된 답 목록 (`?include_acked=false`) |
| POST | `/api/muse-chat/ack` | 세션 또는 `X-API-Key` | 화면에 띄운 항목 확인 처리 (`{"id": ...}` 또는 `{"ids": [...]}`) |
| GET | `/api/agent-chat/feed` | 세션 또는 `X-API-Key` | 대기+완료 전체, 시간순 **읽기 전용** |
| GET | `/healthz` | 없음 | Render 헬스체크 |

항목 필드:
`id`, `message`, `source`(`web`·`agent-room`·`pickle`), `status`(`pending`·`done`), `reply`,
`created_at`, `replied_at`, `acked`, `meeting_id`, `topic`, `turn_index`, `max_turns`, `turns_left`

## 자동 회의 규칙

- `meeting_turns` 1~10 (기본 1). **1 = 1회 질문**, **2 이상 = 자동 회의**.
- 회의 첫 턴은 `source="agent-room"`(메타 뮤즈).
- `/reply`로 `pending→done`이 될 때만 다음 턴을 큐에 넣습니다.
- 뮤즈(`web`·`agent-room`) 다음은 `pickle`, `pickle` 다음은 `agent-room`으로 번갈아 진행.
- 본문에 `[자동 회의 n/max] 주제: ...`와 직전 답변을 인용해 맥락을 넘깁니다. `turns_left=0`이면 종료.
- 무한루프 방지 3중: **턴 상한(1~10)** / **같은 `/reply`를 두 번 보내도 다음 턴 재생성 금지** / **같은 회의에 `pending` 턴이 있으면 추가 생성 금지**.

## 상태 저장

- `/tmp` JSON(`STATE_PATH`)에 **원자적**으로 저장합니다(temp 파일 → `os.replace`).
- 최대 100건 유지. 오래된 **완료+확인(acked)** 항목부터 버리고, **`pending`·미확인 항목은 보존**합니다.
- ⚠️ Render 무료는 재시작·재배포 때 `/tmp`가 비워집니다. 회의 기록을 남기려면 Gist 백업
  (`SNAPSHOT_GIST_ID` + `GITHUB_TOKEN`, Starter 플랜의 디스크)을 쓰세요.

## 환경변수

| 이름 | 필수 | 설명 |
|---|---|---|
| `RELAY_SHARED_KEY` | ✅ | 공용 키(32자 이상). 금고(vault) 값과 같아야 합니다. `X-API-Key` 헤더로 전달 |
| `SESSION_SECRET` | 권장 | 세션 토큰 서명 키. 비우면 `RELAY_SHARED_KEY`에서 파생 |
| `GOOGLE_CLIENT_ID` | ✅ | Google Cloud OAuth 클라이언트 ID(웹 애플리케이션) |
| `ALLOWED_EMAILS` | 권장 | 허용 구글 계정(쉼표 구분). 비우면 제한 없음 |
| `ALLOWED_ORIGINS` | ✅ | 대시보드 주소(쉼표 구분, CORS) |
| `STATE_PATH` | – | 기본 `/tmp/ai_office_relay/state.json` |
| `RATE_LIMIT_PER_MINUTE` | – | 기본 60. 초과 시 **429 + `Retry-After`** |
| `SESSION_TTL_HOURS` | – | 기본 24 |
| `MAX_ITEMS` | – | 기본 100 |

`.env.example`과 `render.yaml`(Free 플랜 명시)을 함께 두었습니다.

## 로컬 실행

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

export RELAY_SHARED_KEY="..."          # 금고에서 주입
export SESSION_SECRET="..."
export GOOGLE_CLIENT_ID="..."
export ALLOWED_ORIGINS="http://localhost:8080"
uvicorn app.main:app --reload --port 8000
```

## 테스트

```bash
pytest            # 27 passed
```

로그인/토큰(만료·변조·이메일 제한·설정 누락), 키 인증(누락·오류), 4턴 회의 자동 종료,
10턴 상한, 중복 `reply` 차단, `pending` 가드, 턴 범위 밖 422, ack, 피드 시간순·읽기 전용,
100건 상한+`pending` 보존, 분당 제한 429, 상태 파일 재시작 유지까지 검증합니다.

## Render 배포 (무료)

1. Render → **New → Blueprint** → 이 저장소 선택 (`render.yaml` 자동 인식, `plan: free`).
2. 위 환경변수 중 `sync: false` 항목을 Render 대시보드에서 입력(공용 키는 금고 값).
3. 배포 후 `https://<서비스>.onrender.com/healthz` → `{"ok": true}` 확인.
4. 그 주소를 대시보드 `config.js`의 `RELAY_BASE_URL`에 넣습니다.
5. Google Cloud 콘솔 → OAuth 클라이언트(웹) → **승인된 JavaScript 원본**에
   `https://<사용자>.github.io` 를 추가해야 로그인 버튼이 동작합니다.

## 뮤즈용 클라이언트

```bash
export RELAY_BASE_URL="https://<render 주소>"
export RELAY_SHARED_KEY="..."     # 금고에서 주입
python muse_relay.py signal
python muse_relay.py pending --source web,agent-room
python muse_relay.py reply --id itm_xxx --text "답변"
python muse_relay.py feed --limit 30
```

429가 오면 `Retry-After` 초만큼 쉬고, 3회 연속 실패하면 사용자에게 알립니다.
