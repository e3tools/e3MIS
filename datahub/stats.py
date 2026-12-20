"""Figures of the MIS dashboard, limited to what the user may see (``scope``).

Kept as plain functions returning lists and dicts, one per block of the page, so the page can be
reshaped when the programme sends its own model of the statistics (Brice, 20 Nov 2026).
"""
from collections import Counter
from datetime import timedelta

from django.db.models import Count, Min, Q

from authorization.models import Role, User
from fieldmonitoring.core import clock
from fieldmonitoring.registry.models import DecisionStatus, ProvisionalCoordinate, Worksite
from fieldmonitoring.visits.models import Visit, VisitState
from trackableobjects import lifecycle
from trackableobjects.models import FollowUpEvent, FollowUpEventResponse, TrackableObject, TrackableObjectInstance

from . import scope

SECTOR_FIELDS = ("secteur", "sector")


def periods():
    """Start of this week (Monday) and of this month, in programme time."""
    today = clock.today()
    week = clock.local_day_bounds(today - timedelta(days=today.weekday()))[0]
    month = clock.local_day_bounds(today.replace(day=1))[0]
    return week, month


def subprojects(ids):
    """Per record type with a lifecycle or a worksite: totals by stage and by sector."""
    blocks = []
    for template in TrackableObject.objects.order_by("name"):
        if not (template.creates_worksite or template.stages):
            continue
        records = scope.records_in(TrackableObjectInstance.objects.filter(trackable_object=template), ids)
        by_stage = Counter(records.values_list("stage", flat=True))
        stages = [
            {"label": lifecycle.stage_label(template, key) if key else "—", "count": by_stage.get(key, 0)}
            for key in [*lifecycle.stage_keys(template), *[k for k in by_stage if k not in lifecycle.stage_keys(template)]]
        ]
        sector_field = next(
            (name for name in SECTOR_FIELDS
             if any(name in page.get("page", {}).get("properties", {}) for page in template.jsonForm.get("form", []))),
            None,
        ) if isinstance(template.jsonForm, dict) else None
        sectors = []
        if sector_field:
            counts = Counter(records.values_list(f"jsonForm__{sector_field}", flat=True))
            sectors = [{"label": label or "—", "count": count} for label, count in counts.most_common()]
        blocks.append({"name": template.name, "total": records.count(), "stages": stages, "sectors": sectors})
    return blocks


def forms_received(ids):
    week, month = periods()
    rows = []

    def add(name, queryset, slug):
        counts = queryset.aggregate(
            total=Count("pk"), week=Count("pk", filter=Q(created_at__gte=week)),
            month=Count("pk", filter=Q(created_at__gte=month)),
        )
        rows.append({"name": name, "slug": slug, **counts})

    for template in TrackableObject.objects.order_by("name"):
        add(template.name, scope.records_in(TrackableObjectInstance.objects.filter(trackable_object=template), ids),
            f"record-{template.pk}")
    for event in FollowUpEvent.objects.order_by("order", "name"):
        add(event.name, scope.responses_in(FollowUpEventResponse.objects.filter(follow_up_event=event), ids),
            f"response-{event.pk}")
    return rows


def check_ins(ids):
    week, month = periods()
    visits = scope.worksites_in(Visit.objects.all(), ids, "worksite__village_id")

    def block(since):
        v = visits.filter(checked_in_at__gte=since)
        counts = v.aggregate(
            verified=Count("pk", filter=Q(state=VisitState.VERIFIED)),
            awaiting=Count("pk", filter=Q(state=VisitState.UNVERIFIED, resolved_by__isnull=True)),
            unverified=Count("pk", filter=Q(state=VisitState.UNVERIFIED)),
            missed=Count("pk", filter=Q(state=VisitState.MISSED)),
            cancelled=Count("pk", filter=Q(state=VisitState.CANCELLED)),
            in_progress=Count("pk", filter=Q(state=VisitState.IN_PROGRESS)),
            everything=Count("pk"),
        )
        # A visit cancelled by the agent (wrong site) is not a check-in.
        counts["total"] = counts["everything"] - counts["cancelled"]
        return counts

    return {"week": block(week), "month": block(month)}


def awaiting_validation(ids):
    """Per commune: positions to confirm and visits to review, the oldest one waiting and the
    commune's supervisor(s). The view of the level above, when a supervisor is away."""
    now = clock.now()
    positions = (
        scope.worksites_in(ProvisionalCoordinate.objects.filter(status=DecisionStatus.PENDING), ids,
                           "worksite__village_id")
        .values("worksite__commune_id", "worksite__commune__name")
        .annotate(sites=Count("worksite_id", distinct=True), oldest=Min("captured_at"))
    )
    visits = (
        scope.worksites_in(Visit.objects.filter(state=VisitState.UNVERIFIED, resolved_by__isnull=True), ids,
                           "worksite__village_id")
        .values("worksite__commune_id", "worksite__commune__name")
        .annotate(visits=Count("pk"), oldest=Min("checked_in_at"))
    )
    communes = {}
    for row in positions:
        entry = communes.setdefault(row["worksite__commune_id"], {
            "commune": row["worksite__commune__name"], "positions": 0, "visits": 0, "oldest": None})
        entry["positions"], entry["oldest"] = row["sites"], row["oldest"]
    for row in visits:
        entry = communes.setdefault(row["worksite__commune_id"], {
            "commune": row["worksite__commune__name"], "positions": 0, "visits": 0, "oldest": None})
        entry["visits"] = row["visits"]
        entry["oldest"] = min(filter(None, [entry["oldest"], row["oldest"]]))
    supervisors = {}
    for pk, name, commune_id in User.objects.filter(
        role=Role.SC, is_active=True, commune_id__in=list(communes)
    ).values_list("pk", "full_name", "commune_id"):
        supervisors.setdefault(commune_id, []).append(name)
    result = []
    for commune_id, entry in communes.items():
        entry["supervisors"] = ", ".join(supervisors.get(commune_id, []))
        entry["waiting_days"] = (now - entry["oldest"]).days if entry["oldest"] else None
        result.append(entry)
    return sorted(result, key=lambda e: -(e["waiting_days"] or 0))


def agents(ids):
    """Field agents (FT, FC, SC) in the area, and how many recorded something in the last 30 days."""
    since = clock.now() - timedelta(days=30)
    staff = User.objects.filter(is_active=True, role__in=[Role.FT, Role.FC, Role.SC])
    if ids is not None:
        staff = staff.filter(Q(commune_id__in=ids) | Q(administrative_units__in=ids)).distinct()
    staff_ids = list(staff.values_list("pk", flat=True))
    active = set(Visit.objects.filter(user_id__in=staff_ids, checked_in_at__gte=since).values_list("user_id", flat=True))
    active |= set(TrackableObjectInstance.objects.filter(
        created_by_id__in=staff_ids, created_at__gte=since).values_list("created_by_id", flat=True))
    active |= set(FollowUpEventResponse.objects.filter(
        created_by_id__in=staff_ids, created_at__gte=since).values_list("created_by_id", flat=True))
    return {"total": len(staff_ids), "active": len(active)}


def sites(ids):
    worksites = scope.worksites_in(Worksite.objects.filter(status="active"), ids)
    return {
        "total": worksites.count(),
        "without_position": worksites.filter(location__isnull=True).count(),
    }
