from datetime import timedelta

from engine.retries import PermanentError, RetryPolicy

POLICY = RetryPolicy(max_attempts=3, base_seconds=1.0, max_seconds=5.0)


def test_delay_ceiling_doubles_then_caps() -> None:
    ceilings = [POLICY.delay(attempt, rand=lambda: 1.0) for attempt in range(1, 6)]

    assert ceilings == [timedelta(seconds=s) for s in (1, 2, 4, 5, 5)]


def test_delay_is_jittered_below_the_ceiling() -> None:
    assert POLICY.delay(3, rand=lambda: 0.0) == timedelta(0)
    assert POLICY.delay(3, rand=lambda: 0.5) == timedelta(seconds=2)


def test_retries_until_max_attempts() -> None:
    error = RuntimeError("flaky")

    assert POLICY.should_retry(1, error)
    assert POLICY.should_retry(2, error)
    assert not POLICY.should_retry(3, error)


def test_permanent_errors_are_never_retried() -> None:
    assert not POLICY.should_retry(1, PermanentError("bad input"))
