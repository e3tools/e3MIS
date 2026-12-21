"""Server-side check of answers sent by the field app, reusing the MIS form parser.

The app renders forms itself (offline), so the server re-checks every submission with the same
Django form the MIS screens build from the schema (``utils.json_form_parser``). Differences from a
browser POST:

- Every page of the schema is checked (the web screens only render page 0).
- Fields hidden by display conditions are dropped: not required and not stored.
- File fields are not uploaded with the answers. The app sends the marker ``"Attachment"`` and
  uploads the file separately; a required file field only needs the marker.
- The "use my location" button is a widget, not an answer, and is ignored.
- ``validators.min_field`` (field app extension): a date or number must not be before/below
  another answer of the same form, e.g. the planned end of works after their start (COSO 1.17).
- ``validators.min_value`` / ``max_value`` of numbers: the MIS form only sets them on the browser
  input, so they are checked here for the app (e.g. an execution rate of at most 100 %).
- ``validators.max_field``: a number must not be above another answer, e.g. the women among the
  workers present not more than the workers present (COSO 2.15, Brice 5 Nov 2026).

Field app extensions for the COSO forms of 4 Dec 2026 (the app reads them the same way, in
``mobile/src/lib/forms/schema.ts``):

- A condition, ``min_field``/``max_field`` or an ``auto`` source may name ``previous:<field>``
  (the latest earlier answer to that field among the record's follow-ups, any event),
  ``unit:<attribute>`` (the record's village: ``population_male``, ``population_female``, ``zone``)
  or ``record:<field>`` (the record's answer). See ``trackableobjects/form_context.py``.
- Operators ``is_empty``, ``not_empty`` and ``is_not`` (different *or* not answered: "as long as
  the answer has not been Yes"). ``ref`` compares with another answer instead of ``value``, with
  an optional ``ref_scale`` / ``ref_offset`` (expected = offset + scale × answer).
- ``options.auto``: ``[{conditions, value | from}]``, the first rule that holds gives the answer;
  the server sets it, whatever the phone sent. No rule holds → an ordinary question.
- ``options.choices_by``: ``[{conditions, choices}]``, the first rule that holds limits the choices.
- ``validators.exclusive``: a choice that cannot be ticked with others ("Aucun …").
- ``validators.total_with`` + ``total_min``: this number and another one together reach a minimum.
- ``options.warnings`` are shown by the app only; the server ignores them (the tool warns).
"""
from django import forms

from trackableobjects import visibility
from utils.dynamic_form_io import build_json_form
from utils.json_form_parser import (
    evaluate_condition,
    evaluate_multiple_conditions,
    parse_custom_jsonschema,
    schema_requires_assigned_units,
)

ATTACHMENT = "Attachment"


def pages(schema) -> list[dict]:
    if isinstance(schema, dict) and isinstance(schema.get("form"), list):
        return schema["form"]
    return []


def field_options(schema) -> dict:
    """Options (label, order, dependencies…) of every field, across pages."""
    merged = {}
    for page in pages(schema):
        merged.update(page.get("options", {}).get("fields", {}))
    return merged


def is_empty(value) -> bool:
    return value is None or value == "" or value == []


def resolve(name, answers, parent, context):
    """An answer of this form, or ``previous:`` / ``unit:`` / ``record:`` (see the module doc)."""
    if not name:
        return None
    for prefix, source in (("previous:", context.get("previous")), ("unit:", context.get("unit")),
                           ("record:", parent)):
        if name.startswith(prefix):
            return (source or {}).get(name[len(prefix):])
    return answers.get(name)


def _same(value, expected, numeric) -> bool:
    if numeric:
        try:
            return float(value) == float(expected)
        except (TypeError, ValueError):
            pass
    return bool(evaluate_condition(value, "equals", expected))


def condition_holds(condition, answers, parent, context) -> bool:
    name = condition.get("field")
    value = parent.get(name) if condition.get("is_parent_form") else resolve(name, answers, parent, context)
    operator = condition.get("operator", "equals")
    if operator == "is_empty":
        return is_empty(value)
    if operator == "not_empty":
        return not is_empty(value)
    expected, numeric = condition.get("value", ""), False
    if condition.get("ref"):
        expected = resolve(condition["ref"], answers, parent, context)
        if is_empty(expected):
            return False
        if condition.get("ref_scale") is not None or condition.get("ref_offset") is not None:
            try:
                scale = 1 if condition.get("ref_scale") is None else float(condition["ref_scale"])
                expected = float(condition.get("ref_offset") or 0) + scale * float(expected)
            except (TypeError, ValueError):
                return False
            numeric = True
    if operator == "is_not":
        return is_empty(value) or not _same(value, expected, numeric)
    if is_empty(value):
        return False
    if operator in ("equals", "not_equals"):
        return _same(value, expected, numeric) == (operator == "equals")
    return bool(evaluate_condition(value, operator, expected))


def conditions_hold(conditions, answers, parent, context) -> bool:
    if not conditions:
        return True
    results = [condition_holds(c, answers, parent, context) for c in conditions]
    return bool(evaluate_multiple_conditions(conditions, results))


def auto_value(meta, answers, parent, context):
    """The answer an ``auto`` field takes, or None when no rule holds (the agent answers)."""
    for rule in meta.get("auto") or []:
        if not conditions_hold(rule.get("conditions") or [], answers, parent, context):
            continue
        value = resolve(rule["from"], answers, parent, context) if rule.get("from") else rule.get("value")
        if not is_empty(value):
            return value
    return None


def allowed_choices(meta, answers, parent, context):
    """The choices a ``choices_by`` field offers here, or None when it offers them all."""
    for rule in meta.get("choices_by") or []:
        if conditions_hold(rule.get("conditions") or [], answers, parent, context):
            return list(rule.get("choices") or [])
    return None


def _is_shown(meta, answers, parent_data, context=None) -> bool:
    dependencies = meta.get("dependencies") or {}
    if not dependencies:
        return True
    if "conditions" in dependencies:
        return conditions_hold(dependencies["conditions"], answers, parent_data, context or {})
    # Old format: {field: {operator, value, is_parent_form}}, all must hold.
    for dep_field, config in dependencies.items():
        source = parent_data if config.get("is_parent_form") else answers
        if not evaluate_condition(source.get(dep_field), config.get("operator", "equals"), config.get("value", "")):
            return False
    return True


def _form_value(value, field):
    """Answers arrive as JSON; turn them into what a bound Django field expects."""
    if isinstance(field, forms.TypedChoiceField) and isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return ""
    return value


def validate_answers(schema, answers, *, user, parent_data=None, context=None):
    """Return ``(clean_answers, errors)``. ``errors`` maps field names to messages.

    ``context``: ``{"previous": {…}, "unit": {…}}`` for follow-ups (form_context.response_context).
    """
    if not isinstance(answers, dict):
        return None, {"__all__": ["Answers must be an object."]}
    parent_data = parent_data or {}
    context = context or {}
    options = field_options(schema)
    # Answers the server works out itself (e.g. beneficiaries from the village's population).
    answers = dict(answers)
    for name, meta in options.items():
        if meta.get("auto") and (value := auto_value(meta, answers, parent_data, context)) is not None:
            answers[name] = value
    unit_ids = []
    if any(schema_requires_assigned_units(schema, i) for i in range(len(pages(schema)))):
        unit_ids = visibility.own_unit_ids_with_descendants(user)

    clean, errors = {}, {}
    for index in range(len(pages(schema))):
        form_class = parse_custom_jsonschema(
            schema, page_index=index, administrative_level_ids=unit_ids, parent_form_data=parent_data
        )
        form = form_class()
        data, file_fields = {}, {}
        for name, field in list(form.fields.items()):
            if name == "get_geoloc":
                del form.fields[name]
                continue
            if not _is_shown(options.get(name, {}), answers, parent_data, context):
                del form.fields[name]
                continue
            if isinstance(field, forms.FileField):
                file_fields[name] = field
                del form.fields[name]
                continue
            if name in answers:
                data[name] = _form_value(answers[name], field)
        for name, field in file_fields.items():
            if answers.get(name) == ATTACHMENT:
                clean[name] = ATTACHMENT
            elif field.required:
                errors[name] = ["This file is required."]
        bound = form_class(data=data)
        bound.fields = form.fields
        if bound.is_valid():
            clean.update(build_json_form(bound))
        else:
            errors.update({name: [str(m) for m in messages] for name, messages in bound.errors.items()})
    errors.update(_cross_field_errors(schema, clean, errors, parent_data, context))
    return (None, errors) if errors else (clean, {})


def _compare(value, other) -> int:
    """-1, 0 or 1. Numbers as numbers; ISO dates compare as text."""
    try:
        a, b = float(value), float(other)
    except (TypeError, ValueError):
        a, b = str(value), str(other)
    return (a > b) - (a < b)


def _cross_field_errors(schema, clean, errors, parent=None, context=None) -> dict:
    found = {}
    parent, context = parent or {}, context or {}
    options = field_options(schema)
    for page in pages(schema):
        for name, prop in page.get("page", {}).get("properties", {}).items():
            validators = prop.get("validators") or {}
            # The MIS form only puts min/max on the browser input; check them here for the app.
            if prop.get("type") in ("number", "integer") and name not in errors and clean.get(name) not in (None, ""):
                for key, wrong, message in (
                    ("min_value", -1, "Must be at least {limit}."),
                    ("max_value", 1, "Must be at most {limit}."),
                ):
                    limit = validators.get(key)
                    if limit not in (None, "") and name not in found and _compare(clean[name], limit) == wrong:
                        found[name] = [message.format(limit=limit)]
            for key, wrong, message in (
                ("min_field", -1, "Must not be before “{label}”."),
                ("max_field", 1, "Must not be more than “{label}”."),
            ):
                other = validators.get(key)
                if not other or name in errors or name in found:
                    continue
                limit = resolve(other, clean, parent, context)
                if is_empty(clean.get(name)) or is_empty(limit):
                    continue
                if _compare(clean[name], limit) == wrong:
                    label = validators.get(f"{key}_label") or options.get(other, {}).get("label") or other
                    found[name] = [message.format(label=label)]
            if name in errors or name in found or is_empty(clean.get(name)):
                continue
            meta = options.get(name, {})
            # Only the choices that fit an earlier answer, e.g. related investments of the sub-sector.
            allowed = allowed_choices(meta, clean, parent, context)
            chosen = clean[name] if isinstance(clean[name], list) else [clean[name]]
            if allowed is not None and (wrong_choices := [c for c in chosen if c not in allowed]):
                found[name] = [f"Not a choice here: {', '.join(map(str, wrong_choices))}."]
                continue
            exclusive = validators.get("exclusive")
            if exclusive and isinstance(clean[name], list) and exclusive in clean[name] and len(clean[name]) > 1:
                found[name] = [f"“{exclusive}” cannot be chosen with other answers."]
                continue
            other = validators.get("total_with")
            if other and validators.get("total_min") not in (None, "") and not is_empty(clean.get(other)):
                try:
                    total = float(clean[name]) + float(clean[other])
                except (TypeError, ValueError):
                    continue
                if total < float(validators["total_min"]):
                    label = options.get(other, {}).get("label") or other
                    found[name] = [f"Together with “{label}”, must be at least {validators['total_min']}."]
    return found
