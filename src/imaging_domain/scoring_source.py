"""Fail-closed verification of the single approved XLSX source slice."""

from __future__ import annotations

import hashlib
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from contracts.scoring_slice import BaseTierMeasurementV1
from imaging_domain.scoring_slice import SOURCE_SHA256, SOURCE_SHEET, TEST_CASE_ID

_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_EXPECTED_VALUES = {
    "B23": TEST_CASE_ID,
    "C23": "AICAM切换人像大师模式_后摄_切换动效流畅性",
    "S23": "最大丢帧数：3\n连续丢帧次数：2",
    "T23": "最大丢帧数：4\n连续丢帧次数：2",
    "U23": "最大丢帧数：3\n连续丢帧次数：1",
    "V23": "最大丢帧数：3\n连续丢帧次数：2",
    "X23": "最大丢帧数：1\n连续丢帧次数：0",
    "Y23": "最大丢帧数：1\n连续丢帧次数：1",
    "Z23": "最大丢帧数：12\n连续丢帧数：0",
    "AA23": "最大丢帧数：37\n连续丢帧数：0",
    "AG23": "100分：最大丢帧数：1\n90分：最大丢帧数：2\n80分：最大丢帧数：3\n70分：最大丢帧数：4",
    "AI23": "单次操作连续丢帧33ms次数>2次扣40分，\n连续丢帧100ms次数>0扣40分",
}
_MEASUREMENTS = (
    ("measurement-vivo-v60-run-1", "VIVO V60", "第 1 轮", "S23", 3, 2),
    ("measurement-vivo-v60-run-2", "VIVO V60", "第 2 轮", "T23", 4, 2),
    ("measurement-cn7c-run-1", "CN7C", "第 1 轮", "U23", 3, 1),
    ("measurement-cn7c-run-2", "CN7C", "第 2 轮", "V23", 3, 2),
    ("measurement-cn5c-run-1", "CN5C", "第 1 轮", "X23", 1, 0),
    ("measurement-cn5c-run-2", "CN5C", "第 2 轮", "Y23", 1, 1),
    ("measurement-reno15-run-1", "Reno15 5G", "第 1 轮", "Z23", 12, 0),
    ("measurement-reno15-run-2", "Reno15 5G", "第 2 轮", "AA23", 37, 0),
)


class SourceDriftError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class VerifiedScoringSource:
    path: Path
    sha256: str
    cells: dict[str, str]
    measurements: tuple[BaseTierMeasurementV1, ...]


def verify_scoring_source(path: Path) -> VerifiedScoringSource:
    resolved = path.resolve(strict=True)
    digest = hashlib.sha256(resolved.read_bytes()).hexdigest().upper()
    if digest != SOURCE_SHA256:
        raise SourceDriftError("approved workbook SHA-256 does not match")
    cells = _read_cells(resolved, sheet_name=SOURCE_SHEET, cells=set(_EXPECTED_VALUES))
    if cells != _EXPECTED_VALUES:
        mismatched = sorted(
            cell for cell, expected in _EXPECTED_VALUES.items() if cells.get(cell) != expected
        )
        raise SourceDriftError(f"approved workbook cell drift: {','.join(mismatched)}")
    measurements = tuple(
        BaseTierMeasurementV1(
            measurement_id=key,
            subject=subject,
            run_label=run_label,
            maximum_dropped_frames=maximum,
            source_cell=cell,
            source_text_hash=hashlib.sha256(cells[cell].encode("utf-8")).hexdigest(),
        )
        for key, subject, run_label, cell, maximum, _generic in _MEASUREMENTS
    )
    return VerifiedScoringSource(resolved, digest, cells, measurements)


def generic_continuous_count(measurement_id: str) -> int:
    for key, _subject, _run, _cell, _maximum, generic in _MEASUREMENTS:
        if key == measurement_id:
            return generic
    raise KeyError(measurement_id)


def measurement_order_key(measurement_id: str) -> int:
    """Return the approved workbook order; unknown facts sort after frozen facts."""

    for index, (key, *_rest) in enumerate(_MEASUREMENTS):
        if key == measurement_id:
            return index
    return len(_MEASUREMENTS)


def _read_cells(path: Path, *, sheet_name: str, cells: set[str]) -> dict[str, str]:
    try:
        with zipfile.ZipFile(path) as archive:
            shared = _shared_strings(archive)
            sheet_path = _sheet_path(archive, sheet_name)
            root = ElementTree.fromstring(archive.read(sheet_path))
    except (KeyError, zipfile.BadZipFile, ElementTree.ParseError) as exc:
        raise SourceDriftError("approved workbook structure is invalid") from exc
    values: dict[str, str] = {}
    for element in root.findall(f".//{{{_MAIN_NS}}}c"):
        reference = element.attrib.get("r")
        if reference not in cells:
            continue
        cell_type = element.attrib.get("t")
        value_node = element.find(f"{{{_MAIN_NS}}}v")
        if cell_type == "inlineStr":
            value = "".join(node.text or "" for node in element.findall(f".//{{{_MAIN_NS}}}t"))
        elif value_node is None:
            value = ""
        elif cell_type == "s":
            try:
                value = shared[int(value_node.text or "")]
            except (ValueError, IndexError) as exc:
                raise SourceDriftError("approved workbook shared string is invalid") from exc
        else:
            value = value_node.text or ""
        values[reference] = value.replace("\r\n", "\n").replace("\r", "\n")
    return values


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    try:
        root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
    except KeyError:
        return []
    return [
        "".join(node.text or "" for node in item.findall(f".//{{{_MAIN_NS}}}t"))
        for item in root.findall(f"{{{_MAIN_NS}}}si")
    ]


def _sheet_path(archive: zipfile.ZipFile, sheet_name: str) -> str:
    workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
    relationship_id: str | None = None
    for sheet in workbook.findall(f".//{{{_MAIN_NS}}}sheet"):
        if sheet.attrib.get("name") == sheet_name:
            relationship_id = sheet.attrib.get(f"{{{_REL_NS}}}id")
            break
    if relationship_id is None:
        raise SourceDriftError("approved worksheet is missing")
    relationships = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    target: str | None = None
    for relationship in relationships.findall(f"{{{_PACKAGE_REL_NS}}}Relationship"):
        if relationship.attrib.get("Id") == relationship_id:
            target = relationship.attrib.get("Target")
            break
    if target is None or re.match(r"^[A-Za-z]+:", target) or target.startswith("/"):
        raise SourceDriftError("approved worksheet relationship is invalid")
    normalized = PurePosixPath("xl", target).as_posix()
    if ".." in PurePosixPath(normalized).parts:
        raise SourceDriftError("approved worksheet relationship escapes the workbook")
    return normalized
