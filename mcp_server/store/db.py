"""DB 접근 (SQLite 가정). TODO(팀원2): 스키마·초기화(seed 적재)·트랜잭션."""
from __future__ import annotations


def init_db(path: str = "data.db") -> None:
    raise NotImplementedError("init_db")


def reset_to_seed() -> None:
    """contracts.seed 기준으로 초기화 (웹 테스트 도구에서 호출)."""
    raise NotImplementedError("reset_to_seed")
