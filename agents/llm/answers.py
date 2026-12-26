from pydantic import BaseModel, ValidationError

from agents.llm.types import AssistantMessage, Message, NoAnswer, Reply, UserMessage
from engine.tools import describe


class WrongShape(Exception):
    pass


def read_answer[Answer: BaseModel](reply: Reply, shape: type[Answer]) -> Answer:
    if reply.stop == "bad_schema":
        raise WrongShape("the model couldn't fit its answer to the schema")
    if reply.stop != "done":
        raise NoAnswer(f"{reply.model} stopped early: {reply.stop}")
    try:
        return shape.model_validate_json(reply.text)
    except ValidationError as error:
        raise WrongShape(describe(error)) from error


def ask_again(messages: list[Message], reply: Reply, problem: str) -> list[Message]:
    # A bad_schema reply can be cut short, so it's dropped and the same request sent again.
    if reply.stop == "bad_schema" or not reply.text:
        return messages
    correction = f"That answer didn't fit the schema. {problem}. Try again."
    return [*messages, AssistantMessage(turn=reply.turn()), UserMessage(text=correction)]
