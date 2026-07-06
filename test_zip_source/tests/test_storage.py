from src.models import TaskCreate
from src.storage import TaskStorage


def test_create_and_get():
    storage = TaskStorage()
    task = storage.create(TaskCreate(title="Write tests"))
    assert task.id == 1
    assert storage.get(1).title == "Write tests"


def test_delete():
    storage = TaskStorage()
    task = storage.create(TaskCreate(title="Temp"))
    assert storage.delete(task.id) is True
    assert storage.get(task.id) is None
