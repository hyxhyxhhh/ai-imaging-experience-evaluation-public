import json
from pathlib import Path

from imaging_domain.formal_service import PostgresScoringAnswerGateway

GOLDENS = Path(__file__).resolve().parents[1] / "fixtures" / "scoring" / "task005b-goldens.json"


def test_twenty_eight_natural_language_goldens_are_frozen_and_deterministic() -> None:
    cases = json.loads(GOLDENS.read_text(encoding="utf-8"))
    assert len(cases) == 28
    assert len({case["id"] for case in cases}) == 28
    for case in cases:
        parsed = PostgresScoringAnswerGateway._parse(case["question"])
        if case["kind"] is None:
            assert parsed is None, case["id"]
        else:
            assert parsed == (case["kind"], tuple(case["subjects"])), case["id"]
