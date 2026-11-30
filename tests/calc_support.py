"""calc 시나리오 테스트 공용 픽스처. 매 테스트마다 seed 기준 데이터·기준 시각으로 초기화한다."""
from datetime import datetime

import pytest

from contracts import clock, seed
from mcp_server.calc import data


@pytest.fixture
def ds():
    clock.set_now(seed.BASE_TIME)
    source = data.reset()
    yield source
    clock.reset()
    data.set_data_source(None)


def kst(month, day, hour, minute=0, second=0):
    return datetime(2026, month, day, hour, minute, second, tzinfo=clock.KST)
