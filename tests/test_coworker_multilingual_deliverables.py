"""Regression contract for per-deliverable multilingual Coworker briefs."""

import pytest
from pydantic import ValidationError

from services.coworker.task_brief_schemas import TaskBrief, canonical_brief_data, canonical_brief_digest


def test_reviewed_brief_binds_each_deliverable_language_without_collapsing_context():
    brief = TaskBrief.model_validate({
        "objective": "এই নোটগুলো থেকে বাংলায় সিদ্ধান্তগুলো লেখো। টিমের জন্য ইংরেজিতে একটা ইমেইল ড্রাফট করো।",
        "constraints": ["Keep names, amounts, and deadlines grounded in the notes."],
        "deliverables": ["বাংলা সিদ্ধান্তের brief", "English email draft"],
        "source_ids": ["00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"],
        "output_language": "auto",
        "interaction_language": "bn",
        "source_languages": ["bn", "en"],
        "timezone": "Asia/Dhaka",
        "deliverable_languages": {
            "বাংলা সিদ্ধান্তের brief": "bn",
            "English email draft": "en",
        },
    })

    data = canonical_brief_data(brief)
    assert data["interaction_language"] == "bn"
    assert data["source_languages"] == ["bn", "en"]
    assert data["timezone"] == "Asia/Dhaka"
    assert data["deliverable_languages"] == {
        "বাংলা সিদ্ধান্তের brief": "bn",
        "English email draft": "en",
    }
    assert brief.output_language == "auto"
    binding = dict(owner_id="synthetic-owner", conversation_id="synthetic-conversation",
                   message_id="synthetic-message", sequence=1)
    digest = canonical_brief_digest(brief, [], {}, **binding)
    assert len(digest) == 64
    revised = TaskBrief.model_validate({
        **data,
        "deliverable_languages": {**data["deliverable_languages"], "English email draft": "ar"},
    })
    assert canonical_brief_digest(revised, [], {}, **binding) != digest


@pytest.mark.parametrize("fields", [
    {"deliverable_languages": {"Unknown deliverable": "ar"}},
    {"deliverable_languages": {"Report": "auto"}},
    {"interaction_language": "Spanish"},
    {"source_languages": ["<invalid>"]},
    {"timezone": "Not/A-Timezone"},
])
def test_reviewed_brief_rejects_invalid_language_context(fields):
    with pytest.raises(ValidationError):
        TaskBrief.model_validate({"objective": "Create a report", "deliverables": ["Report"], **fields})
