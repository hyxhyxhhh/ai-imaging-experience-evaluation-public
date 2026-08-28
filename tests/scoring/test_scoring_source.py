from pathlib import Path

import pytest

from imaging_domain.scoring_source import SourceDriftError, verify_scoring_source

ROOT = Path(__file__).resolve().parents[2]
WORKBOOK = (
    ROOT
    / "data"
    / "controlled_sources"
    / "feishu_exports"
    / "2026-07-30"
    / "05_test_cases_and_results"
    / "基础体验打分模型_测试用例_数据采集.xlsx"
)

pytestmark = pytest.mark.skipif(
    not WORKBOOK.is_file(),
    reason="approved scoring source is not provisioned in this checkout",
)


def test_approved_workbook_cells_and_measurements_are_exact() -> None:
    verified = verify_scoring_source(WORKBOOK)
    assert verified.sha256 == "22428990EDB941761D5EFE41B7ED9FB52E1979EA537431BFAF2FC9D7750B627F"
    assert [(item.subject, item.maximum_dropped_frames) for item in verified.measurements] == [
        ("VIVO V60", 3),
        ("VIVO V60", 4),
        ("CN7C", 3),
        ("CN7C", 3),
        ("CN5C", 1),
        ("CN5C", 1),
        ("Reno15 5G", 12),
        ("Reno15 5G", 37),
    ]


def test_hash_drift_fails_closed(tmp_path: Path) -> None:
    changed = tmp_path / "changed.xlsx"
    changed.write_bytes(WORKBOOK.read_bytes() + b"drift")
    with pytest.raises(SourceDriftError, match="SHA-256"):
        verify_scoring_source(changed)
