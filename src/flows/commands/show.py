"""`review show`: each round of a task, and each finding's path to its decision."""

import json
import shutil

from flows import task_records
from flows.commands.refusal import Refusal
from flows.review import decisions, render
from flows.review.contracts import ContractError

__all__ = ["show"]


def show(task_id: str, kind: str | None, round_no: int | None, as_json: bool) -> int:
    try:
        history = decisions.task_history(task_records.show(task_id), kind, round_no)
    except (task_records.TasksError, ContractError) as error:
        raise Refusal(f"cannot read {task_id}: {error}") from error
    if as_json:
        print(json.dumps(history, ensure_ascii=False, indent=2))
    else:
        print(render.render_history(history, width=shutil.get_terminal_size((100, 0)).columns), end="")
    return 0
