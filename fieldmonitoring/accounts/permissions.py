from rest_framework.permissions import BasePermission

from authorization.models import SPECIALIST_ROLES, VISITING_ROLES, Role


def has_role(*roles):
    class HasRole(BasePermission):
        def has_permission(self, request, view):
            return request.user.is_authenticated and request.user.role in roles

    HasRole.__name__ = f"HasRole_{'_'.join(roles)}"
    return HasRole


RecordsVisits = has_role(*VISITING_ROLES)
IsSupervisorOrAbove = has_role(Role.SC, Role.RDP, Role.ADMIN)
IsRdpOrAdmin = has_role(Role.RDP, Role.ADMIN)
IsAdmin = has_role(Role.ADMIN)
# Who opens the supervision screens. Departmental (regional specialist) and national teams read
# them for their area (Brice, 20 Nov 2026); what each may decide is in `can_resolve` and
# `registry.views.coordinate_scope`.
SeesSupervision = has_role(Role.SC, Role.REGIONAL_SPECIALIST, Role.NATIONAL_SPECIALIST, Role.RDP, Role.ADMIN)
SEES_EVERYONE = (Role.NATIONAL_SPECIALIST, Role.RDP, Role.ADMIN)


def region_commune_ids(region_id) -> set:
    """Ids of every unit in a region (the region itself included): a user's ``commune`` or a
    worksite's ``village`` is in the region when its id is in this set."""
    from administrativelevels.models import AdministrativeUnit

    if not region_id:
        return set()
    return set(AdministrativeUnit.get_descendant_ids([region_id])) | {region_id}


def in_region(viewer, user) -> bool:
    return bool(viewer.region_id and user.commune_id and user.commune_id in region_commune_ids(viewer.region_id))


def supervised_users(viewer):
    """Field staff (FT, FC, SC) whose supervision the viewer may read: an SC's team, a regional
    specialist's département, everyone for the national level, the RdP and admins."""
    from authorization.models import FIELD_STAFF_ROLES, User

    users = User.objects.filter(role__in=FIELD_STAFF_ROLES)
    if viewer.role in SEES_EVERYONE:
        return users
    if viewer.role == Role.REGIONAL_SPECIALIST:
        return users.filter(commune_id__in=region_commune_ids(viewer.region_id))
    if viewer.role == Role.SC:
        return users.filter(supervisor=viewer)
    return users.none()


def can_view_user(viewer, user) -> bool:
    if viewer.pk == user.pk or viewer.role in SEES_EVERYONE:
        return True
    if viewer.role == Role.REGIONAL_SPECIALIST:
        return in_region(viewer, user)
    return viewer.role == Role.SC and user.supervisor_id == viewer.pk


def can_view_visit(viewer, visit) -> bool:
    """Photos and visit detail: the owner, their SC, specialists and the RdP (architecture §security)."""
    return can_view_user(viewer, visit.user) or viewer.role in SPECIALIST_ROLES


def can_resolve(viewer, visit) -> bool:
    """BR-10: the owner's SC; the RdP for anyone without a supervisor (SCs, specialists).
    Amended 20 Dec 2026 (Brice, 20 Nov): the departmental level may take over for the field staff
    of its département, e.g. while a communal supervisor is absent. Nothing is reassigned and no
    timer runs: it is one more person allowed to take the same data decision."""
    if viewer.pk == visit.user_id:
        return False
    if viewer.role == Role.ADMIN:
        return True
    if viewer.role == Role.REGIONAL_SPECIALIST:
        from authorization.models import FIELD_STAFF_ROLES

        return visit.user.role in FIELD_STAFF_ROLES and in_region(viewer, visit.user)
    if viewer.role == Role.RDP:
        return visit.user.supervisor_id is None
    return viewer.role == Role.SC and visit.user.supervisor_id == viewer.pk


def visible_visits(viewer):
    """Visits the viewer may open: consistent with `can_view_visit`."""
    from django.db.models import Q

    from fieldmonitoring.visits.models import Visit

    visits = Visit.objects.all()
    if viewer.role in (Role.RDP, Role.ADMIN) or viewer.role in SPECIALIST_ROLES:
        return visits
    if viewer.role == Role.SC:
        return visits.filter(Q(user=viewer) | Q(user__supervisor=viewer))
    return visits.filter(user=viewer)


def visible_worksites(viewer):
    """Worksites the viewer may open, in any status (history stays readable)."""
    from fieldmonitoring.registry.models import Worksite

    worksites = Worksite.objects.select_related("village__parent", "commune", "region")
    if viewer.role in (Role.RDP, Role.ADMIN, Role.NATIONAL_SPECIALIST):
        return worksites
    if viewer.role == Role.REGIONAL_SPECIALIST:
        return worksites.filter(region_id=viewer.region_id)
    if viewer.role == Role.SC:
        return worksites.filter(commune_id=viewer.commune_id)
    return worksites.filter(assignments__user=viewer).distinct()
