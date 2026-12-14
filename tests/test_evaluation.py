import pytest

from school_lab.similarity.evaluation import (
    candidate_metrics,
    choose_threshold,
    metrics,
)


def test_notebook_example():
    rows = [(True, 0.6)] * 18 + [(False, 1)] * 6 + [(True, 0)] * 12 + [(False, 0)] * 5
    m = metrics(rows, 0.6)
    assert [m[key] for key in ("TP", "FP", "TN", "FN")] == [18, 6, 5, 12]
    assert m["precision"] == 0.75
    assert m["recall"] == 0.6
    assert m["f1"] == pytest.approx(2 / 3)


def test_abstentions():
    m = metrics([(True, None), (False, None), (True, 1)], 0.5)
    assert m["abstention_rate"] == 2 / 3
    assert m["positive_abstentions"] == 1
    assert m["recall"] == 1
    assert m["operational_recall"] == 0.5
    assert m["FP"] == m["TN"] == m["FN"] == 0


def test_undefined():
    for key in ("precision", "recall", "operational_recall", "abstention_rate", "f1"):
        assert metrics([], 0)[key] is None
    assert choose_threshold([(True, None)]) == 1.000001


def test_threshold_and_tie():
    assert choose_threshold([(True, 0.7), (False, 0.5), (True, 0.9)]) == 0.7
    # F1 = 2/3 both at 0.9 and 0.3.
    assert (
        choose_threshold([(True, 0.9), (False, 0.6), (False, 0.5), (True, 0.3)]) == 0.9
    )
    assert choose_threshold([(True, 0)]) == 0


def test_retrieval():
    assert candidate_metrics({1}, {1, 2}, 3)["candidate_recall"] == 1
    partial = candidate_metrics({1, 2}, {2, 3}, 4)
    assert (
        partial["candidate_recall"]
        == partial["recall_loss"]
        == partial["reduction"]
        == 0.5
    )
    assert candidate_metrics(set(), set(), 0)["candidate_recall"] is None
