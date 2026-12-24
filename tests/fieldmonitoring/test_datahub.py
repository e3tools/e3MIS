"""Data management in the MIS and its dashboard (Brice, 20 Nov 2026): tables per form and for the
visits, the same site ID and audit columns everywhere, corrections with a trace, downloads, and
rows limited to the user's administrative units."""
import csv
import io

import openpyxl
import pytest
from django.contrib.gis.geos import Point
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from administrativelevels.models import AdministrativeUnit
from authorization.models import CustomUser, Role
from datahub import scope
from datahub.models import AnswerEdit
from datahub.places import Places
from datahub.tables import all_tables
from fieldmonitoring.registry.models import ProvisionalCoordinate, Worksite
from fieldmonitoring.visits.models import Visit, VisitEvent, VisitState
from trackableobjects.models import (
    FollowUpEvent,
    FollowUpEventResponse,
    FollowUpEventTrackableObject,
    TrackableObject,
    TrackableObjectInstance,
)

from .conftest import BASE_LAT, BASE_LNG, make_user

pytestmark = pytest.mark.django_db

F1 = {"form": [{
    "page": {"type": "object", "properties": {
        "nom": {"type": "string"}, "village": {"type": "administrative_level"}, "secteur": {"type": "string"},
    }, "required": ["nom"]},
    "options": {"fields": {
        "nom": {"label": "Nom du sous-projet", "order": 1}, "village": {"label": "Village", "order": 2},
        "secteur": {"label": "Secteur", "order": 3},
    }},
}]}
F2 = {"form": [{
    "page": {"type": "object", "properties": {"taux": {"type": "number"}, "note": {"type": "string"}},
             "required": ["taux"]},
    "options": {"fields": {"taux": {"label": "Taux d'exécution", "order": 1}, "note": {"label": "Note", "order": 2}}},
}]}


def web(user):
    client = Client()
    client.force_login(user)
    return client


@pytest.fixture
def forms(db):
    subproject = TrackableObject.objects.create(
        name="Sous-projet", description="F1", jsonForm=F1, identifier_field="nom", creates_worksite=True,
        stages=[{"key": "works", "label": "Travaux"}, {"key": "accepted", "label": "Réceptionné"}],
    )
    inspection = FollowUpEvent.objects.create(name="Inspection du chantier", description="F2", jsonForm=F2)
    FollowUpEventTrackableObject.objects.create(follow_up_event=inspection, trackable_object=subproject)
    return subproject, inspection


def _site(forms, village, agent, name):
    """A sub-project (F1) with its site, one visit with an F2 answer, a decided review and a position."""
    subproject, inspection = forms
    record = TrackableObjectInstance.objects.create(
        trackable_object=subproject, created_by=agent, stage="works",
        jsonForm={"nom": name, "village": village.pk, "secteur": "Eau"},
    )
    site = Worksite.objects.create(name=name, village=village, trackable_object_instance=record)
    visit = Visit.objects.create(
        user=agent, worksite=site, state=VisitState.VERIFIED, checked_in_at=timezone.now(),
        checked_out_at=timezone.now(), checkin_location=Point(BASE_LNG, BASE_LAT, srid=4326),
        checkin_accuracy_m=9, checkin_idempotency_key=f"key-{name}",
    )
    response = FollowUpEventResponse.objects.create(
        follow_up_event=inspection, trackable_object_instance=record, created_by=agent, visit=visit,
        jsonForm={"taux": 40, "note": "RAS"},
    )
    return {"record": record, "site": site, "visit": visit, "response": response}


@pytest.fixture
def here(forms, village, ft):
    return _site(forms, village, ft, "Forage Séguéla")


@pytest.fixture
def elsewhere(forms, levels):
    """The same, in another département."""
    region = AdministrativeUnit.objects.create(name="Zou", level=levels["region"])
    commune = AdministrativeUnit.objects.create(name="Bohicon", level=levels["commune"], parent=region)
    arrondissement = AdministrativeUnit.objects.create(
        name="Lissèzoun", level=AdministrativeUnit.objects.first().level.__class__.objects.create(
            name="Arrondissement", order=9), parent=commune)
    village = AdministrativeUnit.objects.create(name="Gnidjazoun", level=levels["village"], parent=arrondissement)
    sc = make_user("zoe", Role.SC, commune=commune)
    agent = make_user("paul", Role.FT, supervisor=sc, commune=commune)
    data = _site(forms, village, agent, "École Gnidjazoun")
    data.update(region=region, commune=commune, village=village, sc=sc, agent=agent)
    return data


@pytest.fixture
def staff(db):
    return CustomUser.objects.create_user(email="staff@example.test", password="x", is_staff=True)


def table_slugs(forms):
    subproject, inspection = forms
    return [f"record-{subproject.pk}", f"response-{inspection.pk}", "check-ins", "validations", "positions", "edits"]


def read_csv(client, slug, query=""):
    response = client.get(reverse("datahub:table_export", kwargs={"slug": slug, "fmt": "csv"}) + query)
    assert response.status_code == 200
    rows = list(csv.reader(io.StringIO(response.content.decode())))
    return rows[0], rows[1:]


# --- Access ------------------------------------------------------------------------------------


def test_pages_render_for_desktop_staff(staff, forms, here, elsewhere):
    client = web(staff)
    assert client.get(reverse("datahub:dashboard")).status_code == 200
    assert client.get(reverse("datahub:table_list")).status_code == 200
    for slug in table_slugs(forms):
        assert client.get(reverse("datahub:table", kwargs={"slug": slug})).status_code == 200, slug
        for fmt in ("csv", "xlsx"):
            url = reverse("datahub:table_export", kwargs={"slug": slug, "fmt": fmt})
            assert client.get(url).status_code == 200, (slug, fmt)


@pytest.mark.parametrize("role", ["regional", "national", "rdp", "admin_user"])
def test_data_roles_may_open_the_data_pages(request, role, forms, here):
    """Departmental and national teams check in with the app, so they are field agents; the data
    pages are open to them all the same."""
    user = request.getfixturevalue(role)
    client = web(user)
    assert client.get(reverse("datahub:dashboard")).status_code == 200
    assert client.get(reverse("datahub:table_list")).status_code == 200
    assert client.get(reverse("datahub:table", kwargs={"slug": "check-ins"})).status_code == 200


def test_field_agents_and_supervisors_are_refused(ft, sc, forms, here):
    for user in (ft, sc):
        client = web(user)
        assert client.get(reverse("datahub:dashboard")).status_code == 403
        assert client.get(reverse("datahub:table_list")).status_code == 403
        assert client.get(reverse("datahub:table", kwargs={"slug": "check-ins"})).status_code == 403
        assert client.get(reverse("datahub:table_export", kwargs={"slug": "check-ins", "fmt": "csv"})).status_code == 403
        url = reverse("trackableobjects:trackable_object_instance_detail", kwargs={"pk": here["record"].pk})
        assert client.get(url).status_code == 403


def test_anonymous_is_sent_to_sign_in(forms):
    assert Client().get(reverse("datahub:dashboard")).status_code == 302


def test_unknown_table_and_format_are_not_found(staff, forms):
    client = web(staff)
    assert client.get(reverse("datahub:table", kwargs={"slug": "record-999999"})).status_code == 404
    assert client.get(reverse("datahub:table_export", kwargs={"slug": "check-ins", "fmt": "pdf"})).status_code == 404


def test_specialist_signing_in_on_the_web_lands_on_the_dashboard(regional, ft):
    assert web(regional).get(reverse("trackableobjects:mobile:index")).url == reverse("datahub:dashboard")
    assert web(ft).get(reverse("trackableobjects:mobile:index")).status_code == 200


def test_data_roles_do_not_see_the_form_design_menu(regional, staff, forms):
    page = web(regional).get(reverse("datahub:table_list")).content.decode()
    assert reverse("datahub:dashboard") in page
    assert reverse("trackableobjects:trackable_object_list") not in page
    assert reverse("authorization:field_agent_list") not in page
    assert reverse("trackableobjects:trackable_object_list") in web(staff).get(reverse("datahub:table_list")).content.decode()


# --- Scope -------------------------------------------------------------------------------------


def test_scope_helper(regional, national, staff, region, elsewhere):
    assert scope.scope_unit_ids(national) is None
    assert scope.scope_unit_ids(staff) is None
    ids = scope.scope_unit_ids(regional)
    assert region.pk in ids and elsewhere["village"].pk not in ids


def test_department_user_sees_only_their_rows_in_tables_and_exports(regional, staff, forms, here, elsewhere):
    """Every table, on screen and in the download."""
    VisitEvent.objects.create(visit=here["visit"], event="resolve_verified", to_state="verified", actor=staff)
    VisitEvent.objects.create(visit=elsewhere["visit"], event="resolve_missed", to_state="missed", actor=staff)
    for data in (here, elsewhere):
        ProvisionalCoordinate.objects.create(
            worksite=data["site"], location=Point(BASE_LNG, BASE_LAT, srid=4326), captured_by=data["visit"].user)
        AnswerEdit.objects.create(response=data["response"], field="taux", old_value=40, new_value=45, edited_by=staff)
    mine, others = str(here["site"].pk), str(elsewhere["site"].pk)
    for slug in table_slugs(forms):
        header, rows = read_csv(web(regional), slug)
        column = header.index("ID du site")
        assert [row[column] for row in rows] == [mine], slug
        page = web(regional).get(reverse("datahub:table", kwargs={"slug": slug})).content.decode()
        assert mine in page and others not in page, slug
        _header, everything = read_csv(web(staff), slug)
        assert {row[column] for row in everything} == {mine, others}, slug


def test_user_attached_to_units_is_limited_like_a_department(staff, forms, here, elsewhere):
    staff.administrative_units.add(elsewhere["commune"])
    header, rows = read_csv(web(staff), "check-ins")
    assert [row[header.index("ID du site")] for row in rows] == [str(elsewhere["site"].pk)]


def test_detail_pages_follow_the_scope(regional, forms, here, elsewhere):
    client = web(regional)
    record = "trackableobjects:trackable_object_instance_detail"
    answer = "trackableobjects:follow_up_event_response_detail"
    assert client.get(reverse(record, kwargs={"pk": here["record"].pk})).status_code == 200
    assert client.get(reverse(answer, kwargs={"pk": here["response"].pk})).status_code == 200
    assert client.get(reverse(record, kwargs={"pk": elsewhere["record"].pk})).status_code == 404
    assert client.get(reverse(answer, kwargs={"pk": elsewhere["response"].pk})).status_code == 404
    post = client.post(reverse(answer, kwargs={"pk": elsewhere["response"].pk}), {"taux": "1"})
    assert post.status_code == 404
    elsewhere["response"].refresh_from_db()
    assert elsewhere["response"].jsonForm["taux"] == 40


def test_dashboard_counts_follow_the_scope(regional, staff, forms, here, elsewhere):
    mine = web(regional).get(reverse("datahub:dashboard")).context
    everything = web(staff).get(reverse("datahub:dashboard")).context
    assert mine["check_ins"]["week"]["total"] == 1 and everything["check_ins"]["week"]["total"] == 2
    # The agent's fixture site (not a sub-project) is in the département too.
    assert mine["sites"]["total"] == 2 and everything["sites"]["total"] == 3
    assert mine["subprojects"][0]["total"] == 1 and everything["subprojects"][0]["total"] == 2
    assert [s for s in mine["subprojects"][0]["stages"] if s["label"] == "Travaux"][0]["count"] == 1
    assert mine["subprojects"][0]["sectors"] == [{"label": "Eau", "count": 1}]
    assert [row["total"] for row in mine["forms_received"]] == [1, 1]
    assert mine["agents"]["total"] == 2  # the FT and their SC; the other département's two are not counted


def test_dashboard_lists_what_waits_for_validation_by_commune(regional, staff, forms, here, elsewhere, sc):
    Visit.objects.filter(pk=here["visit"].pk).update(state=VisitState.UNVERIFIED, unverified_reason="no_coordinate")
    ProvisionalCoordinate.objects.create(
        worksite=here["site"], location=Point(BASE_LNG, BASE_LAT, srid=4326), captured_by=here["visit"].user)
    rows = web(regional).get(reverse("datahub:dashboard")).context["awaiting"]
    assert rows == [{
        "commune": "Dabou", "positions": 1, "visits": 1, "oldest": rows[0]["oldest"], "supervisors": sc.full_name,
        "waiting_days": 0,
    }]
    assert web(staff).get(reverse("datahub:dashboard")).context["check_ins"]["week"]["awaiting"] == 1


def test_unit_filter_narrows_and_cannot_widen(regional, staff, forms, here, elsewhere):
    header, rows = read_csv(web(staff), "check-ins", f"?unit={elsewhere['commune'].pk}")
    assert [row[header.index("ID du site")] for row in rows] == [str(elsewhere["site"].pk)]
    _header, rows = read_csv(web(regional), "check-ins", f"?unit={elsewhere['commune'].pk}")
    assert rows == []


def test_unit_filter_is_a_cascade_from_the_users_scope(regional, staff, region, here, elsewhere):
    """Brice, 22 Dec 2026: one list per level, not one list of every unit."""
    village, commune = elsewhere["village"], elsewhere["commune"]
    # Unlimited user, nothing picked: only the top of the tree.
    steps = scope.unit_cascade(staff)
    assert len(steps) == 1 and steps[0]["selected"] is None
    top = {pk for pk, _name in steps[0]["options"]}
    assert region.pk in top and commune.pk not in top
    # A village picked: one step per level down to it, each with its choice.
    steps = scope.unit_cascade(staff, village.pk)
    assert steps[-1]["selected"] == village.pk
    assert [step["selected"] for step in steps] == [elsewhere["region"].pk, commune.pk, village.parent_id, village.pk]
    # A commune picked: its children are offered next, nothing chosen yet.
    steps = scope.unit_cascade(staff, commune.pk)
    assert steps[-2]["selected"] == commune.pk and steps[-1]["selected"] is None
    assert [pk for pk, _name in steps[-1]["options"]] == [village.parent_id]
    # A departmental user starts at their département and is never offered another one.
    steps = scope.unit_cascade(regional)
    assert [pk for pk, _name in steps[0]["options"]] == [region.pk]
    assert len(scope.unit_cascade(regional, commune.pk)) == 1


def test_unit_children_endpoint_follows_the_scope(regional, staff, region, commune, other_commune, elsewhere, fc):
    inside = reverse("datahub:unit_children", kwargs={"pk": region.pk})
    outside = reverse("datahub:unit_children", kwargs={"pk": elsewhere["region"].pk})
    names = [unit["name"] for unit in web(regional).get(inside).json()["units"]]
    assert names and names == sorted(names)
    assert web(regional).get(outside).json()["units"] == []
    assert web(staff).get(outside).json()["units"]
    assert web(fc).get(inside).status_code == 403


def test_table_and_dashboard_pages_show_the_cascade(staff, forms, here, elsewhere):
    for url in (reverse("datahub:table", kwargs={"slug": "check-ins"}), reverse("datahub:dashboard")):
        page = web(staff).get(url, {"unit": elsewhere["commune"].pk}).content.decode()
        assert f'name="unit" value="{elsewhere["commune"].pk}"' in page
        assert page.count("<select") >= 2 and "data-children-url" in page


def test_date_filter(staff, forms, here):
    _header, rows = read_csv(web(staff), "check-ins", "?date_to=2020-01-01")
    assert rows == []
    _header, rows = read_csv(web(staff), "check-ins", "?date_from=2020-01-01")
    assert len(rows) == 1


# --- Columns -----------------------------------------------------------------------------------


def test_form_tables_carry_the_site_id_and_the_audit_columns(staff, forms, here, ft):
    subproject, inspection = forms
    header, rows = read_csv(web(staff), f"response-{inspection.pk}")
    row = dict(zip(header, rows[0]))
    assert row["ID de la ligne"] == here["response"].display_id
    assert row["ID du site"] == str(here["site"].pk)
    assert row["ID du sous-projet"] == here["record"].display_id
    assert row["Taux d'exécution"] == "40"
    assert row["ID de l'utilisateur"] == str(ft.pk) and row["Utilisateur"] == ft.full_name
    assert row["Rôle"] == "Facilitateur technique"
    assert (row["Village"], row["Commune"], row["Département"]) == ("Séguéla", "Dabou", "Béré")
    assert row["ID de la visite"] == str(here["visit"].pk)
    assert row["Début du formulaire (pointage d'arrivée)"] and row["Fin du formulaire (pointage de départ)"]
    assert (row["Latitude"], row["Longitude"], row["Précision (m)"]) == (str(BASE_LAT), str(BASE_LNG), "9")
    assert row["Reçu par le serveur"] and row["Mis à jour"] and row["Version"] == "1"

    header, rows = read_csv(web(staff), f"record-{subproject.pk}")
    row = dict(zip(header, rows[0]))
    assert row["ID de la ligne"] == row["ID du sous-projet"] == here["record"].display_id
    assert row["ID du site"] == str(here["site"].pk) and row["Étape"] == "Travaux"
    # Not filled during a visit: no start, end or position is invented.
    assert row["Début du formulaire (pointage d'arrivée)"] == "" and row["Latitude"] == ""


def test_every_table_has_the_merge_keys(staff, forms, here):
    for table in all_tables():
        if table.slug == "deletions":  # one row per deletion, not per site
            continue
        header, _rows = read_csv(web(staff), table.slug)
        assert {"ID de la ligne", "ID du site", "ID du sous-projet"} <= set(header), table.slug
        assert len(header) == len(set(header)), table.slug


def test_page_and_download_have_the_same_columns(staff, forms, here):
    for slug in table_slugs(forms):
        columns = [str(c) for c in web(staff).get(reverse("datahub:table", kwargs={"slug": slug})).context["columns"]]
        header, _rows = read_csv(web(staff), slug)
        assert columns == header, slug
        book = openpyxl.load_workbook(io.BytesIO(
            web(staff).get(reverse("datahub:table_export", kwargs={"slug": slug, "fmt": "xlsx"})).content))
        assert [cell.value for cell in book.active[1]] == header, slug


def test_arrondissement_is_the_unit_between_village_and_commune(elsewhere, village):
    places = Places()
    assert places.of(elsewhere["village"].pk) == {
        "village": "Gnidjazoun", "arrondissement": "Lissèzoun", "commune": "Bohicon", "department": "Zou"}
    assert places.of(village.pk)["arrondissement"] == ""


def test_tables_are_paginated(staff, forms, here):
    Visit.objects.bulk_create([
        Visit(user=here["visit"].user, worksite=here["site"], state=VisitState.VERIFIED,
              checked_in_at=timezone.now(), checkin_idempotency_key=f"bulk-{n}")
        for n in range(60)
    ])
    context = web(staff).get(reverse("datahub:table", kwargs={"slug": "check-ins"})).context
    assert len(context["rows"]) == 50 and context["page"].paginator.count == 61
    assert len(web(staff).get(reverse("datahub:table", kwargs={"slug": "check-ins"}) + "?page=2").context["rows"]) == 11
    _header, rows = read_csv(web(staff), "check-ins")
    assert len(rows) == 61


# --- Corrections -------------------------------------------------------------------------------


def test_a_correction_is_traced(regional, staff, forms, here):
    """Who, when, which question, from what to what, and why; the version goes up for the phones."""
    url = reverse("trackableobjects:follow_up_event_response_detail", kwargs={"pk": here["response"].pk})
    answer = web(regional).post(url, {"taux": "45", "note": "RAS", "edit_reason": "Erreur de saisie"})
    assert answer.status_code == 302
    here["response"].refresh_from_db()
    assert here["response"].jsonForm["taux"] == 45 and here["response"].version == 2
    edit = AnswerEdit.objects.get()
    assert (edit.response_id, edit.field, edit.label) == (here["response"].pk, "taux", "Taux d'exécution")
    assert (edit.old_value, edit.new_value, edit.reason, edit.edited_by) == (40, 45, "Erreur de saisie", regional)
    # Shown on the page and in the "Corrections" table.
    assert "Erreur de saisie" in web(staff).get(url).content.decode()
    header, rows = read_csv(web(staff), "edits")
    row = dict(zip(header, rows[0]))
    assert row["Ligne corrigée"] == here["response"].display_id and row["ID du site"] == str(here["site"].pk)
    assert (row["Ancienne valeur"], row["Nouvelle valeur"], row["Motif"]) == ("40", "45", "Erreur de saisie")
    assert row["Utilisateur"] == regional.full_name


def test_saving_without_a_change_writes_no_trace(staff, forms, here):
    url = reverse("trackableobjects:follow_up_event_response_detail", kwargs={"pk": here["response"].pk})
    assert web(staff).post(url, {"taux": "40", "note": "RAS"}).status_code == 302
    assert not AnswerEdit.objects.exists()


def test_a_record_correction_is_traced_too(staff, forms, here, village):
    url = reverse("trackableobjects:trackable_object_instance_detail", kwargs={"pk": here["record"].pk})
    answer = web(staff).post(url, {"nom": "Forage de Séguéla", "village": village.pk, "secteur": "Eau"})
    assert answer.status_code == 302, answer.context and answer.context["form"].errors
    edit = AnswerEdit.objects.get()
    assert (edit.record_id, edit.field, edit.old_value, edit.new_value) == (
        here["record"].pk, "nom", "Forage Séguéla", "Forage de Séguéla")
