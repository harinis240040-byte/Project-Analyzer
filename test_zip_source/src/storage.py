from src.models import Task, TaskCreate


class TaskStorage:
    """In-memory task store keyed by auto-incrementing id."""

    def __init__(self):
        self._tasks: dict[int, Task] = {}
        self._next_id = 1

    def list_all(self) -> list[Task]:
        return list(self._tasks.values())

    def create(self, task_in: TaskCreate) -> Task:
        task = Task(id=self._next_id, **task_in.model_dump())
        self._tasks[task.id] = task
        self._next_id += 1
        return task

    def get(self, task_id: int) -> Task | None:
        return self._tasks.get(task_id)

    def delete(self, task_id: int) -> bool:
        return self._tasks.pop(task_id, None) is not None
