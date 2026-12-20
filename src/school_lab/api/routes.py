from fastapi import APIRouter, HTTPException, Request, Response

from school_lab.api.auth import User
from school_lab.api.schemas import (
    AnalysisRequest,
    JobResponse,
    Receipt,
    SubmissionRequest,
)
from school_lab.api.utils import accessible, is_ready, require_jobs_ready
from school_lab.jobs.models import AnalysisJob
from school_lab.models import AnalysisContext, AnalysisReport

router = APIRouter()


@router.get("/health/live")
async def live():
    return {"status": "live"}


@router.get("/health/ready")
async def ready(request: Request):
    if not await is_ready(request.app.state):
        raise HTTPException(503, "unavailable")
    return {"status": "ready"}


@router.post(
    "/submissions",
    status_code=201,
    response_model=Receipt,
    responses={200: {"model": Receipt}},
)
async def accept(
    request: Request, response: Response, user: User, body: SubmissionRequest
):
    if user.role != "student" or user.user_id != body.student_id:
        raise HTTPException(403)
    if body.assignment_id not in request.app.state.assignments:
        raise HTTPException(404)
    result = await request.app.state.submissions.accept(body.to_domain())
    if result.status == "duplicate":
        response.status_code = 200
    return result


@router.post("/submissions/{id}/analysis", status_code=202, response_model=JobResponse)
async def analyze(
    id: str, request: Request, user: User, body: AnalysisRequest
) -> AnalysisJob:
    require_jobs_ready(request)
    submission = await accessible(request, user, id)
    assignment = request.app.state.assignments.get(submission.assignment_id)
    if assignment is None:
        raise HTTPException(404)
    return await request.app.state.jobs.submit(
        id, body.analyzer_id, AnalysisContext(assignment), body.idempotency_key
    )


@router.get("/jobs/{id}", response_model=JobResponse)
async def status(id: str, request: Request, user: User) -> AnalysisJob:
    job = await request.app.state.jobs.get_job(id)
    await accessible(request, user, job.submission_id)
    return job


@router.post("/jobs/{id}/cancel", response_model=JobResponse)
async def cancel(id: str, request: Request, user: User) -> AnalysisJob:
    require_jobs_ready(request)
    await status(id, request, user)
    return await request.app.state.jobs.cancel(id)


@router.get("/submissions/{id}/reports")
async def reports(id: str, request: Request, user: User) -> list[AnalysisReport]:
    await accessible(request, user, id)
    return await request.app.state.jobs.list_reports(id)
