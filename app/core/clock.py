from datetime import datetime, timezone
from typing import Protocol

from typing import runtime_checkable

#Protocol 是 Python 提供的一个类型系统工具，用于定义协议（Protocol）

@runtime_checkable
class Clock(Protocol):      #定义一个获取时间的接口规范
    def now(self) -> datetime:
        ...


class SystemClock:      #获取真实的系统时间
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class FixedClock:       #模拟时间
    def __init__(self, fixed_now: datetime):
        self.fixed_now = fixed_now

    def now(self) -> datetime:
        return self.fixed_now
