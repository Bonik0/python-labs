import json
import random
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data" / "lab2"


def rows(name):
    return [
        json.loads(line)
        for line in (DATA / name).read_text(encoding="utf-8").splitlines()
    ]


def test_labelled_corpus():
    docs = {d["submission_id"]: d for d in rows("submissions.jsonl")}
    origins = {d["submission_id"]: d for d in rows("provenance.jsonl")}
    assert len(docs) >= 30 and docs.keys() == origins.keys()
    split = json.loads((DATA / "split.json").read_text())
    groups = {family: key for key in ("validation", "test") for family in split[key]}
    families = sorted(groups)
    assert set(split["validation"]).isdisjoint(split["test"])
    for batch in (families[:8], families[8:]):
        random.Random(split["seed"]).shuffle(batch)
        mid = len(batch) // 2
        assert all(groups[f] == "validation" for f in batch[:mid])
        assert all(groups[f] == "test" for f in batch[mid:])
    public = {d["submission_id"]: d for d in rows("../submissions.jsonl")}
    assert {
        sid
        for sid, info in origins.items()
        if info["source"] == "data/submissions.jsonl"
    } == public.keys()
    assert all(docs[sid] == doc for sid, doc in public.items())
    assert set(split["functional_only"]).isdisjoint(groups)
    for sid, info in origins.items():
        assert info["assignment_id"] == docs[sid]["assignment_id"]
        assert (
            info["family_id"] in groups or info["family_id"] in split["functional_only"]
        )
        if "reference_id" in info:
            assert info["reference_id"] in public
            assert info["parent_id"] is None
        parent = info["parent_id"]
        if parent:
            assert origins[parent]["family_id"] == info["family_id"]
            code = docs[parent]["code"]
            if info["variant"] == "renamed":
                name = code.split("def solve(")[1].split(")")[0]
                code = code.replace(name, "inputs")
            assert docs[sid]["code"] == code
    seen = set()
    labels = {"validation": set(), "test": set()}
    pairs = rows("pairs.jsonl")
    for pair in pairs:
        left, right = pair["left_submission_id"], pair["right_submission_id"]
        key = frozenset((left, right))
        assert key not in seen
        seen.add(key)
        a, b = docs[left], docs[right]
        assert (
            a["assignment_id"] == b["assignment_id"]
            and a["student_id"] != b["student_id"]
        )
        f, g = origins[left]["family_id"], origins[right]["family_id"]
        assert groups[f] == groups[g]
        assert pair["derivation_relation"] == (f == g)
        labels[groups[f]].add(pair["derivation_relation"])
        if pair["template_only"]:
            assert f != g and a["template_id"] == b["template_id"] == "template-01"
            assert all(
                d["code"].startswith("from typing import Iterable\n") for d in (a, b)
            )
    assert all(values == {True, False} for values in labels.values())
    assert len(set().union(*seen)) >= 30
    assert len(seen) >= 40 and sum(p["template_only"] for p in pairs) >= 5
