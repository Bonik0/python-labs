from collections.abc import Set as AbstractSet

from school_lab.models import Evidence
from school_lab.similarity.models import Feature, SubmissionFeatures


def jaccard(left: AbstractSet[Feature], right: AbstractSet[Feature]) -> float | None:
    common = len(left & right)
    union = len(left) + len(right) - common
    return common / union if union else None


def feature_location(item: SubmissionFeatures, feature: Feature) -> Evidence:
    occurrence = item.occurrences[feature][0]
    return Evidence(
        item.submission_id,
        "code",
        occurrence.start_line,
        occurrence.end_line,
    )
