from fastapi import FastAPI, HTTPException
from src.models import Task, TaskCreate
from src.storage import TaskStorage

app = FastAPI(title="Simple Task Tracker")
storage = TaskStorage()


@app.get("/tasks")
def list_tasks():
    return storage.list_all()


@app.post("/tasks", response_model=Task)
def create_task(task_in: TaskCreate):
    return storage.create(task_in)


@app.get("/tasks/{task_id}", response_model=Task)
def get_task(task_id: int):
    task = storage.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@app.delete("/tasks/{task_id}")
def delete_task(task_id: int):
    if not storage.delete(task_id):
        raise HTTPException(status_code=404, detail="Task not found")
    return {"status": "deleted"}
