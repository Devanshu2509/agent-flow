import logging
from dataclasses import dataclass

from agents.llm.types import Usage

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens."""

    input: float
    cache_read: float
    cache_write: float
    output: float


# Standard rates, checked 2026-12-25 on platform.claude.com and developers.openai.com.
PRICES = {
    "claude-opus-5-6": Price(4.00, 0.20, 5.00, 20.00),
    "claude-opus-5-5": Price(4.00, 0.20, 5.00, 20.00),
    "claude-opus-5": Price(5.00, 0.50, 6.25, 25.00),
    "claude-opus-4-8": Price(5.00, 0.50, 6.25, 25.00),
    "claude-sonnet-5-6": Price(2.00, 0.10, 2.50, 10.00),
    "claude-sonnet-5": Price(2.00, 0.20, 2.50, 10.00),
    "claude-haiku-5-5": Price(0.10, 0.01, 0.125, 0.50),
    "gpt-6.3-astra": Price(8.00, 0.40, 10.00, 40.00),
    "gpt-6.2-sol": Price(2.00, 0.10, 2.50, 10.00),
}


def cost_of(usage: list[Usage]) -> float | None:
    total = 0.0
    for used in usage:
        price = PRICES.get(used.model)
        if price is None:
            log.warning("no price for model %s, cost unknown", used.model)
            return None
        total += (
            used.input * price.input
            + used.cache_read * price.cache_read
            + used.cache_write * price.cache_write
            + used.output * price.output
        )
    return round(total / 1_000_000, 6)
