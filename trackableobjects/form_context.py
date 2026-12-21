"""What a follow-up's conditions may look at beyond its own answers (COSO forms, 4 Dec 2026).

- ``previous``: for each field, the latest earlier answer among the record's follow-ups, any
  event, oldest first so the newest wins. It carries questions from visit to visit ("as long as
  the answer has not been Yes") and from one form to the next (social audit F2 → F3 → F4: the
  forms use the same field names on purpose).
- ``unit``: the record's village (its first administrative-level answer): population by sex and
  zone, e.g. F2's beneficiaries taken from the village population.

The app builds the same context from what it holds (``mobile/src/lib/forms/context.ts``).
"""
from administrativelevels.models import AdministrativeUnit

from .models import FollowUpEventResponse

UNIT_ATTRIBUTES = ("population_male", "population_female", "zone")


def previous_answers(instance, current=None) -> dict:
    responses = FollowUpEventResponse.objects.filter(trackable_object_instance=instance)
    if current is not None:
        responses = responses.exclude(pk=current.pk).filter(created_at__lt=current.created_at)
    previous = {}
    for answers in responses.order_by("created_at", "id").values_list("jsonForm", flat=True):
        if isinstance(answers, dict):
            previous.update({k: v for k, v in answers.items() if v not in (None, "", [])})
    return previous


def record_unit(instance) -> dict:
    answers = instance.jsonForm if isinstance(instance.jsonForm, dict) else {}
    for page in (instance.trackable_object.jsonForm or {}).get("form", []):
        for name, prop in page.get("page", {}).get("properties", {}).items():
            if prop.get("type") != "administrative_level" or answers.get(name) in (None, ""):
                continue
            try:
                unit = AdministrativeUnit.objects.filter(pk=int(answers[name])).values(*UNIT_ATTRIBUTES).first()
            except (TypeError, ValueError):
                continue
            return unit or {}
    return {}


def response_context(instance, current=None) -> dict:
    """Context for a follow-up of ``instance``; ``current`` is the response being corrected
    (only answers given before it count)."""
    if instance is None:
        return {}
    return {"previous": previous_answers(instance, current), "unit": record_unit(instance)}
