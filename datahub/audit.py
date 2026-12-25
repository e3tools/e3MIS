"""Writes the trace of answers corrected in the MIS (``AnswerEdit``)."""
from trackableobjects.models import TrackableObjectInstance
from utils.submission_table import extract_schema_fields

from .models import AnswerEdit


def _blank(value):
    return None if value in (None, "", [], {}) else value


def record_edits(target, old, new, user, reason="", schema_json=None):
    """One ``AnswerEdit`` per answer that differs between ``old`` and ``new`` (flat answer dicts)
    of ``target`` (a record or a follow-up response). An empty answer and a missing one are the
    same. Returns the rows created."""
    old = old if isinstance(old, dict) else {}
    new = new if isinstance(new, dict) else {}
    labels = {f["name"]: str(f["label"]) for f in extract_schema_fields(schema_json or {})}
    link = {"record": target} if isinstance(target, TrackableObjectInstance) else {"response": target}
    edits = [
        AnswerEdit(
            field=key, label=labels.get(key, "")[:500], old_value=_blank(old.get(key)),
            new_value=_blank(new.get(key)), reason=(reason or "").strip(), edited_by=user, **link,
        )
        for key in sorted(set(old) | set(new))
        if _blank(old.get(key)) != _blank(new.get(key))
    ]
    return AnswerEdit.objects.bulk_create(edits)


def history(target, limit=50):
    """The latest corrections of a record or response, newest first."""
    return target.answer_edits.select_related("edited_by")[:limit]
