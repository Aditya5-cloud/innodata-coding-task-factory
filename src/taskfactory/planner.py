"""Portfolio planning, behavioral axis allocation, diversity scoring, and upstream guard."""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import BaseModel, Field
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from taskfactory.repo_adapter import ExtensionSeam, RepoCartography, UpstreamCommitRecord


class BehavioralAxis(StrEnum):
    """Five orthogonal behavioral dimensions guaranteeing meaningful variation."""

    PARAMETER_PARSING_TYPES = "parameter_parsing_types"
    COMMAND_DISPATCH_LIFECYCLE = "command_dispatch_lifecycle"
    CONTEXT_ENV_RESOLUTION = "context_env_resolution"
    DIAGNOSTICS_ERROR_RECOVERY = "diagnostics_error_recovery"
    OUTPUT_FORMATTING_TESTING = "output_formatting_testing"


AXIS_DESCRIPTIONS: dict[BehavioralAxis, str] = {
    BehavioralAxis.PARAMETER_PARSING_TYPES: (
        "Input parsing, value conversion, normalization, or ParamType validation rules."
    ),
    BehavioralAxis.COMMAND_DISPATCH_LIFECYCLE: (
        "Group/command routing, invocation lifecycle hooks, chaining, or aliases."
    ),
    BehavioralAxis.CONTEXT_ENV_RESOLUTION: (
        "Context state propagation, default_map resolution, ParameterSource, or envvar rules."
    ),
    BehavioralAxis.DIAGNOSTICS_ERROR_RECOVERY: (
        "Usage/parameter error diagnostics, hints, exception metadata, and exit semantics."
    ),
    BehavioralAxis.OUTPUT_FORMATTING_TESTING: (
        "Help formatting, shell completion generation, terminal output, or CliRunner harness."
    ),
}

_STOP_WORDS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "that",
    "this",
    "into",
    "click",
    "add",
    "new",
    "support",
    "feature",
    "option",
    "parameter",
    "command",
    "allow",
    "when",
    "using",
}


class TaskProposal(BaseModel):
    """A planned feature-development task assigned to one behavioral axis."""

    slot_index: int = Field(..., ge=1, le=10)
    slug: str
    axis: BehavioralAxis
    title: str
    seam_id: str
    target_modules: list[str] = Field(..., min_length=1)
    target_symbols: list[str] = Field(..., min_length=1)
    behavioral_mechanism: str
    user_interaction_change: str
    edge_cases: list[str] = Field(..., min_length=2)
    regression_test_files: list[str] = Field(default_factory=list)

    def semantic_document(self) -> str:
        """Canonical behavioral text used for semantic similarity comparison."""
        parts = [
            self.title,
            self.behavioral_mechanism,
            self.user_interaction_change,
            " ".join(self.edge_cases),
        ]
        return " ".join(parts)


class PairwiseSimilarity(BaseModel):
    """Similarity measurement between two planned tasks."""

    task_a: str
    task_b: str
    cosine_similarity: float
    module_jaccard: float
    symbol_overlap: list[str] = Field(default_factory=list)


class UpstreamConflict(BaseModel):
    """Detected overlap between a proposed task and an upstream commit after base_commit."""

    task_slug: str
    commit_sha: str
    commit_subject: str
    similarity: float
    matched_tokens: list[str] = Field(default_factory=list)


class PortfolioPlan(BaseModel):
    """Validated 5-task portfolio with diversity and upstream non-existence evidence."""

    repo: str
    base_commit: str
    release_tag: str | None = None
    tasks: list[TaskProposal]
    pairwise_metrics: list[PairwiseSimilarity] = Field(default_factory=list)
    max_cosine_similarity: float = 0.0
    max_module_jaccard: float = 0.0
    upstream_conflicts: list[UpstreamConflict] = Field(default_factory=list)
    passes_diversity_gate: bool = False
    rejection_reasons: list[str] = Field(default_factory=list)


def check_upstream_conflicts(
    proposals: list[TaskProposal],
    upstream_commits: list[UpstreamCommitRecord],
    *,
    token_overlap_threshold: int = 3,
    cosine_threshold: float = 0.35,
) -> list[UpstreamConflict]:
    """Detect whether any proposal matches a feature already merged after base_commit."""
    if not upstream_commits:
        return []

    commit_texts = [commit.subject for commit in upstream_commits]
    conflicts: list[UpstreamConflict] = []

    for proposal in proposals:
        prop_text = f"{proposal.title} {proposal.behavioral_mechanism}"
        prop_tokens = _meaningful_tokens(prop_text)

        vectorizer = TfidfVectorizer(ngram_range=(1, 2), stop_words="english")
        matrix = vectorizer.fit_transform([prop_text, *commit_texts])
        sims = cosine_similarity(matrix[0:1], matrix[1:])[0]

        for idx, commit in enumerate(upstream_commits):
            commit_tokens = _meaningful_tokens(commit.subject)
            matched = sorted(prop_tokens & commit_tokens)
            sim = round(float(sims[idx]), 4)
            if len(matched) >= token_overlap_threshold or sim >= cosine_threshold:
                conflicts.append(
                    UpstreamConflict(
                        task_slug=proposal.slug,
                        commit_sha=commit.commit_sha,
                        commit_subject=commit.subject,
                        similarity=sim,
                        matched_tokens=matched,
                    )
                )
    return conflicts


def evaluate_portfolio_diversity(
    proposals: list[TaskProposal],
    *,
    cartography: RepoCartography,
    max_allowed_cosine: float = 0.35,
    max_allowed_module_jaccard: float = 0.5,
) -> PortfolioPlan:
    """Validate that proposals span distinct behavioral axes, symbols, and meanings."""
    rejection_reasons: list[str] = []

    if len(proposals) < 2:
        rejection_reasons.append("Portfolio must contain at least 2 tasks to evaluate diversity.")

    seen_axes: dict[BehavioralAxis, str] = {}
    for proposal in proposals:
        if proposal.axis in seen_axes:
            rejection_reasons.append(
                f"Duplicate behavioral axis {proposal.axis.value!r} shared by "
                f"{seen_axes[proposal.axis]} and {proposal.slug}."
            )
        seen_axes[proposal.axis] = proposal.slug

    pairwise: list[PairwiseSimilarity] = []
    max_cos = 0.0
    max_jaccard = 0.0

    if len(proposals) >= 2:
        docs = [proposal.semantic_document() for proposal in proposals]
        vectorizer = TfidfVectorizer(ngram_range=(1, 2), stop_words="english")
        tfidf_matrix = vectorizer.fit_transform(docs)
        cos_matrix = cosine_similarity(tfidf_matrix)

        for i in range(len(proposals)):
            for j in range(i + 1, len(proposals)):
                a = proposals[i]
                b = proposals[j]
                cos_val = round(float(cos_matrix[i, j]), 4)
                jaccard_val = round(_jaccard(set(a.target_modules), set(b.target_modules)), 4)
                sym_overlap = sorted(set(a.target_symbols) & set(b.target_symbols))

                max_cos = max(max_cos, cos_val)
                max_jaccard = max(max_jaccard, jaccard_val)

                pairwise.append(
                    PairwiseSimilarity(
                        task_a=a.slug,
                        task_b=b.slug,
                        cosine_similarity=cos_val,
                        module_jaccard=jaccard_val,
                        symbol_overlap=sym_overlap,
                    )
                )

                if cos_val > max_allowed_cosine:
                    rejection_reasons.append(
                        f"Tasks {a.slug} and {b.slug} exceed semantic similarity threshold "
                        f"({cos_val:.3f} > {max_allowed_cosine:.3f})."
                    )
                if jaccard_val > max_allowed_module_jaccard:
                    shared_mods = set(a.target_modules) & set(b.target_modules)
                    multi_component_shared = bool(shared_mods) and all(
                        (mod := cartography.module_by_path(rel)) is not None
                        and (len(mod.classes) >= 2 or mod.line_count >= 500)
                        for rel in shared_mods
                    )
                    if not (multi_component_shared and not sym_overlap):
                        rejection_reasons.append(
                            f"Tasks {a.slug} and {b.slug} target overlapping modules "
                            f"(Jaccard {jaccard_val:.3f} > {max_allowed_module_jaccard:.3f})."
                        )
                if sym_overlap:
                    rejection_reasons.append(
                        f"Tasks {a.slug} and {b.slug} target the same symbol(s): {sym_overlap}."
                    )

    upstream_conflicts = check_upstream_conflicts(proposals, cartography.upstream_commits)
    for conflict in upstream_conflicts:
        rejection_reasons.append(
            f"Task {conflict.task_slug} overlaps upstream commit {conflict.commit_sha[:8]} "
            f"({conflict.commit_subject!r}, similarity={conflict.similarity:.3f})."
        )

    return PortfolioPlan(
        repo=cartography.repo,
        base_commit=cartography.base_commit,
        release_tag=cartography.release_tag,
        tasks=proposals,
        pairwise_metrics=pairwise,
        max_cosine_similarity=round(max_cos, 4),
        max_module_jaccard=round(max_jaccard, 4),
        upstream_conflicts=upstream_conflicts,
        passes_diversity_gate=len(rejection_reasons) == 0,
        rejection_reasons=rejection_reasons,
    )


def build_seeded_portfolio_slots(cartography: RepoCartography) -> list[dict[str, object]]:
    """Build 5 cartography-grounded axis slots ready for Stage 3 contract synthesis."""
    seams_by_axis: dict[str, list[ExtensionSeam]] = {}
    for seam in cartography.seams:
        seams_by_axis.setdefault(seam.axis, []).append(seam)

    modules_by_path = {mod.rel_path: mod for mod in cartography.modules}

    def _module_api_summary(rel_path: str) -> dict[str, object]:
        mod = modules_by_path.get(rel_path)
        if mod is None:
            return {}
        return {
            "classes": {
                c.name: [m.signature for m in c.methods if not m.name.startswith("_") or m.name == "__init__"][:40]
                for c in mod.classes
                if not c.name.startswith("_")
            },
            "functions": [f.signature for f in mod.functions if not f.name.startswith("_")],
        }

    slots: list[dict[str, object]] = []
    for index, axis in enumerate(BehavioralAxis, start=1):
        axis_seams = seams_by_axis.get(axis.value, [])
        primary = axis_seams[0] if axis_seams else None
        existing_api = (
            {primary.module_rel_path: _module_api_summary(primary.module_rel_path)}
            if primary
            else {}
        )
        slots.append(
            {
                "slot_index": index,
                "axis": axis.value,
                "axis_description": AXIS_DESCRIPTIONS[axis],
                "recommended_seam": primary.model_dump() if primary else None,
                "existing_public_api": existing_api,
                "alternative_seams": [s.model_dump() for s in axis_seams[1:]],
                "avoid_upstream_subjects": [
                    commit.subject for commit in cartography.upstream_commits
                ],
            }
        )
    return slots


def _meaningful_tokens(text: str) -> set[str]:
    tokens = set(re.findall(r"[a-z0-9_]{3,}", text.lower()))
    return tokens - _STOP_WORDS


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 0.0
    union = a | b
    return len(a & b) / len(union)
