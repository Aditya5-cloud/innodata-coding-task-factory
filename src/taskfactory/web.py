"""FastAPI web prototype exposing TaskFactory inspection, live verification, and synthesis."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from taskfactory import __version__
from taskfactory.config import FactoryConfig, load_factory_config
from taskfactory.llm import LLMConfigurationError, ModelProvider
from taskfactory.planner import BehavioralAxis
from taskfactory.web_service import (
    QuotaExceededError,
    SlidingWindowQuota,
    build_task_zip_bytes,
    get_generated_zip_bytes,
    get_health_info,
    load_dashboard_snapshot,
    load_task_package_detail,
    run_diversity_sandbox,
    run_security_sandbox,
    synthesize_live_task,
    verify_packaged_task_live,
)

_STATIC_INDEX = Path(__file__).resolve().parent / "static" / "index.html"


class SecuritySandboxRequest(BaseModel):
    """Request payload for testing the static AST security & anti-triviality gate."""

    source_code: str = Field(..., min_length=1, max_length=50000)
    require_tests: bool = Field(default=True)


class DiversitySandboxRequest(BaseModel):
    """Request payload for testing the 5-axis TF-IDF diversity & upstream novelty gate."""

    axis: BehavioralAxis = Field(default=BehavioralAxis.PARAMETER_PARSING_TYPES)
    title: str = Field(..., min_length=5, max_length=250)
    target_modules: list[str] = Field(default_factory=lambda: ["src/click/types.py"], min_length=1)
    target_symbols: list[str] = Field(default_factory=lambda: ["DurationParamType"], min_length=1)
    behavioral_mechanism: str = Field(..., min_length=10, max_length=2000)
    user_interaction_change: str = Field(..., min_length=10, max_length=2000)
    edge_cases: list[str] = Field(
        default_factory=lambda: ["Valid boundary case", "Invalid input raises error"]
    )


class LiveSynthesizeRequest(BaseModel):
    """Request payload for running live end-to-end single-task synthesis + Harbor packaging."""

    axis: BehavioralAxis = Field(default=BehavioralAxis.PARAMETER_PARSING_TYPES)
    feature_focus: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=300)


def create_app(
    *,
    project_root: Path | None = None,
    quota: SlidingWindowQuota | None = None,
    provider_override_factory: Callable[[], ModelProvider] | None = None,
) -> FastAPI:
    """Create the FastAPI application wrapping TaskFactory's evaluation & synthesis engine."""
    resolved_root = project_root or Path(
        os.environ.get("TASKFACTORY_PROJECT_ROOT", str(Path.cwd()))
    ).resolve()
    active_quota = quota or SlidingWindowQuota()

    def _cfg() -> FactoryConfig:
        return load_factory_config(resolved_root)

    fastapi_app = FastAPI(
        title="TaskFactory — Track 1 Coding Task Factory",
        version=__version__,
        description=(
            "Live interactive prototype for Innodata Frontier AI Hackathon 2026 (Track 1): "
            "inspect Harbor 0.25.0 packages, run isolated nop/oracle + AST mutation verification, "
            "stress-test AST security & diversity gates, and synthesize new tasks live."
        ),
    )

    @fastapi_app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def index() -> HTMLResponse:
        if not _STATIC_INDEX.is_file():
            raise HTTPException(status_code=500, detail="Web UI asset static/index.html is missing.")
        html = _STATIC_INDEX.read_text(encoding="utf-8")
        return HTMLResponse(content=html, headers={"Cache-Control": "no-store"})

    @fastapi_app.get("/api/health")
    def api_health() -> dict[str, Any]:
        return get_health_info(_cfg(), quota=active_quota)

    @fastapi_app.get("/api/portfolio")
    def api_portfolio() -> dict[str, Any]:
        return load_dashboard_snapshot(_cfg(), quota=active_quota)

    @fastapi_app.get("/api/tasks/{slug}")
    def api_task_detail(slug: str) -> dict[str, Any]:
        try:
            return load_task_package_detail(_cfg(), slug)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None

    @fastapi_app.get("/api/tasks/{slug}/download")
    def api_task_download(slug: str) -> Response:
        try:
            filename, payload = build_task_zip_bytes(_cfg(), slug)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        return Response(
            content=payload,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @fastapi_app.post("/api/tasks/{slug}/verify")
    async def api_task_verify(slug: str) -> dict[str, Any]:
        try:
            result = await run_in_threadpool(verify_packaged_task_live, _cfg(), slug)
            return result.model_dump(mode="json")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from None

    @fastapi_app.post("/api/sandbox/check-security")
    def api_sandbox_security(req: SecuritySandboxRequest) -> dict[str, Any]:
        res = run_security_sandbox(req.source_code, require_tests=req.require_tests)
        return res.model_dump(mode="json")

    @fastapi_app.post("/api/sandbox/check-diversity")
    def api_sandbox_diversity(req: DiversitySandboxRequest) -> dict[str, Any]:
        plan = run_diversity_sandbox(
            _cfg(),
            axis=req.axis,
            title=req.title,
            target_modules=req.target_modules,
            target_symbols=req.target_symbols,
            behavioral_mechanism=req.behavioral_mechanism,
            user_interaction_change=req.user_interaction_change,
            edge_cases=req.edge_cases,
        )
        return plan.model_dump(mode="json")

    @fastapi_app.post("/api/synthesize")
    async def api_synthesize(req: LiveSynthesizeRequest) -> dict[str, Any]:
        provider_override = provider_override_factory() if provider_override_factory else None
        try:
            result = await run_in_threadpool(
                synthesize_live_task,
                config=_cfg(),
                axis=req.axis,
                feature_focus=req.feature_focus,
                api_key=req.api_key,
                quota=active_quota,
                provider_override=provider_override,
            )
            payload = result.model_dump(mode="json")
            payload["quota"] = active_quota.status(_cfg())
            return payload
        except LLMConfigurationError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None
        except QuotaExceededError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except Exception as exc:
            msg = str(exc)
            for secret in (
                req.api_key,
                os.environ.get("GEMINI_API_KEY"),
                os.environ.get("GROQ_API_KEY"),
                os.environ.get("OPENAI_API_KEY"),
            ):
                if secret and secret.strip():
                    msg = msg.replace(secret.strip(), "[REDACTED]")
            raise HTTPException(status_code=500, detail=f"Live synthesis failed: {msg}") from None

    @fastapi_app.get("/api/synthesized/{token}/download")
    def api_synthesized_download(token: str) -> Response:
        item = get_generated_zip_bytes(token)
        if item is None:
            raise HTTPException(status_code=404, detail="Generated bundle expired or not found.")
        filename, payload = item
        return Response(
            content=payload,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    return fastapi_app


app = create_app()
