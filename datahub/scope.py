"""Who may open the data pages, and which rows they see. The single source for both.

Access (Brice, 20 Nov 2026): MIS desktop staff as before, plus the field monitoring roles that
supervise from above the commune (regional and national specialists, RdP, admin). Departmental
M&E assistants check in with the app, so they are field agents and could not open a desktop page.

Scope: a user attached to administrative units, or with a region (département), sees only rows
whose site or village lies in those units or below. A user attached to nothing sees everything.
"""
from django.contrib.auth.mixins import UserPassesTestMixin
from django.db.models import Q

from administrativelevels.models import AdministrativeUnit
from authorization.models import Role

DATA_ROLES = {Role.REGIONAL_SPECIALIST, Role.NATIONAL_SPECIALIST, Role.RDP, Role.ADMIN}


def can_manage_data(user) -> bool:
    if not user.is_authenticated:
        return False
    return not user.is_field_agent or user.role in DATA_ROLES


def is_desktop_staff(user) -> bool:
    """May use the form-design and user pages of the MIS (the rule of ``IsStaffMemberMixin``)."""
    return user.is_authenticated and not user.is_field_agent


class CanManageDataMixin(UserPassesTestMixin):
    """Put on every data page (tables, exports, dashboard, record and response detail)."""

    def test_func(self):
        return can_manage_data(self.request.user)


def scope_unit_ids(user):
    """Ids of the units ``user`` is limited to (their units and region, with everything below);
    ``None`` when they are not limited. Cached on the user object for the request."""
    if hasattr(user, "_data_scope_unit_ids"):
        return user._data_scope_unit_ids
    roots = set()
    if not user.is_superuser:
        roots = set(user.administrative_units.values_list("id", flat=True))
        if user.region_id:
            roots.add(user.region_id)
    ids = AdministrativeUnit.get_descendant_ids(roots) if roots else None
    user._data_scope_unit_ids = ids
    return ids


def narrowed(user, unit_id=None):
    """The unit ids to filter on: the user's scope, cut down to ``unit_id`` and below when the
    page filters on a unit. ``None`` = no filter. A unit outside the scope gives an empty set."""
    ids = scope_unit_ids(user)
    if not unit_id:
        return ids
    chosen = AdministrativeUnit.get_descendant_ids([int(unit_id)])
    return chosen if ids is None else chosen & ids


def _admin_fields(json_form):
    names = []
    if isinstance(json_form, dict):
        for page in json_form.get("form", []):
            for name, prop in page.get("page", {}).get("properties", {}).items():
                if prop.get("type") == "administrative_level":
                    names.append(name)
    return names


def _answer_in(json_form, ids, prefix=""):
    """Q: one of the form's administrative-level answers is in ``ids`` (stored as int or text)."""
    values = list(ids) + [str(i) for i in ids]
    q = Q(pk__in=[])
    for name in _admin_fields(json_form):
        q |= Q(**{f"{prefix}jsonForm__{name}__in": values})
    return q


def records_q(ids, prefix=""):
    """Q on TrackableObjectInstance (``prefix`` = path to it): its site, its units or its village
    answer lies in ``ids``."""
    from trackableobjects.models import TrackableObject

    q = Q(**{f"{prefix}worksites__village_id__in": ids}) | Q(**{f"{prefix}administrative_units__in": ids})
    for template in TrackableObject.objects.only("id", "jsonForm"):
        fields = _admin_fields(template.jsonForm)
        if fields:
            q |= Q(**{f"{prefix}trackable_object_id": template.id}) & _answer_in(template.jsonForm, ids, prefix)
    return q


def records_in(queryset, ids):
    """TrackableObjectInstance rows within ``ids`` (``None`` = all)."""
    if ids is None:
        return queryset
    return queryset.filter(pk__in=queryset.model.objects.filter(records_q(ids)).values("pk"))


def responses_in(queryset, ids):
    """FollowUpEventResponse rows within ``ids``: by their record; a stand-alone answer by the
    visit it was filled in, its own village answer, or its author's units."""
    if ids is None:
        return queryset
    from trackableobjects.models import FollowUpEvent, FollowUpEventResponse, TrackableObjectInstance

    records = TrackableObjectInstance.objects.filter(records_q(ids)).values("pk")
    alone = Q(visit__worksite__village_id__in=ids) | Q(created_by__administrative_units__in=ids)
    for event in FollowUpEvent.objects.only("id", "jsonForm"):
        fields = _admin_fields(event.jsonForm)
        if fields:
            alone |= Q(follow_up_event_id=event.id) & _answer_in(event.jsonForm, ids)
    inside = FollowUpEventResponse.objects.filter(
        Q(trackable_object_instance__in=records) | (Q(trackable_object_instance__isnull=True) & alone)
    )
    return queryset.filter(pk__in=inside.values("pk"))


def worksites_in(queryset, ids, path="village_id"):
    """Rows hanging off a worksite (``path`` = lookup to its village id) within ``ids``."""
    return queryset if ids is None else queryset.filter(**{f"{path}__in": ids})


def edits_in(queryset, ids):
    if ids is None:
        return queryset
    from trackableobjects.models import FollowUpEventResponse, TrackableObjectInstance

    records = records_in(TrackableObjectInstance.objects.all(), ids).values("pk")
    responses = responses_in(FollowUpEventResponse.objects.all(), ids).values("pk")
    return queryset.filter(Q(record__in=records) | Q(response__in=responses))


def filter_units(user):
    """Units offered in the "administrative unit" filter: those with units below them (so not the
    villages, too many for a list), inside the user's scope."""
    units = AdministrativeUnit.objects.filter(children__isnull=False).distinct().select_related("level")
    ids = scope_unit_ids(user)
    if ids is not None:
        units = units.filter(pk__in=ids)
    return units.order_by("level__order", "name")
