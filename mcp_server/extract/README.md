# extract — 예약 자료 분석 (담당: 김건)

| 도구 | 입력 | 하는 일 | 관련 |
|---|---|---|---|
| `extract_reservation` | `file_path` (txt·md·pdf·png·jpg) | 확인서 → 예약 초안 + 근거 + `missing_fields` | T01 T02 T03 T04 T17 |
| `parse_event` | `event_id`, `payload` | 모의 예약 이벤트·변경 통지 → 예약 초안 (위치 `unassigned`, `simulated`) | T05 T06 T17 |

## 동작 원칙

- **해석은 규칙(정규식)으로만 한다.** 같은 입력이면 항상 같은 초안이 나온다 (T28).
- **확인서에 없거나 애매한 값은 채우지 않는다.** `missing_fields` 에 남기고 이유는 `source.evidence` 의 `[확인 필요]` 줄에 적는다.
  - 가려진 값(`[읽을 수 없음]`), 상대 날짜(내일·오늘), 연도가 없거나 여러 개인 날짜, 같은 항목의 서로 다른 값, 1인당인지 불명확한 추가 요금
- **취소 규정이 하나라도 불완전하면 `policy.registered=False`.** 읽은 구간은 남긴다 → 사용자가 빠진 값만 정정하면 된다.
- 인원 추가는 **'보장'이 명시된 경우만** `guaranteed_until` 을 둔다.
- `ok=False` 면 초안 없음(파일 문제·이용일 없음). `ok=True` 라도 `missing_fields` 가 있으면 저장 전에 사용자에게 묻는다.
- `dedupe_key` = `contracts.dedupe.reservation_key(예약번호 또는 파일 해시)`. 중복·충돌·변경 판정은 `check_duplicate`(store).
- 허용 폴더 밖의 파일은 읽지 않는다. 기본은 `uploads/` 뿐이며, 환경변수 `EXTRACT_ALLOWED_DIRS`(경로 구분자로 여러 개), `reader.allowed_dirs(extra=...)`, `reader.load_document(path, extra_dirs=...)` 로 폴더를 **추가**할 수 있다(대체 아님). 허용 범위 = 항상 `uploads/` + 환경변수 추가분 + 인자 추가분. 환경변수로 특정 폴더만 허용하던 배포도 이제 `uploads/` 가 함께 열린다. `testdata/`·`tests/` 는 기본 허용이 아니다.
- '12/11 18:00 **이후** 취소: 30,000원' 처럼 기한 뒤 구간은 구간으로 저장하지 않고 `policy.cancel` 을 missing(불완전, `registered=False`)으로 남긴다. ('전까지' 구간으로 저장하면 뜻이 뒤집힌다.)
- 이용 기간의 시각이 둘이면(`15:00 ~ 11:00`) 앞은 `use_time`, 뒤는 `use_end_time`(체크아웃). 셋 이상이면 정하지 않고 `use_time` 을 missing 으로 남긴다.

## 이미지

`reader.set_transcriber(fn, name)` 로 전사 백엔드를 연결한다 (빌더·모델 확정 후, 12/4 이후).
백엔드는 '보이는 글자만 그대로' 옮겨 적고(`reader.TRANSCRIBE_PROMPT`), 결과는 파일 SHA256 + 백엔드 + 프롬프트 버전으로 `.cache/` 에 캐시한다.
실패·빈 결과는 캐시하지 않는다. 연결 전(운영 모드)에는 이미지 입력이 `tool_failure` 로 답한다 — 이 확장 지점(`set_transcriber`)만 남기고 실제 모델은 연결하지 않았다.

**테스트 모드**: `EXTRACT_FIXTURE_MODE=1` 로 명시적으로 켠 경우에만, 백엔드가 없을 때 `testdata/R01/` 동봉 PNG 3종을 바이트(SHA256) 대조해 같은 내용의 글자(`fixture.py`)를 돌려준다. 동봉본이 아닌 이미지는 여전히 오류. 백엔드가 연결돼 있으면 백엔드가 우선한다.

## 테스트 확인서 형식 (정우진 님과 합의할 안)

```
예약번호: STAY-2026-0001
상품명: 제주 숙소
업체: 제주바다스테이
이용 기간: 2026-12-20 ~ 2026-12-22        (체험·식당은 '이용 일시: 2026-12-21 10:00')
예약 인원: 2명
결제 금액: 240,000원
최소 참여 인원: 3명                         (해당 시)
허용 도착 마감: 18:40                       (식당 해당 시)
- 2026-12-10 18:00 전까지 취소: 무료
- 2026-12-11 18:00 전까지 취소: 수수료 30,000원
- 2026-12-11 15:00 전까지 1명 추가 보장 (1인당 30,000원)
```

- 날짜에는 **연도 포함**, 시각은 24시간제(KST). 표(PDF)도 같은 문구면 읽는다.
- 같은 내용의 이미지·PDF·텍스트 버전, 그리고 파일마다 **기대 추출 결과(정답)** 를 함께 둔다.
- 경계 사례: 무료 취소 날짜 가림(T03), 같은 예약번호·다른 금액(T04), 인원 추가 마감만 바뀐 변경본(T17).

## 계약(contracts) 변경 요청 (팀장 검토)

1. 이용일이 없어도 부분 초안을 돌려줄 수 있게 (`use_date` Optional 또는 별도 ReservationDraft)
2. 필드별 근거 (`Source.evidence` 가 예약당 문자열 하나 → 지금은 `[필드] 원문` 줄로 합쳐 둠)
3. `ExtractOut.warnings` (빠짐과 애매함 구분. 지금은 evidence 의 `[확인 필요]` 줄)

## 정식 테스트 자료(testdata/) 지원 — 12/1 추가
- 콜론 없는 PDF 표기('예약 ID R02', '이용 일시 …', '예약 총액 …')는 값이 숫자·날짜로 시작하는 라벨만 읽는다.
- 구역 제목을 인식한다: '취소 조건' 아래 날짜가 있는 줄은 '취소'라는 말이 없어도 구간('이후 수수료 …')으로 본다.
  '취소 조건 미등록'이면 registered=False 이고 missing_fields 에 policy.cancel 을 남긴다(R04·R05).
- '인원 추가' 구역이 여러 줄이면 묶어서 읽는다. '세 번째 인원 … 추가 보장' = 한 명 추가 → '추가 요금' 금액을 그 한 명의 요금으로 본다.
- 예약명 라벨이 없으면 제목 줄('제주 체험 예약 확인서')의 앞부분을 쓴다.
- '예약 ID'는 external_ref 로 읽는다 → 같은 예약 판정(T04)에 쓰인다. 초안 id 는 계속 'DRAFT-…'.
- PDF 페이지 테두리로 생기는 '칸 하나짜리 표'는 무시한다.
- 결과: R01~R05 모두 seed 값과 일치 (tests/test_extract.py::test_official_testdata_matches_seed).

## parse_event 모의 연동 업체
- 시나리오 이벤트(seed.EVENTS[0])에는 예약번호만 있다. simulated=true 이벤트에 한해, 비어 있는 상세(이름·이용일)를
  모의 연동 업체 목록(seed.R06_AFTER_IMPORT)에서 채운다. 채운 항목은 실행 기록 after.filled_from_mock_provider 에 남긴다.
- 실제 연동 이벤트(simulated=false)는 절대 모의 값으로 채우지 않는다.

## 웹 업로드(web/materials.py)와 맞춰야 할 점 — 정우진 님 확인 필요
- 업로드 파일을 시스템 임시 폴더에 두면 extract 허용 폴더 밖이라 거부된다 → 임시 폴더를 ROOT/uploads 아래에 만들도록 제안.
- 이미지 판독기 연결(12/4) 전에는 PNG 가 tool_failure 이므로, 시험 모드에서는 동봉 자료 대조로 넘어가도록 제안.
- 제안 diff 는 PR 설명에 첨부. 적용하면 전체 테스트 통과(검증함).

## 이미지 확인서 판독 (12/2 추가, vision.py)
- `.env` 에 EXTRACT_VISION_PROVIDER(openai·anthropic·gemini), EXTRACT_VISION_MODEL, LLM_API_KEY 셋이 다 있을 때만 켜진다. 하나라도 없으면 이미지는 지금처럼 "텍스트·PDF로 올려 주세요"로 거부한다.
- 판독기는 보이는 글자만 옮겨 적고(temperature 0), 값 해석은 기존 규칙(parser.py)이 한다. 같은 이미지는 SHA256 캐시로 같은 글자를 다시 쓴다 → 재실행해도 같은 결과.
- 외부 호출 실패나 빈 결과는 실패로 알리고 캐시하지 않는다. 테스트는 외부 API 를 부르지 않는다(tests/test_extract_vision.py 는 HTTP 응답을 흉내 냄).

## 시나리오 테스트 T01~T04·T17 (tests/scenarios/extract_cases.py)
- 추출 → 팀 저장 도구(save/check_duplicate/correct) → 계산(calc_last_wait)까지 실제 도구로 잇는다.
- 이미지는 tests/extract_samples/png_*.txt (testdata PNG 를 사람이 옮겨 적은 글자)를 돌려주는 고정 판독기로 검증한다.
- T17 변경 확인서: testdata/R01/updated-confirmation.txt (인원 추가 마감 15:00 → 17:00).
- 참고: 현재 check_duplicate 는 '유효한 변경(UPDATE)'을 따로 판정하지 않고 CONFLICT 로 돌려준다. T17 은 같은 예약으로 찾은 뒤 correct_reservation 으로 갱신하는 흐름으로 검증했다. UPDATE 자동 판정이 필요하면 store 쪽과 협의.
