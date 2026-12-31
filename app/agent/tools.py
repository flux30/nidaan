import asyncio
import json
import math
import re

from datetime import datetime, timedelta
from itertools import islice

import httpx

from github import Auth, Github, GithubException, InputGitTreeElement
from sqlalchemy import select

from app.config import get_settings
from app.logger import get_logger

from app.db.models import PostMortem
from app.db.session import AsyncSessionLocal

from app.agent.state import EvidenceItem, ToolResult

from uuid import UUID

from github.GithubException import UnknownObjectException


settings = get_settings()
logger = get_logger(__name__)


# ---------------------------------------------------------
# Helper functions
# ---------------------------------------------------------

def truncate_text(
    text: str,
    limit: int = 12000,
) -> str:

    if len(text) <= limit:
        return text

    half = limit // 2

    return (
        text[:half]
        + "\n...[TRUNCATED]...\n"
        + text[-half:]
    )


def embedding_configured() -> bool:
    """Check whether the selected embedding provider is usable."""

    if settings.embedding_provider == "gemini":
        return bool(
            settings.gemini_api_key
            and settings.gemini_api_key.get_secret_value().strip()
        )

    if settings.embedding_provider == "openai":
        return bool(
            settings.openai_api_key
            and settings.openai_api_key.get_secret_value().strip()
        )

    return settings.embedding_provider == "ollama"


# ---------------------------------------------------------
# Tool 1: GitHub commit retrieval
# ---------------------------------------------------------

def _fetch_github_commits(
    timestamp: datetime,
    window_hours: int,
    limit: int,
) -> list[EvidenceItem]:

    github = Github(
        auth=Auth.Token(
            settings.github_token.get_secret_value()
        ),
        timeout=15,
    )

    try:
        repository = github.get_repo(
            settings.github_repository
        )

        commits = repository.get_commits(
            since=timestamp - timedelta(hours=window_hours),
            until=timestamp,
        )

        evidence: list[EvidenceItem] = []

        for commit in islice(commits, limit):

            patches = []

            for file in islice(commit.files, 8):

                if file.patch:
                    patches.append(
                        f"File: {file.filename}\n"
                        f"{truncate_text(file.patch, 1500)}"
                    )

            content = (
                f"Commit: {commit.sha}\n"
                f"Message: {commit.commit.message}\n"
                f"URL: {commit.html_url}\n"
                + "\n".join(patches)
            )

            evidence.append(
                {
                    "id": f"github_{commit.sha}",
                    "source": "github",
                    "content": truncate_text(
                        content,
                        3500,
                    ),
                }
            )

        return evidence

    finally:
        github.close()


async def fetch_recent_commits(
    timestamp: datetime,
    window_hours: int = 24,
    limit: int = 5,
) -> ToolResult:

    # Continue without GitHub when credentials are unavailable.
    if (
        not settings.github_token
        or not settings.github_token.get_secret_value().strip()
        or not settings.github_repository
    ):
        return {
            "evidence": [],
            "limitations": [
                "GitHub integration is disabled."
            ],
        }

    try:
        async with asyncio.timeout(25):

            evidence = await asyncio.to_thread(
                _fetch_github_commits,
                timestamp,
                window_hours,
                limit,
            )

        return {
            "evidence": evidence,
            "limitations": (
                []
                if evidence
                else ["No recent commits found."]
            ),
        }

    except Exception as exc:

        logger.warning(
            "github_retrieval_failed",
            error_type=type(exc).__name__,
        )

        return {
            "evidence": [],
            "limitations": [
                "GitHub retrieval was unsuccessful."
            ],
        }


# ---------------------------------------------------------
# Tool 2: Log filtering
# ---------------------------------------------------------

TIMESTAMP_PATTERN = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]"
    r"\d{2}:\d{2}:\d{2}"
    r"(?:\.\d+)?"
    r"(?:Z|[+-]\d{2}:\d{2})"
)


def extract_log_timestamp(
    line: str,
) -> datetime | None:

    candidate = None

    # Handle structured JSON logs.
    if line.strip().startswith("{"):

        try:
            data = json.loads(line)

            if isinstance(data, dict):
                candidate = (
                    data.get("timestamp")
                    or data.get("@timestamp")
                    or data.get("time")
                )

        except json.JSONDecodeError:
            pass

    # Handle ordinary text logs.
    if not isinstance(candidate, str):

        match = TIMESTAMP_PATTERN.search(line)

        if match:
            candidate = match.group()

    if not isinstance(candidate, str):
        return None

    try:
        parsed = datetime.fromisoformat(
            candidate.replace("Z", "+00:00")
        )

        if parsed.utcoffset() is None:
            return None

        return parsed

    except ValueError:
        return None


async def query_logs(
    logs: str,
    timestamp: datetime,
    window_minutes: int = 5,
) -> ToolResult:

    start = timestamp - timedelta(minutes=window_minutes)
    end = timestamp + timedelta(minutes=window_minutes)

    selected = []

    found_timestamp = False
    include_line = False

    for line in logs.splitlines():

        parsed = extract_log_timestamp(line)

        if parsed is not None:
            found_timestamp = True
            include_line = start <= parsed <= end

        if include_line:
            selected.append(line)

    limitations = []

    if not found_timestamp:

        selected = logs.splitlines()

        limitations.append(
            "Log timestamps could not be extracted."
        )

    if not selected:
        return {
            "evidence": [],
            "limitations": [
                "No logs matched the time window."
            ],
        }

    return {
        "evidence": [
            {
                "id": "incident_logs",
                "source": "logs",
                "content": truncate_text(
                    "\n".join(selected),
                    5000,
                ),
            }
        ],
        "limitations": limitations,
    }


# ---------------------------------------------------------
# Gemini embedding generation
# ---------------------------------------------------------

async def _gemini_embedding(
    text: str,
    *,
    is_document: bool,
    title: str | None = None,
) -> list[float]:

    model = settings.embedding_model

    url = (
        "https://generativelanguage.googleapis.com/"
        f"v1beta/models/{model}:embedContent"
    )

    # Gemini Embedding 2 uses retrieval-specific text prefixes.
    if model == "gemini-embedding-2":

        if is_document:
            text = f"title: {title or 'none'} | text: {text}"

        else:
            text = f"task: search result | query: {text}"

    payload = {
        "model": f"models/{model}",
        "content": {
            "parts": [
                {"text": text}
            ]
        },
        "outputDimensionality": settings.embedding_dimensions,
    }

    # Support the previous Gemini embedding model as well.
    if model == "gemini-embedding-001":

        payload["taskType"] = (
            "RETRIEVAL_DOCUMENT"
            if is_document
            else "RETRIEVAL_QUERY"
        )

    headers = {
        "x-goog-api-key": (
            settings.gemini_api_key.get_secret_value()
        ),
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(
        timeout=25.0
    ) as client:

        response = await client.post(
            url,
            headers=headers,
            json=payload,
        )

        response.raise_for_status()

        return response.json()["embedding"]["values"]


# ---------------------------------------------------------
# Shared embedding generator
# ---------------------------------------------------------

async def generate_embedding(
    text: str,
    *,
    is_document: bool = False,
    title: str | None = None,
) -> list[float]:

    if not embedding_configured():
        raise ValueError(
            "Embedding provider is not configured."
        )

    provider = settings.embedding_provider

    if provider == "gemini":

        vector = await _gemini_embedding(
            text,
            is_document=is_document,
            title=title,
        )

    elif provider == "openai":

        from langchain_openai import OpenAIEmbeddings

        embeddings = OpenAIEmbeddings(
            model=settings.embedding_model,
            dimensions=settings.embedding_dimensions,
            api_key=settings.openai_api_key.get_secret_value(),
            max_retries=1,
        )

        vector = await embeddings.aembed_query(text)

    elif provider == "ollama":

        from langchain_ollama import OllamaEmbeddings

        embeddings = OllamaEmbeddings(
            model=settings.embedding_model,
            base_url=settings.ollama_base_url,
        )

        vector = await embeddings.aembed_query(text)

    else:
        raise ValueError("Unsupported embedding provider.")

    # Ensure compatibility with PostgreSQL Vector(1536).
    if len(vector) != settings.embedding_dimensions:
        raise ValueError(
            f"Expected 1536 dimensions, received {len(vector)}."
        )

    if not all(math.isfinite(value) for value in vector):
        raise ValueError("Embedding contains invalid values.")

    # Normalize vectors before storing or searching.
    magnitude = math.sqrt(
        sum(value * value for value in vector)
    )

    if magnitude == 0:
        raise ValueError("Zero embedding received.")

    return [
        value / magnitude
        for value in vector
    ]


# ---------------------------------------------------------
# Tool 3: Historical post-mortem retrieval
# ---------------------------------------------------------

async def search_post_mortems(
    query: str,
    limit: int = 5,
) -> ToolResult:

    if not embedding_configured():

        logger.info("vector_search_disabled")

        return {
            "evidence": [],
            "limitations": [
                "Embedding credentials are unavailable."
            ],
        }

    try:
        async with asyncio.timeout(30):

            # Avoid unnecessary API calls for empty tables.
            async with AsyncSessionLocal() as session:

                existing = await session.scalar(
                    select(PostMortem.id).limit(1)
                )

            if existing is None:
                return {
                    "evidence": [],
                    "limitations": [
                        "Historical knowledge base is empty."
                    ],
                }

            vector = await generate_embedding(query)

            async with AsyncSessionLocal() as session:

                distance = (
                    PostMortem.embedding.cosine_distance(
                        vector
                    )
                )

                statement = (
                    select(
                        PostMortem.id,
                        PostMortem.title,
                        PostMortem.service_name,
                        PostMortem.content,
                        distance.label("distance"),
                    )
                    .order_by(distance)
                    .limit(limit)
                )

                result = await session.execute(statement)

                evidence: list[EvidenceItem] = []

                for row in result:

                    if row.distance is None:
                        continue

                    similarity = 1.0 - float(row.distance)

                    evidence.append(
                        {
                            "id": f"postmortem_{row.id}",
                            "source": "post_mortem",
                            "content": (
                                f"Title: {row.title}\n"
                                f"Service: {row.service_name}\n"
                                f"Similarity: {similarity:.4f}\n"
                                f"{truncate_text(row.content, 1200)}"
                            ),
                        }
                    )

            logger.info(
                "vector_search_completed",
                results=len(evidence),
                provider=settings.embedding_provider,
            )

            return {
                "evidence": evidence,
                "limitations": [],
            }

    except Exception as exc:

        # An embedding failure must not stop the RCA pipeline.
        logger.warning(
            "vector_search_failed",
            error_type=type(exc).__name__,
            status_code=getattr(
                getattr(exc, "response", None),
                "status_code",
                None,
            ),
        )

        return {
            "evidence": [],
            "limitations": [
                "Historical vector search was unavailable."
            ],
        }
# ---------------------------------------------------------
# GitHub draft pull request integration
# ---------------------------------------------------------

def _create_draft_pr_sync(
    incident_id: str,
    service_name: str,
    root_cause: str,
    fix_explanation: str,
    patch: str,
    confidence_score: float,
) -> str:

    if not settings.enable_draft_pr:
        raise ValueError("Draft PR integration is disabled.")

    if (
        not settings.github_token
        or not settings.github_repository
    ):
        raise ValueError("GitHub credentials are missing.")

    # Only allow valid incident UUIDs in branch names.
    incident_id = str(UUID(incident_id))

    github = Github(
        auth=Auth.Token(
            settings.github_token.get_secret_value()
        ),
        timeout=20,
        retry=0,
    )

    try:

        repo = github.get_repo(
            settings.github_repository
        )

        base_branch = (
            settings.github_base_branch
            or repo.default_branch
        )

        branch_name = f"rca/incident-{incident_id}"

        note_path = (
            f"rca-reports/{incident_id}.txt"
        )

        # Reuse an existing PR following a retry.
        existing_prs = repo.get_pulls(
            state="all",
            head=f"{repo.owner.login}:{branch_name}",
            base=base_branch,
        )

        existing_pr = next(iter(existing_prs), None)

        if existing_pr:

            if existing_pr.state != "open":
                raise ValueError(
                    "The incident PR was already closed."
                )

            if not existing_pr.draft:
                raise ValueError(
                    "The existing PR is no longer a draft."
                )

            return existing_pr.html_url

        # Keep generated material in a plain-text review note.
        note = (
            "RCA AGENT - PROPOSED FIX\n"
            "=========================\n\n"
            f"Incident: {incident_id}\n"
            f"Service: {service_name}\n"
            f"Confidence: {confidence_score:.1%}\n\n"
            "ROOT CAUSE\n"
            "----------\n"
            f"{root_cause}\n\n"
            "SUGGESTED FIX\n"
            "-------------\n"
            f"{fix_explanation}\n\n"
            "UNVERIFIED PROPOSED PATCH\n"
            "-------------------------\n"
            f"{patch}\n\n"
            "Human review and testing are required.\n"
        )

        # Check for an existing branch after a previous failure.
        try:

            branch_ref = repo.get_git_ref(
                f"heads/{branch_name}"
            )

        except UnknownObjectException:

            branch_ref = None

        if branch_ref is None:

            # Build a commit based on the current base branch.
            base_ref = repo.get_git_ref(
                f"heads/{base_branch}"
            )

            base_commit = repo.get_git_commit(
                base_ref.object.sha
            )

            element = InputGitTreeElement(
                path=note_path,
                mode="100644",
                type="blob",
                content=note,
            )

            tree = repo.create_git_tree(
                [element],
                base_tree=base_commit.tree,
            )

            commit = repo.create_git_commit(
                message=(
                    f"docs: proposed RCA fix for "
                    f"incident {incident_id[:8]}"
                ),
                tree=tree,
                parents=[base_commit],
            )

            # Only the new incident branch is created.
            repo.create_git_ref(
                ref=f"refs/heads/{branch_name}",
                sha=commit.sha,
            )

        else:

            # Reuse only an unchanged, matching review branch.
            existing_note = repo.get_contents(
                note_path,
                ref=branch_name,
            )

            if existing_note.decoded_content != note.encode():
                raise ValueError(
                    "Existing branch contains different content."
                )

            comparison = repo.compare(
                base_branch,
                branch_name,
            )

            if (
                comparison.ahead_by != 1
                or len(comparison.files) != 1
                or comparison.files[0].filename != note_path
            ):
                raise ValueError(
                    "Review branch contains unexpected changes."
                )

        # Create a draft PR. No merge operation is performed.
        pull_request = repo.create_pull(
            title=(
                f"[RCA] Review incident {incident_id[:8]}"
            ),
            body=(
                "## Automated incident analysis\n\n"
                f"Incident ID: `{incident_id}`\n\n"
                f"Confidence: {confidence_score:.1%}\n\n"
                f"Review note: `{note_path}`\n\n"
                "This draft contains a proposed fix and "
                "an unverified patch for human review.\n\n"
                "No application source files were modified."
            ),
            head=branch_name,
            base=base_branch,
            draft=True,
        )

        logger.info(
            "github_draft_pr_created",
            incident_id=incident_id,
            pr_number=pull_request.number,
        )

        return pull_request.html_url

    finally:

        github.close()


async def create_draft_pr(
    incident_id: str,
    service_name: str,
    root_cause: str,
    fix_explanation: str,
    patch: str,
    confidence_score: float,
) -> str:
    """Run synchronous PyGithub operations outside the event loop."""

    return await asyncio.to_thread(
        _create_draft_pr_sync,
        incident_id,
        service_name,
        root_cause,
        fix_explanation,
        patch,
        confidence_score,
    )