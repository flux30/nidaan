import asyncio

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated, Any, Literal
from uuid import UUID

from arq import create_pool
from arq.worker import create_worker

from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Request,
    status,
    Query,
)

from fastapi.middleware.cors import CORSMiddleware

from github import GithubException

from app.agent.tools import create_draft_pr
from app.db.models import RCAReport
from app.auth import (
    Principal,
    scope_incidents,
    verify_admin_key,
    verify_api_key,
)

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
)

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.logger import configure_logging, get_logger

from app.db.models import APIKey, Incident
from app.db.session import AsyncSessionLocal
from app.routes.api_keys import router as api_keys_router
from app.routes.editor import MINIMUM_CONFIDENCE, router as editor_router

from app.db.session import (
    get_session,
    init_db,
    close_db,
)

settings = get_settings()
logger = get_logger(__name__)


# ---------------------------------------------------------
# Application lifecycle
# ---------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize and release application resources."""

    configure_logging()

    redis = None
    worker = worker_task = None

    try:
        await init_db()

        # Reuse one Redis connection pool across API requests.
        redis = await create_pool(settings.redis_connection_settings())

        app.state.redis = redis
        if settings.run_embedded_worker:
            from app.worker.tasks import WorkerSettings

            worker = create_worker(
                WorkerSettings,
                redis_pool=redis,
                on_startup=None,
                on_shutdown=None,
                handle_signals=False,
                poll_delay=15,
                max_jobs=1,
            )
            worker_task = asyncio.create_task(worker.async_run())
        app.state.worker_task = worker_task

        logger.info("application_started")

        yield

    finally:
        try:
            if worker_task is not None:
                worker_task.cancel()
                await asyncio.gather(worker_task, return_exceptions=True)
                await worker.close()

        finally:
            try:
                if redis is not None:
                    await redis.aclose()
            finally:
                await close_db()

        logger.info("application_stopped")


app = FastAPI(
    title="निदान | Nidaan",
    description=(
        "AI-powered incident investigation, "
        "root-cause analysis and live code debugging."
    ),
    version="0.2.0",
    lifespan=lifespan,
)

app.include_router(editor_router)
app.include_router(api_keys_router)


# Allow requests from the local React dashboard.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=[
        "GET",
        "POST",
    ],
    allow_headers=[
        "Content-Type",
        "X-API-Key",
    ],
)


SessionDep = Annotated[
    AsyncSession,
    Depends(get_session),
]


# ---------------------------------------------------------
# Request and response schemas
# ---------------------------------------------------------

class IncidentCreate(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    service_name: str = Field(
        min_length=1,
        max_length=128,
    )

    # Require timezone-aware timestamps.
    timestamp: AwareDatetime

    # Bound input sizes to protect memory and LLM costs.
    logs: str = Field(
        min_length=1,
        max_length=100000,
    )

    stack_trace: str | None = Field(
        default=None,
        max_length=60000,
    )


class IncidentAccepted(BaseModel):

    incident_id: UUID

    status: Literal["queued"]

    message: str


class RCAReportResponse(BaseModel):

    model_config = ConfigDict(
        from_attributes=True,
    )

    id: UUID

    root_cause_summary: str

    primary_evidence: list[dict[str, Any]]

    confidence_score: float

    affected_file: str | None
    affected_line: int | None

    fix_explanation: str | None
    patch: str | None

    iteration_count: int

    draft_pr_url: str | None

    created_at: datetime


class IncidentResponse(BaseModel):

    model_config = ConfigDict(
        from_attributes=True,
    )

    id: UUID

    service_name: str

    timestamp: datetime

    status: Literal[
        "queued",
        "processing",
        "completed",
        "failed",
    ]

    error_signature: str | None

    failure_reason: str | None

    created_at: datetime
    updated_at: datetime

    report: RCAReportResponse | None


class IncidentListItem(BaseModel):

    id: UUID

    service_name: str

    timestamp: datetime

    status: str

    error_signature: str | None

    confidence_score: float | None

    created_at: datetime


class DraftPRResponse(BaseModel):

    incident_id: UUID

    draft_pr_url: str

    status: str


# ---------------------------------------------------------
# Endpoint 1: Health check
# ---------------------------------------------------------

@app.get("/health", tags=["Health"])
async def health_check(
    request: Request,
    session: SessionDep,
):
    """Check whether PostgreSQL and Redis are reachable."""

    try:
        async with asyncio.timeout(3):

            await session.execute(
                text("SELECT 1")
            )

            await request.app.state.redis.ping()
            worker_task = getattr(request.app.state, "worker_task", None)
            if worker_task is not None and worker_task.done():
                raise RuntimeError("Embedded RCA worker has stopped.")

    except Exception as exc:

        logger.warning(
            "health_check_failed",
            error_type=type(exc).__name__,
        )

        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="A required backend service is unavailable.",
        ) from None

    return {
        "status": "healthy",
        "database": "connected",
        "redis": "connected",
    }


# ---------------------------------------------------------
# Endpoint 2: Incident webhook
# ---------------------------------------------------------

@app.post(
    "/webhook/incident",
    response_model=IncidentAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(verify_admin_key)],
    tags=["Incidents"],
)
async def create_incident(
    payload: IncidentCreate,
    request: Request,
    session: SessionDep,
):
    """Persist a crash payload and enqueue its analysis."""

    incident = Incident(
        service_name=payload.service_name,
        timestamp=payload.timestamp,
        logs=payload.logs,
        stack_trace=payload.stack_trace,
        status="queued",
    )

    # Persist the incident before handing its ID to the worker.
    session.add(incident)

    await session.flush()

    incident_id = incident.id

    await session.commit()

    try:
        # A deterministic job ID reduces duplicate job submissions.
        await request.app.state.redis.enqueue_job(
            "run_rca_task",
            str(incident_id),
            _job_id=f"rca:{incident_id}",
        )

    except Exception as exc:

        logger.error(
            "incident_enqueue_failed",
            incident_id=str(incident_id),
            error_type=type(exc).__name__,
        )

        # Do not overwrite a job that has already started.
        await session.execute(
            update(Incident)
            .where(
                Incident.id == incident_id,
                Incident.status == "queued",
            )
            .values(
                status="failed",
                failure_reason="Unable to confirm job submission.",
            )
        )

        await session.commit()

        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to confirm incident job submission.",
        ) from None

    logger.info(
        "incident_enqueued",
        incident_id=str(incident_id),
        service_name=payload.service_name,
    )

    # Return immediately without waiting for the LLM.
    return IncidentAccepted(
        incident_id=incident_id,
        status="queued",
        message="Incident accepted for root-cause analysis.",
    )


# ---------------------------------------------------------
# Endpoint 3: Retrieve incident and RCA report
# ---------------------------------------------------------

@app.get(
    "/incidents/{incident_id}",
    tags=["Incidents"],
)
async def get_incident(
    incident_id: UUID,
    principal: Principal = Depends(verify_api_key),
):
    async with AsyncSessionLocal() as session:
        statement = (
            select(Incident)
            .options(selectinload(Incident.report))
            .where(Incident.id == incident_id)
        )

        statement = scope_incidents(statement, principal)
        result = await session.execute(statement)
        incident = result.scalar_one_or_none()

        if incident is None:
            raise HTTPException(
                status_code=404,
                detail="Incident not found.",
            )

        report = incident.report

        return {
            "id": str(incident.id),
            "service_name": incident.service_name,
            "timestamp": incident.timestamp,
            "status": incident.status,
            "source": incident.source,
            "logs": incident.logs,
            "stack_trace": incident.stack_trace,
            "error_signature": incident.error_signature,
            "failure_reason": incident.failure_reason,
            "created_at": incident.created_at,
            "updated_at": incident.updated_at,
            "report": (
                {
                    "id": str(report.id),
                    "root_cause_summary": report.root_cause_summary,
                    "primary_evidence": report.primary_evidence,
                    "confidence_score": report.confidence_score,
                    "iteration_count": report.iteration_count,
                    "affected_file": report.affected_file,
                    "affected_line": report.affected_line,
                    "fix_explanation": report.fix_explanation,
                    "patch": report.patch,
                    "draft_pr_url": report.draft_pr_url,
                    "created_at": report.created_at,
                }
                if report
                else None
            ),
        }


# ---------------------------------------------------------
# List recent incidents
# ---------------------------------------------------------

@app.get("/dashboard/summary", tags=["Incidents"])
async def dashboard_summary(principal: Principal = Depends(verify_api_key)):
    statement = (
        select(
            func.count().label("analyzed"),
            func.count().filter(
                RCAReport.confidence_score >= MINIMUM_CONFIDENCE,
                RCAReport.patch.is_not(None),
                RCAReport.patch != "",
            ).label("high_confidence"),
            func.count(RCAReport.draft_pr_url).label("draft_prs"),
        )
        .select_from(Incident)
        .join(Incident.report)
        .where(Incident.status == "completed")
    )
    async with AsyncSessionLocal() as session:
        totals = (await session.execute(scope_incidents(statement, principal))).one()
        remaining = limit = None
        if not principal.is_admin:
            key = await session.get(APIKey, principal.key_id)
            if not key or not key.is_active:
                raise HTTPException(401, "Invalid or revoked API key.")
            limit = key.daily_limit
            used = key.requests_today if key.usage_date == datetime.now(timezone.utc).date() else 0
            remaining = max(0, limit - used)
        return {
            **totals._mapping,
            "remaining": remaining,
            "daily_limit": limit,
        }


@app.get("/incidents", tags=["Incidents"])
async def list_incidents(
    limit: int = Query(default=100, ge=1, le=200),
    principal: Principal = Depends(verify_api_key),
):
    async with AsyncSessionLocal() as session:
        statement = (
            select(Incident)
            .options(selectinload(Incident.report))
            .order_by(Incident.created_at.desc())
            .limit(limit)
        )

        statement = scope_incidents(statement, principal)
        result = await session.execute(statement)
        incidents = result.scalars().all()

        return [
            {
                "id": str(incident.id),
                "service_name": incident.service_name,
                "timestamp": incident.timestamp,
                "status": incident.status,
                "source": incident.source,
                "error_signature": incident.error_signature,
                "affected_file": incident.report.affected_file if incident.report else None,
                "affected_line": incident.report.affected_line if incident.report else None,
                "draft_pr_url": incident.report.draft_pr_url if incident.report else None,
                "confidence_score": (
                    incident.report.confidence_score
                    if incident.report
                    else None
                ),
                "created_at": incident.created_at,
            }
            for incident in incidents
        ]


# ---------------------------------------------------------
# Create a GitHub draft pull request
# ---------------------------------------------------------

@app.post(
    "/incidents/{incident_id}/open-pr",
    response_model=DraftPRResponse,
    dependencies=[Depends(verify_admin_key)],
    tags=["GitHub"],
)
async def open_incident_pr(
    incident_id: UUID,
    session: SessionDep,
):

    if not settings.enable_draft_pr:

        raise HTTPException(
            status_code=503,
            detail="GitHub draft PR integration is disabled.",
        )

    if (
        not settings.github_token
        or not settings.github_repository
    ):

        raise HTTPException(
            status_code=503,
            detail="GitHub credentials are unavailable.",
        )

    # Serialize requests for this incident.
    statement = (
        select(Incident)
        .options(
            selectinload(Incident.report)
        )
        .where(
            Incident.id == incident_id
        )
        .with_for_update()
    )

    incident = await session.scalar(statement)

    if incident is None:

        raise HTTPException(
            status_code=404,
            detail="Incident not found.",
        )

    # Editor findings may belong to unrelated private repositories.
    if incident.source == "vscode":
        raise HTTPException(
            status_code=403,
            detail=(
                "Editor findings require a connected "
                "developer-owned GitHub repository."
            ),
        )

    report = incident.report

    if incident.status != "completed" or report is None:

        raise HTTPException(
            status_code=409,
            detail="Incident analysis is incomplete.",
        )

    # Prevent duplicate pull requests.
    if report.draft_pr_url:

        return DraftPRResponse(
            incident_id=incident_id,
            draft_pr_url=report.draft_pr_url,
            status="already_created",
        )

    if not report.patch or not report.patch.strip():

        raise HTTPException(
            status_code=422,
            detail="No proposed patch is available.",
        )

    if report.confidence_score < settings.confidence_threshold:

        raise HTTPException(
            status_code=409,
            detail="Confidence is below the configured threshold.",
        )

    try:

        pr_url = await create_draft_pr(
            incident_id=str(incident.id),
            service_name=incident.service_name,
            root_cause=report.root_cause_summary,
            fix_explanation=(
                report.fix_explanation
                or "Manual review required."
            ),
            patch=report.patch,
            confidence_score=report.confidence_score,
        )

    except GithubException as exc:

        logger.error(
            "github_pr_creation_failed",
            incident_id=str(incident_id),
            github_status=exc.status,
        )

        raise HTTPException(
            status_code=502,
            detail=(
                f"GitHub returned HTTP {exc.status}. "
                "Check repository access and token permissions."
            ),
        ) from None

    except ValueError as exc:

        raise HTTPException(
            status_code=409,
            detail=str(exc),
        ) from None

    except Exception as exc:

        logger.error(
            "github_integration_failed",
            incident_id=str(incident_id),
            error_type=type(exc).__name__,
        )

        raise HTTPException(
            status_code=502,
            detail="Unable to create the GitHub draft PR.",
        ) from None

    # Persist the URL for future dashboard requests.
    report.draft_pr_url = pr_url

    await session.commit()

    return DraftPRResponse(
        incident_id=incident_id,
        draft_pr_url=pr_url,
        status="created",
    )

