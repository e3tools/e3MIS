"""The data tables of the MIS: one per form, plus check-ins, validations, positions and edits.

Every table is rows = observations, columns = variables, and carries the same identifiers
(row, site, sub-project record) and the same audit columns (who, where, when), so that tables can
be merged for analysis (Brice, 20 Nov 2026). The page and the CSV/Excel download use the same
columns. Times are in the programme's timezone. Nothing here comes from a phone's clock: form
start/end are the check-in and check-out of the visit the form was filled in, when there is one.
"""
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext as _

from fieldmonitoring.core import clock
from fieldmonitoring.core.models import ProgrammeConfig
from fieldmonitoring.registry.models import ProvisionalCoordinate
from fieldmonitoring.visits.models import Visit, VisitEvent
from fieldmonitoring.visits.state_machine import HUMAN_EVENTS
from trackableobjects.models import FollowUpEvent, FollowUpEventResponse, TrackableObject, TrackableObjectInstance
from utils.submission_table import build_submission_table

from . import scope
from .models import AnswerEdit, DeletionLog
from .places import PLACE_COLUMNS, Places


def _stamp(value, tz):
    return value.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S") if value else ""


def _person(user):
    """(id, name, role) of a user, blank when there is none."""
    if user is None:
        return ["", "", ""]
    return [user.pk, user.full_name or user.get_full_name() or user.email, user.get_role_display() if user.role else ""]


def _point(point):
    return [round(point.y, 6), round(point.x, 6)] if point else ["", ""]


def _text(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return _("Yes") if value else _("No")
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    return value


def _place_labels():
    return [_(label) for _key, label in PLACE_COLUMNS]


def _place_cells(places, unit_id):
    place = places.of(unit_id)
    return [place[key] for key, _label in PLACE_COLUMNS]


class Table:
    slug = ""
    group = "monitoring"
    date_field = "created_at"
    icon = "fa-table"

    @property
    def title(self):
        raise NotImplementedError

    def base(self):
        raise NotImplementedError

    def in_scope(self, queryset, ids):
        raise NotImplementedError

    def queryset(self, user, unit_id=None, date_from=None, date_to=None):
        rows = self.in_scope(self.base(), scope.narrowed(user, unit_id))
        if date_from:
            rows = rows.filter(**{f"{self.date_field}__gte": clock.local_day_bounds(date_from)[0]})
        if date_to:
            rows = rows.filter(**{f"{self.date_field}__lt": clock.local_day_bounds(date_to)[1]})
        return rows.order_by(f"-{self.date_field}", "-pk")

    def columns(self):
        raise NotImplementedError

    def rows(self, objects, as_text=False):
        """``[{"cells": [...], "url": str | None}]`` for ``objects`` (a page, or a chunk of the export)."""
        raise NotImplementedError


# --- Forms -------------------------------------------------------------------------------------


def _first_admin_answer(json_form, answers):
    if not isinstance(answers, dict):
        return None
    for name in scope._admin_fields(json_form):
        if answers.get(name) not in (None, ""):
            return answers[name]
    return None


class FormTable(Table):
    group = "forms"
    icon = "fa-file-alt"

    def __init__(self, template):
        self.template = template

    @property
    def title(self):
        return self.template.name

    def columns(self):
        from utils.submission_table import extract_schema_fields

        before = [_("Row ID"), _("Site ID"), _("Sub-project ID"), _("Site")]
        after = (
            self.extra_labels()
            + [_("User ID"), _("User"), _("Role")]
            + _place_labels()
            + [
                _("Visit ID"), _("Form start (check-in)"), _("Form end (check-out)"),
                _("Latitude"), _("Longitude"), _("Accuracy (m)"),
                _("Received by the server"), _("Updated"), _("Version"),
            ]
        )
        # Column names must be unique to merge tables: a question named like a fixed column
        # (form 1 asks the "Village") or like another question also shows its field name.
        taken = {str(label) for label in before + after}
        questions = []
        for field in extract_schema_fields(self.template.jsonForm):
            label = str(field["label"])
            if label in taken:
                label = f"{label} [{field['name']}]"
            taken.add(label)
            questions.append(label)
        return before + questions + after

    def extra_labels(self):
        return []

    def extra_cells(self, obj):
        return []

    def record_of(self, obj):
        raise NotImplementedError

    def url_of(self, obj):
        raise NotImplementedError

    def rows(self, objects, as_text=False):
        tz = ProgrammeConfig.get().tz
        places = Places()
        _fields, table = build_submission_table(self.template.jsonForm, objects, as_text=as_text)
        result = []
        for row in table:
            obj = row["instance"]
            record = self.record_of(obj)
            visit = obj.visit
            site = None
            if record is not None:
                site = next(iter(record.worksites.all()), None)
            if site is None and visit is not None:
                site = visit.worksite
            unit_id = site.village_id if site is not None else None
            if unit_id is None and record is not None:
                unit_id = _first_admin_answer(record.trackable_object.jsonForm, record.jsonForm)
                if unit_id is None:
                    unit_id = next((u.pk for u in record.administrative_units.all()), None)
            if unit_id is None:
                unit_id = _first_admin_answer(self.template.jsonForm, obj.jsonForm)
            cells = (
                [obj.display_id, str(site.pk) if site else "", record.display_id if record else "",
                 site.name if site else ""]
                + list(row["cells"])
                + self.extra_cells(obj)
                + _person(obj.created_by)
                + _place_cells(places, unit_id)
                + [
                    str(visit.pk) if visit else "",
                    _stamp(visit.checked_in_at, tz) if visit else "",
                    _stamp(visit.checked_out_at, tz) if visit else "",
                    *(_point(visit.checkin_location) if visit else ["", ""]),
                    _text(visit.checkin_accuracy_m) if visit else "",
                    _stamp(obj.created_at, tz), _stamp(obj.updated_at, tz), obj.version,
                ]
            )
            result.append({"cells": cells, "url": self.url_of(obj)})
        return result


class RecordTable(FormTable):
    @property
    def slug(self):
        return f"record-{self.template.pk}"

    def base(self):
        return (
            TrackableObjectInstance.objects.filter(trackable_object=self.template)
            .select_related("created_by", "trackable_object", "visit__worksite")
            .prefetch_related("attachments", "worksites", "administrative_units")
        )

    def in_scope(self, queryset, ids):
        return scope.records_in(queryset, ids)

    def extra_labels(self):
        return [_("Stage")] if self.template.stages else []

    def extra_cells(self, obj):
        from trackableobjects import lifecycle

        return [lifecycle.stage_label(self.template, obj.stage) if obj.stage else ""] if self.template.stages else []

    def record_of(self, obj):
        return obj

    def url_of(self, obj):
        return reverse("trackableobjects:trackable_object_instance_detail", kwargs={"pk": obj.pk})


class ResponseTable(FormTable):
    @property
    def slug(self):
        return f"response-{self.template.pk}"

    def base(self):
        return (
            FollowUpEventResponse.objects.filter(follow_up_event=self.template)
            .select_related("created_by", "visit__worksite", "trackable_object_instance__trackable_object")
            .prefetch_related(
                "attachments", "trackable_object_instance__worksites",
                "trackable_object_instance__administrative_units",
            )
        )

    def in_scope(self, queryset, ids):
        return scope.responses_in(queryset, ids)

    def record_of(self, obj):
        return obj.trackable_object_instance

    def url_of(self, obj):
        return reverse("trackableobjects:follow_up_event_response_detail", kwargs={"pk": obj.pk})


# --- Field monitoring --------------------------------------------------------------------------


def _record_id(worksite):
    return f"TO-{worksite.trackable_object_instance_id}" if worksite.trackable_object_instance_id else ""


class CheckInTable(Table):
    slug = "check-ins"
    date_field = "checked_in_at"
    icon = "fa-map-marker-alt"

    @property
    def title(self):
        return _("Check-ins")

    def base(self):
        return Visit.objects.select_related("user__supervisor", "worksite", "resolved_by", "status").prefetch_related(
            "form_records", "form_responses"
        )

    def in_scope(self, queryset, ids):
        return scope.worksites_in(queryset, ids, "worksite__village_id")

    def columns(self):
        device = [_("Device ID")] if hasattr(Visit, "device_id") else []
        return (
            [_("Row ID"), _("Site ID"), _("Sub-project ID"), _("Site"), _("User ID"), _("User"), _("Role"),
             _("Supervisor")]
            + _place_labels()
            + [
                _("State"), _("Reason not verified"), _("Check-in"), _("Check-out"), _("Time on site (s)"),
                _("Check-in time source"), _("Latitude"), _("Longitude"), _("Accuracy (m)"),
                _("Distance to the site (m)"), _("Check-out latitude"), _("Check-out longitude"),
                _("Simulated position"), _("Site photo"), _("Selfie"), _("Closed automatically"),
                _("Forms saved"), _("Agent's reason"), _("Agent's note"), _("Cancelled at"),
                _("Reason for cancelling"), _("Decided by"), _("Decided at"), _("Decision note"),
                _("Received by the server"),
            ]
            + device
        )

    def rows(self, objects, as_text=False):
        tz = ProgrammeConfig.get().tz
        places = Places()
        result = []
        for v in objects:
            site = v.worksite
            supervisor = v.user.supervisor
            cells = (
                [str(v.pk), str(site.pk), _record_id(site), site.name, *_person(v.user),
                 supervisor.full_name if supervisor else ""]
                + _place_cells(places, site.village_id)
                + [
                    v.get_state_display(), v.get_unverified_reason_display() if v.unverified_reason else "",
                    _stamp(v.checked_in_at, tz), _stamp(v.checked_out_at, tz), _text(v.time_on_site_s),
                    v.get_checkin_time_source_display(), *_point(v.checkin_location), _text(v.checkin_accuracy_m),
                    _text(v.checkin_distance_m), *_point(v.checkout_location),
                    _text(v.is_mock_location), _text(bool(v.photo_id)), _text(bool(v.selfie_id)),
                    _text(v.auto_closed), len(v.form_records.all()) + len(v.form_responses.all()),
                    v.get_field_reason_code_display() if v.field_reason_code else "", v.field_reason or "",
                    _stamp(v.cancelled_at, tz), v.cancel_note or "",
                    v.resolved_by.full_name if v.resolved_by else "", _stamp(v.resolved_at, tz),
                    v.resolution_note or "", _stamp(v.checkin_received_at, tz),
                ]
                + ([getattr(v, "device_id", "") or ""] if hasattr(Visit, "device_id") else [])
            )
            result.append({"cells": cells, "url": None})
        return result


class ValidationTable(Table):
    """Decisions of supervisors on visits sent to review (BR-10): one row per decision."""

    slug = "validations"
    date_field = "at"
    icon = "fa-check-double"

    @property
    def title(self):
        return _("Supervisor validations")

    def base(self):
        return VisitEvent.objects.filter(event__in=[str(e) for e in HUMAN_EVENTS]).select_related(
            "visit__user", "visit__worksite", "actor"
        )

    def in_scope(self, queryset, ids):
        return scope.worksites_in(queryset, ids, "visit__worksite__village_id")

    def columns(self):
        return (
            [_("Row ID"), _("Check-in ID"), _("Site ID"), _("Sub-project ID"), _("Site"),
             _("User ID"), _("User"), _("Role")]
            + _place_labels()
            + [
                _("Check-in"), _("Reason not verified"), _("Decision"), _("Decided by (ID)"), _("Decided by"),
                _("Role of the decider"), _("Decided at"), _("Decision note"),
            ]
        )

    def rows(self, objects, as_text=False):
        from fieldmonitoring.visits.models import UnverifiedReason, VisitState

        tz = ProgrammeConfig.get().tz
        places = Places()
        reasons, states = dict(UnverifiedReason.choices), dict(VisitState.choices)
        result = []
        for e in objects:
            v, site = e.visit, e.visit.worksite
            cells = (
                [str(e.pk), str(v.pk), str(site.pk), _record_id(site), site.name, *_person(v.user)]
                + _place_cells(places, site.village_id)
                + [
                    _stamp(v.checked_in_at, tz), reasons.get(e.reason, e.reason or ""),
                    states.get(e.to_state, e.to_state), *_person(e.actor), _stamp(e.at, tz), e.note or "",
                ]
            )
            result.append({"cells": cells, "url": None})
        return result


class PositionTable(Table):
    """Positions captured for a site and what the supervisor decided (BR-9)."""

    slug = "positions"
    date_field = "captured_at"
    icon = "fa-crosshairs"

    @property
    def title(self):
        return _("Position confirmations")

    def base(self):
        return ProvisionalCoordinate.objects.select_related("worksite", "captured_by", "decided_by")

    def in_scope(self, queryset, ids):
        return scope.worksites_in(queryset, ids, "worksite__village_id")

    def columns(self):
        return (
            [_("Row ID"), _("Site ID"), _("Sub-project ID"), _("Site"), _("User ID"), _("User"), _("Role")]
            + _place_labels()
            + [
                _("Latitude"), _("Longitude"), _("Accuracy (m)"), _("Captured at"), _("Check-in ID"),
                _("Status"), _("Decided by (ID)"), _("Decided by"), _("Role of the decider"), _("Decided at"),
            ]
        )

    def rows(self, objects, as_text=False):
        tz = ProgrammeConfig.get().tz
        places = Places()
        result = []
        for c in objects:
            site = c.worksite
            cells = (
                [str(c.pk), str(site.pk), _record_id(site), site.name, *_person(c.captured_by)]
                + _place_cells(places, site.village_id)
                + [
                    *_point(c.location), _text(c.accuracy_m), _stamp(c.captured_at, tz),
                    str(c.visit_id) if c.visit_id else "", c.get_status_display(),
                    *_person(c.decided_by), _stamp(c.decided_at, tz),
                ]
            )
            result.append({"cells": cells, "url": None})
        return result


class EditTable(Table):
    """Answers corrected in the MIS: the trace of data cleaning."""

    slug = "edits"
    group = "audit"
    date_field = "edited_at"
    icon = "fa-history"

    @property
    def title(self):
        return _("Corrections")

    def base(self):
        return AnswerEdit.objects.select_related(
            "edited_by", "record__trackable_object", "response__follow_up_event",
            "response__trackable_object_instance__trackable_object",
        ).prefetch_related(
            "record__worksites", "response__trackable_object_instance__worksites",
        )

    def in_scope(self, queryset, ids):
        return scope.edits_in(queryset, ids)

    def columns(self):
        return (
            [_("Row ID"), _("Form"), _("Corrected row"), _("Site ID"), _("Sub-project ID"), _("Site"),
             _("Field"), _("Question"), _("Old value"), _("New value"), _("Reason"),
             _("User ID"), _("User"), _("Role"), _("Corrected at")]
        )

    def rows(self, objects, as_text=False):
        tz = ProgrammeConfig.get().tz
        result = []
        for edit in objects:
            if edit.record_id:
                target, record, form = edit.record, edit.record, edit.record.trackable_object.name
                url = reverse("trackableobjects:trackable_object_instance_detail", kwargs={"pk": target.pk})
            else:
                target, record = edit.response, edit.response.trackable_object_instance
                form = edit.response.follow_up_event.name
                url = reverse("trackableobjects:follow_up_event_response_detail", kwargs={"pk": target.pk})
            site = next(iter(record.worksites.all()), None) if record is not None else None
            cells = [
                edit.pk, form, target.display_id, str(site.pk) if site else "",
                record.display_id if record else "", site.name if site else "",
                edit.field, edit.label, _text(edit.old_value), _text(edit.new_value), edit.reason,
                *_person(edit.edited_by), _stamp(edit.edited_at, tz),
            ]
            result.append({"cells": cells, "url": url})
        return result


class DeletionTable(Table):
    """Rows deleted by an administrator: who, when, why, and a copy to download."""

    slug = "deletions"
    group = "audit"
    date_field = "deleted_at"
    icon = "fa-trash-alt"

    @property
    def title(self):
        return _("Deletions")

    def base(self):
        return DeletionLog.objects.select_related("deleted_by").defer("copy")

    def in_scope(self, queryset, ids):
        # A deletion is not tied to one unit: only users who see everything read this trace.
        return queryset if ids is None else queryset.none()

    def columns(self):
        return [
            _("Row ID"), _("Table"), _("Rows deleted"), _("Deleted with them"), _("Filters"), _("Reason"),
            _("User ID"), _("User"), _("Role"), _("Deleted at"),
        ]

    def rows(self, objects, as_text=False):
        tz = ProgrammeConfig.get().tz
        result = []
        for log in objects:
            person = _person(log.deleted_by) if log.deleted_by else ["", log.deleted_by_name, ""]
            cells = [
                log.pk, log.table_title, log.row_count,
                "; ".join(f"{label}: {number}" for label, number in log.also_deleted.items()),
                "; ".join(f"{key}={value}" for key, value in log.filters.items()),
                log.reason, *person, _stamp(log.deleted_at, tz),
            ]
            result.append({"cells": cells, "url": reverse("datahub:deletion_copy", kwargs={"pk": log.pk})})
        return result


def fixed_tables():
    return [CheckInTable(), ValidationTable(), PositionTable(), EditTable(), DeletionTable()]


def all_tables():
    """Every table, in menu order: forms (records, then follow-ups), field monitoring, corrections
    and deletions."""
    tables = [RecordTable(t) for t in TrackableObject.objects.order_by("name")]
    tables += [ResponseTable(e) for e in FollowUpEvent.objects.order_by("order", "name")]
    return tables + fixed_tables()


def get_table(slug):
    fixed = {t.slug: t for t in fixed_tables()}
    if slug in fixed:
        return fixed[slug]
    kind, _sep, pk = slug.partition("-")
    if not pk.isdigit():
        return None
    if kind == "record":
        template = TrackableObject.objects.filter(pk=pk).first()
        return RecordTable(template) if template else None
    if kind == "response":
        template = FollowUpEvent.objects.filter(pk=pk).first()
        return ResponseTable(template) if template else None
    return None


def linked(cell, url):
    """The row id as a link to the detail page, on screen."""
    return format_html('<a href="{}">{}</a>', url, cell) if url else cell
