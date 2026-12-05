# 도구 계약 변경표 (C. contracts 일괄 변경)

작성: 김재원(팀장) · 기준 `contracts/tool_specs.py`, `contracts/models.py` (b607602)

이 표를 먼저 공유하고, 확정되면 **한 PR**로 `contracts/`에 반영한다. 구현 담당은 이 표의 입력·출력만 보고 바로 작업을 시작한다. 이름·필드가 바뀌면 이 문서를 먼저 고치고 알린다.

- 근거: `check_list.md` 맨 위 "★ 팀장 결정" 1~7, D 범위 결정 표
- 공통 규칙은 그대로: 모든 입력은 `Actor`(actor_id 필수) 상속, 출력은 `ToolResult` 상속, 권한 검사는 도구 안에서 (T26), 업체 실제 취소·결제 없음 (T25)

---

## 1. 새 도구

| 도구 | 입력 | 출력 | 구현 | 노출 | 근거 |
|---|---|---|---|---|---|
| `get_context` | `Actor` | `ContextOut`: `now`(KST), `is_test_clock: bool`, `actor: User`, `room: Room \| None`, `rooms: List[Room]`(접근 가능한 방), `trips: List[TripSummary]` | 김재원 | 노출 | LLM이 테스트 시각·현재 사용자·방을 알아야 "오늘·내일·17시"를 날짜로 바꾼다 |
| `list_room_members` | `Actor` + `room_id: str`(필수), `name_query: str \| None` | `MembersOut`: `members: List[User]` | 김재원 | 노출 | "민수" → `u_minsu`. 방 구성원만 조회 가능 |
| `search_reservations` | `Actor` + `query: str` | `ListReservationsOut` (기존) | 김재원 | 노출 | 기존 `store_tools.search_reservations`를 계약에 올림. 같은 이름 후보는 날짜·업체로 구분 |
| `complete_draft` | `Actor` + `draft_id: str`, `answers: Dict[str, Any]`, `evidence: str`(사용자 답변 원문), `conversation_id: str \| None` | `DraftOut` | 김재원 | 노출 | 4.1(3) 누락 보완. 답으로 채운 값의 출처는 `user_answer` |
| `list_drafts` | `Actor` + `conversation_id: str \| None` | `DraftListOut`: `drafts: List[DraftSummary]` | 김재원 | 노출 | 보완할 초안을 고를 때. 초안 여러 개가 섞이지 않게 |
| `discard_draft` | `Actor` + `draft_id: str`, `reason: str` | `DraftOut` | 김재원 | 노출 | 잘못 판독한 초안 버리기 |
| `test_set_clock` | `Actor` + `at: datetime \| None`(None이면 실제 시각) | `TestControlOut` | 김재원 | **배포 비노출**(로컬 테스트 전용) | 4.1 시각 진행. 바꾼 뒤 스케줄러 1회 실행 |
| `test_reset` | `Actor` + `scenario: Literal["4.1", "5.x", "5.1.3"]` | `TestControlOut` | 김재원 | **배포 비노출**(로컬 테스트 전용) | 초기 상태 세 종류 (R01 없는 4건 / R01 있는 5건 / 5건 + 같은 방 다른 여행 예약 R07 = 6건) |
| `test_run_due_tasks` | `Actor` | `TestControlOut` + `tasks: List[WaitTask]` | 김재원 | **배포 비노출**(로컬 테스트 전용) | 5.3.2 "같은 시각 두 번 실행"을 화면에서 재현 |
| `test_inject_event` | `MockEventIn` (기존) | `ReservationOut` | 김재원 | **배포 비노출**(로컬 테스트 전용) | 기존 `inject_mock_event`의 이름만 바꿈 |
| `test_switch_user` | `Actor` + `user_id: str` | `TestControlOut` | 김재원 | **보류** | 결정 1(actor_id)이 B안일 때만. R1 진단 후 |
| `debug_request_info` | `Actor` | 받은 헤더·인자 그대로 | 박창현 | **삭제됨** | 코드·`MCP_DEBUG_TOOL` 옵션 모두 제거. 설정이 남아 있어도 켜지지 않는다 |

**`test_*` 규칙(2차 반려 대응)**: 배포 MCP(tools/list)에는 등록하지 않아 호출할 수도 없다. 핸들러는 로컬 테스트의 직접 호출에만 쓴다. 설명 첫머리에 "[심사용 테스트 기능]"을 붙이고, 응답의 `record`에 테스트 조작임을 남긴다. 실제 서비스 기능과 섞이지 않게 지시문에서도 "사용자가 요청할 때만" 부르게 한다.

### 새 모델

```python
class TripSummary(BaseModel):
    trip_id: str
    room_id: Optional[str]
    reservation_ids: List[str]
    reservation_names: List[str]

class ContextOut(ToolResult):
    now: Optional[datetime] = None
    is_test_clock: bool = False
    actor: Optional[User] = None
    room: Optional[Room] = None
    rooms: List[Room] = []
    trips: List[TripSummary] = []

class MembersOut(ToolResult):
    members: List[User] = []

class DraftSummary(BaseModel):
    draft_id: str
    name: str                       # 예약명(판독값)
    missing_fields: List[str]
    created_at: datetime

class DraftOut(ToolResult):
    draft_id: Optional[str] = None
    reservation_draft: Optional[Reservation] = None
    missing_fields: List[str] = []
    needs_confirmation: List[str] = []   # 모델 판독 값 중 사용자 확인이 필요한 항목 (기한·금액)
    ready_to_save: bool = False          # missing_fields·needs_confirmation 둘 다 비면 True

class DraftListOut(ToolResult):
    drafts: List[DraftSummary] = []

class TestControlOut(ToolResult):
    now: Optional[datetime] = None
    actor_id: Optional[str] = None
    message: str = ""
```

---

## 2. 기존 도구·모델 변경

| 대상 | 변경 | 구현 | 근거 |
|---|---|---|---|
| `ExtractIn` | `file_path: str` → `file_path: Optional[str]`, **`text: Optional[str]` 추가**, `text_origin: Literal["user_text", "model_transcription"] = "user_text"`, `conversation_id: Optional[str]`. `file_path`와 `text` 중 **정확히 하나**만 (validator) | 김재원 | 결정 2·4 |
| `ExtractOut` | **`draft_id: Optional[str]`**, `needs_confirmation: List[str]` 추가. 누락이 있어도 초안을 버리지 않고 보관한 뒤 `draft_id`를 돌려준다 | 김재원 | 4.1(3) 전체 흐름 |
| `SaveReservationIn` | `reservation` → `Optional`, **`draft_id: Optional[str]` 추가** (둘 중 하나). `draft_id`로 저장할 때는 `ready_to_save`가 아니면 `MISSING_INFO` | 김재원 | 보완 후 최초 저장 |
| `SourceKind` | **`USER_ANSWER = "user_answer"`**, **`MODEL_TRANSCRIPTION = "model_transcription"`**, `TEXT = "text"`(사용자가 붙여 넣은 확인서 글) 추가 | 김재원 | 결정 3·4 |
| `FeeTier` | **`source: Optional[Source] = None`** 추가 (구간의 기한·수수료 근거) | 김재원 | 결정 3: 출처는 취소 기한·수수료에만 |
| `Policy` | **`reduce_person: Optional[ReducePersonRule]`**, `reduce_person_registered: bool = True` 추가 | 김재원 | D표: 인원 감소 기한 구현 |
| `ReducePersonRule` (신규) | `tiers: List[FeeTier]` (감소 기한별 1인당 수수료·환불) | 김재원 | 〃 |
| `OptionKind` | **`REDUCE_HEADCOUNT = "reduce_headcount"`** 추가 (`headcount`, `at` 사용) | 김재원 | 〃 |
| `DecisionDeadline.kind` | `"reduce_person"` 추가 | 김재원 | 〃 |
| `ImpactOut` | **`ordered_decisions: List[ImpactDecision]`** 추가 — 같은 여행 예약의 결정을 권장 시각 순으로 (`reservation_id`, `name`, `kind`, `last_wait_at`, `deadline_at`) | 김재원 | 5.1.3 "체험 먼저, 숙소는 내일" |
| `ToolSpec` | **`exposed: bool = True`** 추가. `build_server()`는 `exposed=True`만 MCP에 등록, 테스트는 전부 그대로 | 김재원 (완료) | P0-2-1 |
| `ToolSpec.description` | 노출 도구 전부 다시 씀 ("언제 부르는지 · 무엇을 돌려주는지 · 쓰면 안 되는 경우") | 김건 초안 → 김재원 승인 | B-9, P0-2-4 |
| `Actor` docstring | "actor_id는 웹 세션의 현재 사용자로만" → **R1 진단 후 문구 확정**. 임시로 "빌더 배포에서는 서버가 `BUILDER_ACTOR_ID`로 덮어쓴다" | 김재원 | 결정 1 |

---

## 3. 노출 / 숨김 (`exposed`)

| 노출 | 숨김 (`exposed=False`) |
|---|---|
| `extract_reservation`, `complete_draft`, `list_drafts`, `discard_draft`, `save_reservation`, `correct_reservation` | `parse_event` (이벤트 해석은 내부) |
| `get_reservation`, `list_reservations`, `search_reservations`, `move_reservation`, `record_reservation_action` | `check_duplicate` (`save_reservation`이 검사) |
| `get_context`, `list_room_members` | `run_due_wait_tasks`, `retry_wait_task` (스케줄러 내부) |
| `record_attendance`, `get_attendance`, `set_condition`, `get_conditions` | `set_buffer_minutes` (결정 6) |
| `calc_last_wait`, `calc_cost`, `compare_options`, `calc_impact`, `calc_travel_feasibility`, `recommend_decision_time`* | `inject_mock_event` (`test_inject_event`로 대체) |
| `create_wait_task`, `list_wait_tasks`, `end_wait_task`, `send_card`, `send_message` | `lookup_travel_time`* (`calc_travel_feasibility`가 내부에서 부름) |
| | `test_set_clock`, `test_reset`, `test_run_due_tasks`, `test_inject_event` (2차 반려 대응: 배포 비노출) |

\* 김건이 빌더에서 써 보고 최종 판단. `recommend_decision_time`은 노출 시 "가정값"을 반드시 밝힌다.

노출 32개 + (B안이면) `test_switch_user`. Agent 카드의 도구 수 한도(김건 확인)를 넘으면 `list_drafts`·`discard_draft`·`get_conditions`부터 숨긴다.

---

## 4. 반영 순서와 완료 기준

1. 이 문서 공유 → 김건·박창현 이의 없으면 확정
2. `contracts/` 한 PR: 모델·입출력·`TOOL_SPECS` 등록(핸들러가 없는 새 도구는 임시로 `TOOL_FAILURE`("준비 중")을 돌려주는 자리만 만들어 `server.py`의 "핸들러 없는 도구" 검사를 통과시킴)
3. `python scripts/gen_tools.py doc`으로 `docs/tools.md` 갱신
4. `test_contracts` 포함 pytest 전체 통과
5. 병합 후 각자 핸들러 구현 → R2에 포함

**완료 기준**: PR 병합, pytest 통과, `docs/tools.md`가 코드와 일치, 이 문서의 표와 `TOOL_SPECS`가 일치.
