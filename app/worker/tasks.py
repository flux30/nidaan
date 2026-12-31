from typing import Any
from uuid import UUID

from arq.connections import RedisSettings
from sqlalchemy import select, update

from app.config import get_settings
from app.logger import configure_logging, get_logger

from app.db.session import (
    AsyncSessionLocal,
    init_db,
    close_db,
)

from app.db.models import Incident, RCAReport

from app.agent.graph import rca_graph
from app.agent.state import AgentState


settings = get_settings()
logger = get_logger(__name__)


# ---------------------------------------------------------
# Worker lifecycle
# ---------------------------------------------------------

async def startup(ctx: dict[str, Any]) -> None:
    """Initialize logging and verify the database schema."""

    configure_logging()

    await init_db()

    logger.info("rca_worker_started")


async def shutdown(ctx: dict[str, Any]) -> None:
    """Release database resources during worker shutdown."""

    await close_db()

    logger.info("rca_worker_stopped")


# ---------------------------------------------------------
# Main background RCA task
# ---------------------------------------------------------

async def run_rca_task(
    ctx: dict[str, Any],
    incident_id: str,
) -> dict:
    """Process an incident and persist the final RCA report."""

    incident_uuid = UUID(incident_id)

    logger.info(
        "rca_task_started",
        incident_id=incident_id,
        job_id=ctx.get("job_id"),
    )

    try:
        # Retrieve incident details and update its processing status.
        async with AsyncSessionLocal() as session:

            async with session.begin():

                statement = (
                    select(Incident)
                    .where(Incident.id == incident_uuid)
                    .with_for_update()
                )

                incident = await session.scalar(statement)

                if incident is None:
                    logger.warning(
                        "incident_not_found",
                        incident_id=incident_id,
                    )

                    return {
                        "status": "not_found",
                        "incident_id": incident_id,
                    }

                # Avoid unnecessarily reprocessing completed jobs.
                if incident.status == "completed":
                    return {
                        "status": "already_completed",
                        "incident_id": incident_id,
                    }

                incident.status = "processing"
                incident.failure_reason = None

                initial_state: AgentState = {
                    "incident_id": str(incident.id),
                    "service_name": incident.service_name,
                    "timestamp": incident.timestamp,
                    "logs": incident.logs,
                    "stack_trace": incident.stack_trace,
                    "iteration_count": 0,
                }

        # Do not hold a database transaction open during LLM calls.
        final_state = await rca_graph.ainvoke(
            initial_state,
            config={
                "recursion_limit": 20,
            },
        )

        report = final_state["report"]

        # Map evidence references back to their original content.
        evidence_by_id = {
            item["id"]: item
            for item in final_state.get("evidence", [])
        }

        primary_evidence = []

        for reference in report.primary_evidence:

            source = evidence_by_id.get(
                reference.evidence_id
            )

            if source is None:
                continue

            primary_evidence.append(
                {
                    "evidence_id": reference.evidence_id,
                    "source": source["source"],
                    "explanation": reference.explanation,
                    "content": source["content"][:2000],
                }
            )

        report_data = {
            "root_cause_summary": report.root_cause_summary,
            "primary_evidence": primary_evidence,
            "confidence_score": report.confidence_score,
            "affected_file": report.affected_file,
            "affected_line": report.affected_line,
            "fix_explanation": report.fix_explanation,
            "patch": report.patch,
            "iteration_count": final_state["iteration_count"],
        }

        # Save the report and incident status atomically.
        async with AsyncSessionLocal() as session:

            async with session.begin():

                incident = await session.scalar(
                    select(Incident)
                    .where(Incident.id == incident_uuid)
                    .with_for_update()
                )

                if incident is None:
                    raise RuntimeError(
                        "Incident disappeared during processing."
                    )

                if incident.status == "completed":
                    return {
                        "status": "already_completed",
                        "incident_id": incident_id,
                    }

                existing_report = await session.scalar(
                    select(RCAReport).where(
                        RCAReport.incident_id == incident_uuid
                    )
                )

                # Update an existing report instead of creating
                # a duplicate during repeated job execution.
                if existing_report is not None:

                    for field, value in report_data.items():
                        setattr(
                            existing_report,
                            field,
                            value,
                        )

                else:
                    session.add(
                        RCAReport(
                            incident_id=incident_uuid,
                            **report_data,
                        )
                    )

                incident.status = "completed"

                incident.error_signature = final_state.get(
                    "error_signature"
                )

                incident.failure_reason = None

        logger.info(
            "rca_task_completed",
            incident_id=incident_id,
            confidence_score=report.confidence_score,
            iterations=final_state["iteration_count"],
        )

        return {
            "status": "completed",
            "incident_id": incident_id,
            "confidence_score": report.confidence_score,
        }

    except Exception as exc:

        # Avoid persisting raw errors that may contain credentials.
        logger.error(
            "rca_task_failed",
            incident_id=incident_id,
            error_type=type(exc).__name__,
        )

        try:
            async with AsyncSessionLocal() as session:

                async with session.begin():

                    await session.execute(
                        update(Incident)
                        .where(
                            Incident.id == incident_uuid,
                            Incident.status != "completed",
                        )
                        .values(
                            status="failed",
                            failure_reason=(
                                "Incident analysis failed. "
                                "Consult worker logs."
                            ),
                        )
                    )

        except Exception as db_error:
            logger.error(
                "failed_to_update_incident_status",
                incident_id=incident_id,
                error_type=type(db_error).__name__,
            )

        # Allow ARQ to record the unsuccessful job.
        raise


# ---------------------------------------------------------
# ARQ worker configuration
# ---------------------------------------------------------

class WorkerSettings:

    functions = [
        run_rca_task,
    ]

    redis_settings = RedisSettings.from_dsn(
        str(settings.redis_url)
    )

    on_startup = startup

    on_shutdown = shutdown

    # Reduce simultaneous requests on free-tier accounts.
    max_jobs = 2

    # Allow time for evidence gathering and correction loops.
    job_timeout = 330

    max_tries = 2

    retry_jobs = True

    keep_result = 3600