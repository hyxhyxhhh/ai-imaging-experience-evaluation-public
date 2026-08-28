"""Knowledge export manifest v1 with lineage and deterministic integrity gates."""

import hashlib
import re
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Annotated, Literal
from urllib.parse import unquote

from pydantic import AnyUrl, Field, UrlConstraints, field_validator, model_validator

from contracts.domain_v1.common import (
    AwareDatetime,
    ContractV1Model,
    Identifier,
    PermissionScopeId,
    Sha256,
    canonical_json_bytes,
    validate_json_size,
)
from contracts.domain_v1.enums import Classification, PublicationZone

KNOWLEDGE_EXPORT_MANIFEST_SCHEMA_VERSION: Literal["knowledge-export-manifest.v1"] = (
    "knowledge-export-manifest.v1"
)


class KnowledgeExportFormat(StrEnum):
    MARKDOWN = "md"
    DOCX = "docx"
    PDF = "pdf"
    TEXT = "txt"
    XLSX = "xlsx"
    CSV = "csv"
    JSON = "json"


_FORMAT_SUFFIXES: dict[KnowledgeExportFormat, frozenset[str]] = {
    KnowledgeExportFormat.MARKDOWN: frozenset({".md"}),
    KnowledgeExportFormat.DOCX: frozenset({".docx"}),
    KnowledgeExportFormat.PDF: frozenset({".pdf"}),
    KnowledgeExportFormat.TEXT: frozenset({".txt"}),
    KnowledgeExportFormat.XLSX: frozenset({".xlsx"}),
    KnowledgeExportFormat.CSV: frozenset({".csv"}),
    KnowledgeExportFormat.JSON: frozenset({".json"}),
}

ApprovedSourceUri = Annotated[
    AnyUrl,
    UrlConstraints(allowed_schemes=["https", "storage"], host_required=True),
]


class KnowledgeExportFileV1(ContractV1Model):
    file_id: Identifier
    path: Annotated[str, Field(min_length=1, max_length=500)]
    source_uri: ApprovedSourceUri
    source_object_id: Identifier | None = None
    original_title: Annotated[str, Field(min_length=1, max_length=300)]
    source_version: Annotated[str, Field(min_length=1, max_length=80)]
    export_format: KnowledgeExportFormat
    classification: Classification
    publication_zone: PublicationZone
    sha256: Sha256
    size_bytes: int = Field(ge=0, le=2_000_000_000)
    permission_scope_id: PermissionScopeId
    notes: Annotated[str, Field(max_length=1_000)]

    @field_validator("path", mode="before")
    @classmethod
    def validate_path(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("path must be a string")
        if value != value.strip():
            raise ValueError("path must not contain surrounding whitespace")
        if "\\" in value or re.match(r"^[A-Za-z]:", value):
            raise ValueError("path must be a relative POSIX path without a drive")
        path = PurePosixPath(value)
        if (
            path.is_absolute()
            or value != path.as_posix()
            or value.endswith("/")
            or path.name in {"", ".", ".."}
            or ".." in path.parts
        ):
            raise ValueError("path must be canonical and remain within the batch")
        return value

    @field_validator("source_uri")
    @classmethod
    def validate_source_uri(cls, value: AnyUrl) -> AnyUrl:
        decoded = unquote(str(value))
        if value.username is not None or value.password is not None:
            raise ValueError("sourceUri cannot contain credentials")
        if value.query is not None or value.fragment is not None:
            raise ValueError("sourceUri cannot contain query parameters or fragments")
        if "\\" in decoded or re.search(
            r"(?:^|[/=?#])(?:[A-Za-z]:/|Users/|home/)",
            decoded,
            re.IGNORECASE,
        ):
            raise ValueError("sourceUri cannot contain an OS-local absolute path")
        return value

    @model_validator(mode="after")
    def validate_format_matches_path(self) -> "KnowledgeExportFileV1":
        if PurePosixPath(self.path).suffix.lower() not in _FORMAT_SUFFIXES[
            self.export_format
        ]:
            raise ValueError("exportFormat does not match path suffix")
        return self


class ManifestIntegrityV1(ContractV1Model):
    algorithm: Literal["sha256"] = "sha256"
    file_count: int = Field(ge=1, le=10_000)
    total_size_bytes: int = Field(ge=0, le=2_000_000_000_000)
    content_set_hash: Sha256


def calculate_content_set_hash(files: list[KnowledgeExportFileV1]) -> str:
    records = [
        item.model_dump(mode="json", by_alias=True)
        for item in sorted(files, key=lambda candidate: candidate.path)
    ]
    return hashlib.sha256(canonical_json_bytes(records)).hexdigest()


class KnowledgeExportManifestV1(ContractV1Model):
    schema_version: Literal["knowledge-export-manifest.v1"] = (
        KNOWLEDGE_EXPORT_MANIFEST_SCHEMA_VERSION
    )
    export_batch_id: Identifier
    exported_at: AwareDatetime
    exported_by: Identifier
    knowledge_version: Annotated[str, Field(min_length=1, max_length=128)]
    items: list[KnowledgeExportFileV1] = Field(min_length=1, max_length=10_000)
    integrity: ManifestIntegrityV1

    @model_validator(mode="after")
    def validate_integrity(self) -> "KnowledgeExportManifestV1":
        paths = [item.path for item in self.items]
        identifiers = [item.file_id for item in self.items]
        source_versions = [
            (str(item.source_uri), item.source_version, item.export_format)
            for item in self.items
        ]
        if len(paths) != len(set(paths)) or len(identifiers) != len(set(identifiers)):
            raise ValueError("manifest file IDs and paths must be unique")
        if len(source_versions) != len(set(source_versions)):
            raise ValueError("sourceUri/sourceVersion/exportFormat must be unique")
        if self.integrity.file_count != len(self.items):
            raise ValueError("integrity fileCount does not match items")
        if self.integrity.total_size_bytes != sum(
            item.size_bytes for item in self.items
        ):
            raise ValueError("integrity totalSizeBytes does not match items")
        if self.integrity.content_set_hash != calculate_content_set_hash(self.items):
            raise ValueError("integrity contentSetHash does not match items")
        validate_json_size(
            self.model_dump(mode="json", by_alias=True),
            maximum=8_000_000,
        )
        return self
