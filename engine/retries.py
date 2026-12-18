import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta


class PermanentError(Exception):
    pass


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_seconds: float = 1.0
    max_seconds: float = 60.0

    def should_retry(self, attempt: int, error: BaseException) -> bool:
        return attempt < self.max_attempts and not isinstance(error, PermanentError)

    def delay(self, attempt: int, rand: Callable[[], float] = random.random) -> timedelta:
        ceiling = min(self.max_seconds, self.base_seconds * 2 ** (attempt - 1))
        return timedelta(seconds=rand() * ceiling)
