import time

from waiting_room_app.application.ports import Clock


class SystemClock(Clock):
    def now_ms(self) -> int:
        return int(time.time() * 1000)
