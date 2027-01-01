# 미룸선

**일행의 답을 언제까지 기다려도 될까요?** 미룸선은 예약의 취소·변경 기한을 계산해 "기다려도 되는 마지막 시점"을 알려 주는 에이전트입니다.

2026 비 마이 에이전트(Be My Agent) 공모전 출품작 · 4인 팀

팀장 [김재원](https://github.com/KimJaewon22)이 맡은 일: [기한·비용 계산](https://github.com/KimJaewon22/waitline/pull/3), [팀 공통 데이터 형식](https://github.com/KimJaewon22/waitline/pull/13), [안전성 검수 반려 대응](https://github.com/KimJaewon22/waitline/pull/21)

[![CI](https://github.com/KimJaewon22/waitline/actions/workflows/ci.yml/badge.svg)](https://github.com/KimJaewon22/waitline/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-0B2A3B)
![MCP](https://img.shields.io/badge/MCP-0B2A3B)
![FastAPI](https://img.shields.io/badge/FastAPI-0B2A3B)

![제주 숙소의 무료 취소 기한과 취소 수수료를 묻자, 지금 취소하면 0원이고 내일 취소하면 30,000원이라고 답하는 채팅 화면](docs/mirumseon-chat.png)

<sub>로컬 시연 화면입니다. 예약은 모두 가상 데이터이고, 이 화면은 AI를 연결하지 않은 상태입니다.</sub>

## 무엇을 해 주나요

- **마지막 시점:** 취소, 인원 추가, 예약 유지마다 언제까지 정해야 하는지 계산합니다.
- **비용 비교:** 지금 취소할 때, 내일 취소할 때, 인원을 바꿀 때의 금액을 나란히 보여 줍니다.
- **일행 확인:** 아직 답하지 않은 사람에게 참석 여부를 물어볼 수 있습니다.

## 틀리면 안 되는 일은 코드가 합니다

| LLM | 코드(MCP 도구) |
|---|---|
| 사용자가 무엇을 원하는지 파악 | 날짜와 금액 계산 |
| 어떤 도구를 쓸지 선택 | 권한 검사, 예약 저장 |

공모전 플랫폼의 안전성 검수에서 진단용·시험용 도구가 노출됐다는 지적을 받아 배포 대상에서 뺐습니다. 목록에 다시 나타나거나 이름으로 호출되면 [자동 테스트](tests/test_builder_tools_list.py)가 실패합니다.

---

# 개발 안내

모든 시간은 Asia/Seoul(KST)입니다. `datetime.now()`를 직접 호출하지 않고 `contracts.clock.now()`를 씁니다.

## Python 설치 (3.11 이상 필수)
`.python-version` 과 `pyproject.toml`(`requires-python >=3.11`)에 명시되어 있다.
```powershell
winget install Python.Python.3.11   # 또는 https://www.python.org/downloads/
py -3.11 --version                  # 3.11.x 확인
```

## 실행 방법
```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m pytest -q                 # 계약 및 구현된 시나리오 테스트
python -m mcp_server.server         # MCP 서버 (Streamable HTTP, http://localhost:8000/mcp) + 스케줄러 스레드
python -m mcp_server.store.scheduler # 웹 시연(web/app.py)과 함께 쓸 때만: 별도 프로세스 스케줄러 (웹 테스트 시각을 DB로 따라감)
```
`.env.example` 을 `.env` 로 복사해 키를 채운다 (`.env` 는 커밋 금지).

## 빌더 배포 (MCP 서버 "Git 소스 빌드")
- 저장소 루트의 `Dockerfile` 로 빌드한다. 컨테이너 포트 **8000**, 엔드포인트 `/mcp`, 상태 확인 `GET /health`.
- `python -m mcp_server.server` 가 하는 일: Streamable HTTP(0.0.0.0, stateless·JSON 응답)로 실행 →
  DB 가 비어 있으면 시드(초기 상태 4.1, 테스트 시각 12/10 16:00)를 넣음 → 대기 작업 스케줄러를 같은 프로세스 스레드로 실행.
  이미 데이터가 있으면 시드를 다시 넣지 않는다 (재시작해도 테스트 시각·상태 유지).
- 빌더 등록 창에 넣을 환경 변수는 `.env.example` 의 "빌더 MCP 서버" 절 (5개, 시크릿 0개).
- 배포 확인: `python -m scripts.check_mcp_http <배포 주소>` (로컬은 인자 없이, Host 점검은 `--host-check`).
  릴리즈(R1·R2·R3)마다 다시 돌리고 출력을 릴리즈 기록에 붙인다.
- 배포 서버(tools/list)에는 진단 도구와 심사용 테스트 도구(`test_set_clock`·`test_reset`·`test_run_due_tasks`·`test_inject_event`)를 등록하지 않는다. `MCP_DEBUG_TOOL` 설정은 더 이상 아무 효과가 없다. 테스트 도구 핸들러는 로컬 테스트에서 직접 호출할 때만 쓴다.

## 폴더와 담당
| 폴더 | 내용 | 담당 |
|---|---|---|
| `contracts/` | 모델·도구 스펙·clock·실행 내역·seed | 팀장만 수정 (CODEOWNERS) |
| `mcp_server/extract/` | 자료 분석 | 팀원1 |
| `mcp_server/store/` | 예약·권한·참석·대기 작업, DB, 스케줄러 | 팀원2 |
| `mcp_server/calc/` | 기한·비용·영향 계산 (계산 엔진) | 팀장 |
| `mcp_server/chat/` | 카드·알림 전달 | 팀원3 |
| `agent/` | 시스템 프롬프트, 도구 사용 규칙 | 팀장 |
| `web/` | 웹 채팅 시연, 테스트 도구 | 팀원3 |
| `testdata/` | R01~R06 원본, seed 기준 | 팀장 |
| `tests/` | 기능별 테스트, `tests/scenarios/test_T01~T28.py` | 각 담당 |
| `docs/` | 기획서, 시나리오, 업무 분담표 | 팀장 |

## 브랜치 규칙
- 기능 작업은 `feat/*` 브랜치에서 한다.
- `main` 은 PR로만 병합하며, 병합은 팀장이 한다. 직접 푸시·강제 푸시 금지.
- `contracts/` 변경은 팀장에게 요청한다.
- 이전 프로젝트(docprep) 코드는 `legacy-main` 브랜치에 보존되어 있다.
