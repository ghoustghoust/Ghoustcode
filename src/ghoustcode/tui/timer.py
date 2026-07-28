"""ElapsedTimer：响应计时指示（Imagining… (Ns) → Done in Ns）。"""

from __future__ import annotations

from time import monotonic

from textual.widgets import Static


class ElapsedTimer(Static):
    """自请求发出即计时，每秒刷新已用秒数；结束后定型显示总耗时。"""

    def __init__(self) -> None:
        super().__init__("")
        self._started_at: float | None = None
        self._interval = None

    def start(self) -> None:
        self.stop(finalize=False)
        self._started_at = monotonic()
        self.update("Imagining… (0s)")
        self._interval = self.set_interval(1.0, self._tick)

    def _tick(self) -> None:
        if self._started_at is not None:
            self.update(f"Imagining… ({self._elapsed()}s)")

    def stop(self, finalize: bool = True) -> None:
        if self._interval is not None:
            self._interval.stop()
            self._interval = None
        if self._started_at is not None:
            if finalize:
                self.update(f"Done in {self._elapsed()}s")
            self._started_at = None

    def reset(self) -> None:
        self.stop(finalize=False)
        self.update("")

    def _elapsed(self) -> int:
        return int(monotonic() - (self._started_at or monotonic()))
