import json
from typing import Annotated, Any

from pydantic import AfterValidator

from engine.events import Json


def storable(value: Any) -> Any:
    """Postgres can't store NUL characters, half emoji or NaN, though JSON lets them through."""
    waiting = [value]
    while waiting:
        item = waiting.pop()
        if isinstance(item, str):
            if "\x00" in item or any("\ud800" <= letter <= "\udfff" for letter in item):
                raise ValueError("contains characters that can't be stored")
        elif isinstance(item, dict):
            waiting += [*item.keys(), *item.values()]
        elif isinstance(item, list):
            waiting += item
    try:
        json.dumps(value, allow_nan=False)
    except (ValueError, RecursionError):
        raise ValueError("contains a number or nesting that can't be stored") from None
    return value


Text = Annotated[str, AfterValidator(storable)]
Input = Annotated[Json, AfterValidator(storable)]
