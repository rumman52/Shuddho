from uuid import UUID

from pydantic import Field

from .schemas import StrictModel, UploadRequest


class DocumentVersionCreate(UploadRequest):
    expected_version_id: UUID


class DocumentVersionRestore(StrictModel):
    expected_version_id: UUID


class DocumentTransition(StrictModel):
    expected_version_id: UUID
    expected_revision: int = Field(ge=1)
