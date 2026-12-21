from collections import Counter
from collections.abc import Iterable
from collections.abc import Set as AbstractSet

Row = tuple[bool, float | None]


def ratio(a: int, b: int) -> float | None:
    return a / b if b else None


def classify(actual: bool, decision: bool | None) -> str:
    if decision is None:
        return "abstain"
    return ("T" if actual == decision else "F") + ("P" if decision else "N")


def metrics(rows: Iterable[Row], threshold: float) -> dict:
    counts = Counter()
    for actual, score in rows:
        counts[classify(actual, None if score is None else score >= threshold)] += 1
        if actual and score is None:
            counts["positive_abstentions"] += 1
    tp, fp, tn, fn, undefined, missed = (
        counts[k] for k in ("TP", "FP", "TN", "FN", "abstain", "positive_abstentions")
    )
    total = tp + fp + tn + fn + undefined
    return {
        "total": total,
        "TP": tp,
        "FP": fp,
        "TN": tn,
        "FN": fn,
        "undefined": undefined,
        "positive_abstentions": missed,
        "precision": ratio(tp, tp + fp),
        "recall": ratio(tp, tp + fn),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
        "abstention_rate": ratio(undefined, total),
        "operational_recall": ratio(tp, tp + fn + missed),
    }


def choose_threshold(rows: Iterable[Row]) -> float:
    data = list(rows)
    thresholds = {0.0, 1.000001} | {score for _, score in data if score is not None}

    def rank(t: float) -> tuple[float, float]:
        f1 = metrics(data, t)["f1"]
        return (-1 if f1 is None else f1, t)

    return max(thresholds, key=rank)


def candidate_metrics(
    relevant: AbstractSet, candidates: AbstractSet, total: int
) -> dict:
    missing = len(relevant - candidates)
    recall = ratio(len(relevant) - missing, len(relevant))
    return {
        "eligible": total,
        "candidates": len(candidates),
        "relevant": len(relevant),
        "missed": missing,
        "candidate_recall": recall,
        "recall_loss": None if recall is None else 1 - recall,
        "reduction": 1 - len(candidates) / total if total else None,
    }
