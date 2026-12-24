"""Deleting rows of a data table (Brice, 24 Dec 2026: empty the test data before real data).

Administrators only (``can_delete``: the rule of the MIS delete buttons), inside their scope, on the
form tables and the check-ins. A deletion cannot be undone, so:

- ``plan()`` says first what goes with the rows (a sub-project takes its forms, its site, the
  check-ins there and their photos), and the page shows it before the person confirms;
- ``execute()`` writes a ``DeletionLog`` in the same transaction: who, when, why, and a copy of
  every deleted row in the columns of its table;
- a check-in still in progress is left alone, with the rows that would take it away: the agent is
  on the site and must be able to check out.

Deleting is data cleaning, not a visit state change: nothing here goes through the state machine,
and no visit becomes ``missed``.
"""
from dataclasses import dataclass, field

from django.db import transaction
from django.utils.translation import gettext as _

from fieldmonitoring.registry.models import HighRiskFlagChange, ProvisionalCoordinate, Worksite, WorksiteAssignment
from fieldmonitoring.visits.models import CaptureToken, Photo, Visit, VisitEvent, VisitState
from subprojects.models import Attachment
from trackableobjects.models import FollowUpEvent, FollowUpEventResponse, TrackableObjectInstance

from .models import AnswerEdit, DeletionLog
from .tables import CheckInTable, RecordTable, ResponseTable

CHUNK = 500


def can_delete(user) -> bool:
    """Same rule as ``src.permissions.IsAdminMemberMixin`` (the delete buttons of the MIS)."""
    return bool(
        user.is_authenticated
        and not user.is_field_agent
        and (user.is_superuser or user.groups.filter(name="Admin").exists())
    )


def deletable(table) -> bool:
    return isinstance(table, (RecordTable, ResponseTable, CheckInTable))


@dataclass
class Plan:
    table: object
    row_ids: list  # rows of the table that will be deleted
    skipped: int = 0  # rows left alone because a check-in is in progress
    record_ids: list = field(default_factory=list)
    response_ids: list = field(default_factory=list)
    worksite_ids: list = field(default_factory=list)
    visit_ids: list = field(default_factory=list)
    counts: list = field(default_factory=list)  # [(label, number)] of what goes with the rows
    kept: list = field(default_factory=list)  # [(label, number)] of linked rows that stay

    @property
    def count(self):
        return len(self.row_ids)


def _photo_ids(visit_ids):
    ids = set()
    for photo, selfie in Visit.objects.filter(pk__in=visit_ids).values_list("photo_id", "selfie_id"):
        ids.update(i for i in (photo, selfie) if i)
    return ids


def plan(table, queryset) -> Plan:
    """What deleting the rows of ``queryset`` (already scoped and filtered) would remove."""
    ids = list(queryset.order_by().values_list("pk", flat=True))
    if isinstance(table, RecordTable):
        busy = set(
            Worksite.objects.filter(
                trackable_object_instance_id__in=ids, visits__state=VisitState.IN_PROGRESS
            ).values_list("trackable_object_instance_id", flat=True)
        )
        rows = [pk for pk in ids if pk not in busy]
        p = Plan(table, rows, skipped=len(ids) - len(rows), record_ids=rows)
        p.response_ids = list(
            FollowUpEventResponse.objects.filter(trackable_object_instance_id__in=rows).values_list("pk", flat=True)
        )
        p.worksite_ids = list(
            Worksite.objects.filter(trackable_object_instance_id__in=rows).values_list("pk", flat=True)
        )
        p.visit_ids = list(Visit.objects.filter(worksite_id__in=p.worksite_ids).values_list("pk", flat=True))
        p.counts = [
            (_("Follow-up forms of these records"), len(p.response_ids)),
            (_("Sites"), len(p.worksite_ids)),
            (_("Check-ins at these sites"), len(p.visit_ids)),
            (_("Photos of these check-ins"), len(_photo_ids(p.visit_ids))),
            (_("Positions captured for these sites"),
             ProvisionalCoordinate.objects.filter(worksite_id__in=p.worksite_ids).count()),
            (_("Attached files"),
             Attachment.objects.filter(trackable_object_instance_id__in=rows).count()
             + Attachment.objects.filter(follow_up_event_response_id__in=p.response_ids).count()),
        ]
    elif isinstance(table, ResponseTable):
        p = Plan(table, ids, response_ids=ids)
        p.counts = [(_("Attached files"), Attachment.objects.filter(follow_up_event_response_id__in=ids).count())]
    elif isinstance(table, CheckInTable):
        rows = list(
            Visit.objects.filter(pk__in=ids).exclude(state=VisitState.IN_PROGRESS).values_list("pk", flat=True)
        )
        p = Plan(table, rows, skipped=len(ids) - len(rows), visit_ids=rows)
        p.counts = [(_("Photos of these check-ins"), len(_photo_ids(rows)))]
        p.kept = [
            (_("Forms filled in during these check-ins (kept, without their check-in)"),
             TrackableObjectInstance.objects.filter(visit_id__in=rows).count()
             + FollowUpEventResponse.objects.filter(visit_id__in=rows).count()),
        ]
    else:
        raise ValueError("This table cannot be deleted from.")
    p.counts.append((_("Corrections made on these rows"), corrections_lost(p)))
    p.counts = [(label, number) for label, number in p.counts if number]
    p.kept = [(label, number) for label, number in p.kept if number]
    return p


def _block(table, pks):
    """The rows ``pks`` of ``table`` as its page shows them: the copy kept in the trace."""
    rows = []
    for start in range(0, len(pks), CHUNK):
        chunk = pks[start:start + CHUNK]
        objects = {obj.pk: obj for obj in table.base().filter(pk__in=chunk)}
        for row in table.rows([objects[pk] for pk in chunk if pk in objects], as_text=True):
            rows.append(["" if cell is None else str(cell) for cell in row["cells"]])
    return {
        "slug": table.slug, "title": str(table.title), "columns": [str(c) for c in table.columns()], "rows": rows,
    }


def _copy(p: Plan):
    blocks = []
    if p.record_ids:
        blocks.append(_block(p.table, p.record_ids))
    if p.response_ids:
        if isinstance(p.table, ResponseTable):
            blocks.append(_block(p.table, p.response_ids))
        else:
            by_event = {}
            for pk, event_id in FollowUpEventResponse.objects.filter(pk__in=p.response_ids).values_list(
                "pk", "follow_up_event_id"
            ):
                by_event.setdefault(event_id, []).append(pk)
            for event in FollowUpEvent.objects.filter(pk__in=by_event).order_by("order", "name"):
                blocks.append(_block(ResponseTable(event), by_event[event.pk]))
    if p.visit_ids:
        blocks.append(_block(CheckInTable(), p.visit_ids))
    return blocks


def _delete_files(names_by_storage):
    """After the transaction: remove the files of deleted photos and attachments. Best effort: a
    file that stays behind is unreachable (no row points at it)."""
    for storage, names in names_by_storage:
        for name in names:
            try:
                storage.delete(name)
            except Exception:  # noqa: BLE001 - storage errors must not undo a committed deletion
                pass


@transaction.atomic
def execute(p: Plan, user, reason, filters=None) -> DeletionLog:
    """Delete what ``p`` lists and write the trace. All or nothing."""
    log = DeletionLog.objects.create(
        table_slug=p.table.slug,
        table_title=str(p.table.title),
        filters={k: str(v) for k, v in (filters or {}).items() if v},
        row_count=p.count,
        also_deleted={str(label): number for label, number in p.counts},
        reason=reason.strip(),
        copy=_copy(p),
        deleted_by=user,
        deleted_by_name=(getattr(user, "full_name", "") or user.get_full_name() or user.email)[:255],
    )
    files = []

    attachments = Attachment.objects.filter(trackable_object_instance_id__in=p.record_ids) | Attachment.objects.filter(
        follow_up_event_response_id__in=p.response_ids
    )
    names = [name for name in attachments.values_list("file", flat=True) if name]
    if names:
        files.append((Attachment._meta.get_field("file").storage, names))

    if p.visit_ids:
        photo_ids = _photo_ids(p.visit_ids)
        photo_names = [name for name in Photo.objects.filter(pk__in=photo_ids).values_list("file", flat=True) if name]
        if photo_names:
            files.append((Photo._meta.get_field("file").storage, photo_names))
        visits = Visit.objects.filter(pk__in=p.visit_ids)
        token_ids = set()
        for token, selfie_token in visits.values_list("capture_token_id", "selfie_token_id"):
            token_ids.update(t for t in (token, selfie_token) if t)
        # The audit trail of a visit is append-only while the visit exists; it goes with the visit,
        # and the copy in the trace keeps its state and decision.
        VisitEvent.objects.filter(visit_id__in=p.visit_ids)._raw_delete(VisitEvent.objects.db)
        visits.delete()
        CaptureToken.objects.filter(pk__in=token_ids).delete()
        Photo.objects.filter(pk__in=photo_ids).delete()

    if p.response_ids:
        FollowUpEventResponse.objects.filter(pk__in=p.response_ids).delete()
    if p.worksite_ids:
        WorksiteAssignment.objects.filter(worksite_id__in=p.worksite_ids).delete()
        HighRiskFlagChange.objects.filter(worksite_id__in=p.worksite_ids).delete()
        Worksite.objects.filter(pk__in=p.worksite_ids).delete()
    if p.record_ids:
        TrackableObjectInstance.objects.filter(pk__in=p.record_ids).delete()

    if files:
        transaction.on_commit(lambda: _delete_files(files))
    return log


def corrections_lost(p: Plan) -> int:
    """Corrections (``AnswerEdit``) that go with the rows: shown on the confirmation page."""
    return (
        AnswerEdit.objects.filter(record_id__in=p.record_ids).count()
        + AnswerEdit.objects.filter(response_id__in=p.response_ids).count()
    )
