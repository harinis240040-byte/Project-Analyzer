# Simple Task Tracker

A minimal FastAPI CRUD service for managing tasks in memory.

## Endpoints
- `GET /tasks` — list all tasks
- `POST /tasks` — create a task
- `GET /tasks/{task_id}` — fetch a single task
- `DELETE /tasks/{task_id}` — delete a task

## Run
```
pip install -r requirements.txt
uvicorn src.main:app --reload
```

## Outcomes
1. Implement full CRUD operations for tasks
2. Use FastAPI with Pydantic models for validation
3. Cover the storage layer with unit tests
