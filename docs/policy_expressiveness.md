# 취소 규정 표현력 점검

`contracts.models.Policy` 가 실제 취소 규정을 얼마나 담을 수 있는지 점검한 결과다.

| 규정 형태 | 점검 전 | 현재 | 비고 |
|---|---|---|---|
| 정액 수수료 | 가능 (`FeeTier.fee_krw`) | 가능 | 기존 데이터 그대로 유효 |
| 퍼센트 수수료 | 불가 | 가능 (`FeeTier.fee_percent`, 0~100) | `fee_krw` 와 `fee_percent` 중 정확히 하나만 지정 |
| 다단계 구간 | 가능 (`cancel`/`change` 가 목록) | 가능 | 구간마다 `deadline` 까지 적용. 정각은 다음 구간 |
| 주말·성수기 차등 | 불가 | 최소 지원 (표시용 `Policy.rate_class`) | 아래 참고 |
| 인원 추가 규정 미확인 | 구분 불가 | `Policy.add_person_registered=False` | 아래 참고 |

## 퍼센트 수수료

- 수수료 = 예약 금액 x 퍼센트, 원 단위 미만 절사 (`FeeTier.fee_for`).
- 예약 금액(`amount_krw`)이 없으면 수수료를 만들지 않는다 (0원으로 대체 금지). 기한(마감·권장 처리 시각)은 그대로 계산하고,
  `missing_info` 에 "예약 금액 (비율 수수료 계산)" 을 싣는다. `compare_options`·`calc_cost` 는 해당 선택지를 계산 불가로 처리한다.
- 0% 는 무료 구간으로 본다 (`FeeTier.is_free`).
- 적용 위치: `calc/deadlines` (`_cancel_decision`, `fee_at`), `calc/options`, `calc/tools.calc_cost`, `store` 알림의 무료 구간 판별.
  `impact` 는 구간 기한만 사용하므로 코드 변경 없이 새 구간 형태를 따른다.

## 다단계 구간

이미 `Policy.cancel`·`change` 가 `FeeTier` 목록이라 단계 수 제한이 없다. 마지막 구간 이후는 수수료를 만들지 않고
"마지막 구간 이후의 취소 수수료" 확인 필요로 표시한다 (기존 동작). 퍼센트와 정액을 구간별로 섞어도 된다.

## 주말·성수기 차등 (최소 구조)

- 차등은 이용일에 따라 달라지는 규정이다. 예약은 이용일이 정해져 있으므로, 추출 시점에 그 예약에 해당하는 구간을
  골라 `cancel` 에 담는 방식으로 표현한다. 계산 엔진은 날짜 유형을 따로 판단하지 않는다.
- 어떤 요금 구분을 적용했는지는 `Policy.rate_class` (예: "주말", "성수기") 에 문자열로 남긴다. 표시·근거용이며 계산에는 쓰지 않는다.
- 추출기(`extract/parser`)가 주말·성수기 표를 읽어 구간을 고르는 기능은 이번 범위에 넣지 않았다. 확인서에 차등 표가 있으면
  구간을 하나로 정할 수 없으므로 기존처럼 미등록(`registered=False`)으로 두는 편이 안전하다.

## 인원 추가 규정 미확인 (`add_person_registered`)

- 이전에는 인원 추가 규정을 읽지 못해도 `registered=True`, `add_person=None` 이라 "인원 추가 불가"로 오해할 수 있었다.
- 현재: 확인서에 인원 추가 구역이 있는데 값을 못 읽었으면(추출 `missing` 에 `policy.add_person*`) `add_person_registered=False`.
  - `calc_deadlines`: 인원 추가 결정을 `MISSING_INFO`("인원 추가 규정") 로 돌려준다. 기한은 만들지 않는다.
  - `compare_options`: 인원 증가 선택지는 "미확인"으로 계산 불가 처리한다.
- `add_person=None` 이면서 `add_person_registered=True` 는 "그런 규정이 없는 예약" 이며 인원 추가 결정을 만들지 않는다 (기존 동작).
- `registered` 와 분리한 이유: `registered=False` 는 취소 계산 전체를 막는다. 취소 규정은 읽었는데 인원 추가만 못 읽은 경우에
  취소 기한까지 막지 않기 위해서다.

## 하위호환

- 새 필드는 모두 기본값이 있다 (`fee_percent=None`, `add_person_registered=True`, `rate_class=None`).
- `FeeTier.fee_krw` 는 `Optional[int]` 가 되었다. 기존처럼 `fee_krw=` 만 주면 동일하게 동작한다. 퍼센트 구간에서는 `None` 이므로
  직접 읽지 말고 `fee_for(amount_krw)` 를 쓴다.
