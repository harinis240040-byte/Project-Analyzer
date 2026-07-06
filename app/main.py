from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.routers import analyze, viva

app = FastAPI(
    title="Project Submission AI Analyzer with Proctored Live Viva",
    description=(
        "Analyzes a student's ZIP submission, suggests catalog skills, generates "
        "interview questions, runs a proctored live viva, and returns a combined "
        "evaluation + integrity report."
    ),
    version="1.0.0",
)

app.include_router(analyze.router, tags=["submission-analysis"])
app.include_router(viva.router, tags=["viva-proctoring"])


@app.exception_handler(ValueError)
async def value_error_handler(request: Request, exc: ValueError):
    # Catch-all safety net for any ValueError-derived exception (e.g. Pydantic
    # validation edge cases) that isn't already turned into an HTTPException.
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/")
async def root():
    return {
        "service": "Project Submission AI Analyzer with Proctored Live Viva",
        "endpoints": [
            "POST /analyze-submission",
            "POST /viva-session/start",
            "POST /viva-session/event",
            "POST /viva-session/end",
            "GET /health",
        ],
        "docs": "/docs",
    }
