from collections.abc import KeysView, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal, NamedTuple

from school_lab.models import Evidence

Token = tuple[str, str]
Feature = tuple[Token, ...]
Ranges = tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class SimilarityConfig:
    method: str = "token-jaccard"
    version: str = "1.1"
    n: int = 3
    template_policy: str = "exact-block-windows-v1"
    evidence_limit: int = 3

    def __post_init__(self) -> None:
        if self.n < 1:
            raise ValueError("Размер окна должен быть положительным")
        if self.evidence_limit < 0:
            raise ValueError("Лимит свидетельств не может быть отрицательным")


class CacheKey(NamedTuple):
    submission_hash: str
    config_hash: str


@dataclass(frozen=True, slots=True)
class LocatedToken:
    value: Token
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class Occurrence:
    feature: Feature
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class SubmissionFeatures:
    submission_id: str
    template_ranges: Ranges
    occurrences: Mapping[Feature, tuple[Occurrence, ...]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    error: str | None = None

    @property
    def features(self) -> KeysView[Feature]:
        return self.occurrences.keys()


@dataclass(frozen=True, slots=True)
class MatchEvidence:
    feature: Feature
    left: Evidence
    right: Evidence


@dataclass(frozen=True, slots=True)
class PairResult:
    status: Literal["ok", "insufficient_data", "invalid_source"]
    score: float | None
    explanation: str
    evidence: tuple[MatchEvidence, ...]
    template_evidence: tuple[Evidence, ...]


@dataclass(frozen=True, slots=True)
class PairReport:
    left_submission_id: str
    right_submission_id: str
    assignment_id: str
    analyzer_id: str
    analyzer_version: str
    config_hash: str
    result: PairResult
    review_required: bool | None = None
