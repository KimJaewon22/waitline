"""대기 작업 스케줄러. TODO(팀원2): contracts.clock.now() 기준으로 run_at 도래 작업 실행."""
from __future__ import annotations


def tick() -> None:
    """현재 시각(clock)에 도래한 WaitTask 를 처리한다. 시각 변경 시 즉시 호출 가능해야 한다."""
    raise NotImplementedError("tick")
