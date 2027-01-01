"""Editor analysis and dashboard synchronization."""

import asyncio
import hashlib
import json
import logging
from collections import OrderedDict
from time import monotonic

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.agent.debugger import (
    DebugRequest,
    DebugResponse,
    analyze_snippet,
)
from app.auth import Principal, consume_analysis_quota
from app.db.models import Incident, RCAReport
from app.db.session import AsyncSessionLocal

router = APIRouter(tags=["Editor"])
logger = logging.getLogger(__name__)
MINIMUM_CONFIDENCE = 0.75

# Briefly reuse successful analyses in this API process. Never share across keys.
_cache: OrderedDict[bytes, tuple[float, DebugResponse]] = OrderedDict()
_locks = [asyncio.Lock() for _ in range(64)]


async def cached_analysis(
    payload: DebugRequest, principal: Principal
) -> tuple[DebugResponse, str]:
    identity = [
        str(principal.key_id or "admin"),
        payload.file_path,
        payload.error_log,
        payload.code_snippet,
    ]
    digest = hashlib.sha256(json.dumps(identity).encode()).digest()
    async with _locks[digest[0] % len(_locks)]:
        cached = _cache.get(digest)
        if cached and cached[0] > monotonic():
            return cached[1].model_copy(), "hit"
        result = await analyze_snippet(payload)
        _cache[digest] = (monotonic() + 120, result.model_copy())
        _cache.move_to_end(digest)
        if len(_cache) > 32:
            _cache.popitem(last=False)
        return result, "miss"


def finding_fingerprint(
    result: DebugResponse,
    principal: Principal,
) -> str:
    """Deduplicate identical source files per developer."""

    identity = {
        "owner": str(principal.key_id or "admin"),
        "path": result.file_path,
        "source_hash": result.original_sha256,
    }

    return hashlib.sha256(
        json.dumps(identity, sort_keys=True).encode("utf-8")
    ).hexdigest()


async def save_editor_finding(
    result: DebugResponse,
    principal: Principal,
) -> str:
    fingerprint = finding_fingerprint(result, principal)
    incident_id = uuid4()
    now = datetime.now(timezone.utc)

    async with AsyncSessionLocal() as session:
        async with session.begin():
            # PostgreSQL handles duplicate submissions atomically.
            statement = (
                insert(Incident)
                .values(
                    id=incident_id,
                    api_key_id=principal.key_id,
                    source="vscode",
                    finding_hash=fingerprint,
                    service_name="vscode-editor",
                    timestamp=now,
                    logs=(
                        f"Editor analysis: {result.file_path}, "
                        f"line {result.affected_line}"
                    ),
                    stack_trace=None,
                    error_signature=result.root_cause[:512],
                    status="completed",
                )
                .on_conflict_do_nothing(
                    index_elements=["finding_hash"]
                )
                .returning(Incident.id)
            )

            inserted_id = (
                await session.execute(statement)
            ).scalar_one_or_none()

            if inserted_id is None:
                existing_id = await session.scalar(
                    select(Incident.id).where(
                        Incident.finding_hash == fingerprint,
                        Incident.api_key_id == principal.key_id,
                    )
                )

                if existing_id is None:
                    raise RuntimeError(
                        "Unable to retrieve editor finding."
                    )

                return str(existing_id)

            report = RCAReport(
                incident_id=inserted_id,
                root_cause_summary=result.root_cause,
                confidence_score=result.confidence_score,
                iteration_count=0,
                affected_file=result.file_path,
                affected_line=result.affected_line,
                fix_explanation=result.explanation,
                patch=result.patch,
                primary_evidence=[
                    {
                        "source": "code",
                        "type": "code",
                        "evidence_id": "editor_source",
                        "description": (
                            f"{result.file_path}:"
                            f"{result.affected_line}"
                        ),
                        "summary": result.root_cause,
                        "content": (
                            "Finding generated from "
                            "developer-submitted source."
                        ),
                    }
                ],
            )

            session.add(report)

    return str(incident_id)


@router.post(
    "/debug/snippet",
    response_model=DebugResponse,
)
async def debug_snippet(
    payload: DebugRequest,
    response: Response,
    principal: Principal = Depends(consume_analysis_quota),
) -> DebugResponse:
    """Analyze source code and optionally publish a finding."""

    try:
        result, cache_status = await cached_analysis(payload, principal)
        response.headers["X-Nidaan-Cache"] = cache_status

    except asyncio.TimeoutError as exc:
        raise HTTPException(
            status_code=504,
            detail="Analysis timed out.",
        ) from exc

    except Exception as exc:
        # Avoid logging submitted source code or model responses.
        logger.error(
            "Editor analysis failed: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            status_code=502,
            detail="AI analysis failed. Please retry later.",
        ) from exc

    if (
        payload.report_to_dashboard
        and result.has_bug
        and result.confidence_score >= MINIMUM_CONFIDENCE
    ):
        try:
            result.incident_id = await save_editor_finding(
                result,
                principal,
            )

        except Exception as exc:
            logger.error(
                "Editor synchronization failed: %s",
                type(exc).__name__,
            )

            raise HTTPException(
                status_code=503,
                detail="Unable to save the editor finding.",
            ) from exc

    return result
