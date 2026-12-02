"""전달 채널 어댑터 인터페이스와 현황.

구현됨 : 캘린더(.ics) - mcp_server.delivery.ics, 웹 `/api/calendar*.ics`
계획   : 카카오 알림 - 인터페이스와 목업만 있다. 실제 카카오 API 를 호출하지 않으며 어떤 메시지도 보내지 않는다.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Literal

Status = Literal["implemented", "planned"]


@dataclass(frozen=True)
class DeliveryResult:
    channel: str
    delivered: bool
    detail: str


class DeliveryAdapter(ABC):
    """사용자에게 알림·일정을 전달하는 채널. 새 채널은 이 인터페이스만 구현하면 된다."""
    channel: str
    label: str
    status: Status

    @abstractmethod
    def send(self, user_id: str, title: str, body: str) -> DeliveryResult: ...

    def info(self) -> dict:
        return {"channel": self.channel, "label": self.label, "status": self.status,
                "status_label": STATUS_LABELS[self.status]}


STATUS_LABELS = {"implemented": "구현됨", "planned": "계획"}


class CalendarAdapter(DeliveryAdapter):
    channel, label, status = "calendar_ics", "캘린더(.ics) 내보내기", "implemented"

    def send(self, user_id: str, title: str, body: str) -> DeliveryResult:
        # .ics 는 사용자가 내려받는 방식이라 서버가 밀어 보내지 않는다.
        return DeliveryResult(self.channel, False, "웹의 캘린더 내려받기 버튼으로 제공합니다.")


@dataclass
class KakaoMockAdapter(DeliveryAdapter):
    """카카오 알림 목업. 호출 기록만 메모리에 남기고 외부로 아무것도 보내지 않는다."""
    channel = "kakao"
    label = "카카오 알림"
    status = "planned"
    attempts: list = field(default_factory=list)

    def send(self, user_id: str, title: str, body: str) -> DeliveryResult:
        self.attempts.append((user_id, title, body))
        return DeliveryResult(self.channel, False, "계획 단계: 실제 카카오 연동이 없어 발송하지 않았습니다.")


def channels() -> list[dict]:
    return [CalendarAdapter().info(), KakaoMockAdapter().info()]
