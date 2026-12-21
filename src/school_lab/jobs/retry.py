import random
from asyncio import sleep
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    jitter: Callable[[], float] = lambda: random.uniform(0, 0.2)

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("Требуется хотя бы одна попытка")

    async def pause(self, attempt: int) -> None:
        await sleep(0.5 * 2 ** (attempt - 1) + self.jitter())
