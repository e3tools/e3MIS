"""Brice, 24 Dec 2026: an administrator deletes rows of a data table (test data, before real data),
with a confirmation and a trace; reporting tools (Power BI) read the tables with an API token."""
import csv
import io

import openpyxl
import pytest
from django.contrib.auth.models import Group
from django.test import Client
from django.urls import reverse
from django.utils import timezone, translation
from rest_framework.test import APIClient

from api.models import ApiToken
from authorization.models import CustomUser
from datahub import deletion
from datahub.models import AnswerEdit, DeletionLog
from datahub.tables import CheckInTable, RecordTable, ResponseTable
from fieldmonitoring.registry.models import ProvisionalCoordinate, Worksite, WorksiteAssignment
from fieldmonitoring.visits.models import Photo, Visit, VisitEvent, VisitState
from subprojects.models import Attachment
from trackableobjects.models import FollowUpEventResponse, TrackableObjectInstance

from .conftest import jpeg
from .test_datahub import elsewhere, forms, here, staff, web  # noqa: F401 - fixtures

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def english():
    """URLs under /en/, so labels kept in the trace are the source strings."""
    with translation.override("en"):
        yield


@pytest.fixture
def boss(db):
    """An administrator of the MIS: desktop user in the Admin group."""
    user = CustomUser.objects.create_user(email="boss@example.test", password="x", full_name="Boss")
    user.groups.add(Group.objects.get_or_create(name="Admin")[0])
    return user


def delete_url(slug, query=""):
    return reverse("datahub:table_delete", kwargs={"slug": slug}) + query


def enrich(data, agent):
    """Give a site everything a real one collects: photo, audit event, position, assignment, file,
    correction."""
    visit = data["visit"]
    photo = Photo.objects.create(file=jpeg(), size_bytes=10, perceptual_hash="abcd", uploaded_by=agent)
    Visit.objects.filter(pk=visit.pk).update(photo=photo)
    VisitEvent.objects.create(visit=visit, event="check_in", to_state=VisitState.VERIFIED)
    ProvisionalCoordinate.objects.create(
        worksite=data["site"], location=visit.checkin_location, captured_by=agent, visit=visit
    )
    WorksiteAssignment.objects.create(user=agent, worksite=data["site"], assigned_on=timezone.localdate())
    Attachment.objects.create(follow_up_event_response=data["response"], field_name="photo", file="a.jpg")
    AnswerEdit.objects.create(response=data["response"], field="taux", old_value=30, new_value=40)
    return photo


# --- Who ---------------------------------------------------------------------------------------


def test_only_administrators_see_the_delete_buttons_and_may_delete(boss, staff, regional, forms, here):
    slug = f"record-{forms[0].pk}"
    page = web(boss).get(reverse("datahub:table", kwargs={"slug": slug})).content.decode()
    assert 'id="delete-form"' in page and 'name="ids"' in page
    # Brice, 27 Dec 2026: one delete button, and a box that ticks every row.
    assert page.count('btn-outline-danger') == 1
    assert 'id="tick-all"' in page and 'value="all"' not in page
    for user in (staff, regional):
        client = web(user)
        assert 'id="delete-form"' not in client.get(reverse("datahub:table", kwargs={"slug": slug})).content.decode()
        response = client.post(delete_url(slug), {"which": "all", "confirmed": "1", "reason": "x",
                                                  "expected": "1", "typed_count": "1"})
        assert response.status_code == 403
    assert TrackableObjectInstance.objects.count() == 1 and not DeletionLog.objects.exists()


def test_tables_of_traces_cannot_be_deleted_from(boss, forms, here):
    client = web(boss)
    for slug in ("validations", "positions", "edits", "deletions"):
        page = client.get(reverse("datahub:table", kwargs={"slug": slug}))
        assert page.status_code == 200 and 'id="delete-form"' not in page.content.decode()
        assert client.post(delete_url(slug), {"which": "all"}).status_code == 404


# --- Confirmation ------------------------------------------------------------------------------


def test_first_step_shows_what_goes_and_deletes_nothing(boss, ft, forms, here):
    enrich(here, ft)
    response = web(boss).post(delete_url(f"record-{forms[0].pk}"), {"which": "all"})
    assert response.status_code == 200
    plan = response.context["plan"]
    assert plan.count == 1
    counts = dict(plan.counts)
    assert counts["Follow-up forms of these records"] == 1
    assert counts["Sites"] == 1
    assert counts["Check-ins at these sites"] == 1
    assert counts["Photos of these check-ins"] == 1
    assert TrackableObjectInstance.objects.count() == 1 and Visit.objects.count() == 1


@pytest.mark.parametrize("post", [
    {"reason": "", "typed_count": "2"},  # no reason
    {"reason": "test data", "typed_count": ""},  # number not typed
    {"reason": "test data", "typed_count": "3"},  # wrong number
    {"reason": "test data", "typed_count": "2", "expected": "5"},  # rows changed since the page
])
def test_deleting_a_whole_list_needs_reason_and_typed_number(boss, forms, here, elsewhere, post):
    data = {"which": "all", "confirmed": "1", "expected": "2", **post}
    response = web(boss).post(delete_url(f"record-{forms[0].pk}"), data)
    assert response.status_code == 200 and response.context["errors"]
    assert TrackableObjectInstance.objects.count() == 2 and not DeletionLog.objects.exists()


# --- What is deleted ---------------------------------------------------------------------------


def test_deleting_a_sub_project_takes_its_forms_site_check_ins_and_leaves_a_copy(boss, ft, forms, here, elsewhere):
    photo = enrich(here, ft)
    slug = f"record-{forms[0].pk}"
    response = web(boss).post(delete_url(slug), {
        "which": "selected", "ids": [here["record"].pk], "confirmed": "1", "expected": "1",
        "reason": "Test data before the real collection",
    })
    assert response.status_code == 302
    assert not TrackableObjectInstance.objects.filter(pk=here["record"].pk).exists()
    assert not FollowUpEventResponse.objects.filter(pk=here["response"].pk).exists()
    assert not Worksite.objects.filter(pk=here["site"].pk).exists()
    assert not Visit.objects.filter(pk=here["visit"].pk).exists()
    assert not VisitEvent.objects.filter(visit_id=here["visit"].pk).exists()
    assert not Photo.objects.filter(pk=photo.pk).exists()
    assert not ProvisionalCoordinate.objects.filter(worksite_id=here["site"].pk).exists()
    # The other sub-project is untouched.
    assert TrackableObjectInstance.objects.filter(pk=elsewhere["record"].pk).exists()
    assert Visit.objects.filter(pk=elsewhere["visit"].pk).exists()

    log = DeletionLog.objects.get()
    assert (log.row_count, log.deleted_by, log.reason) == (1, boss, "Test data before the real collection")
    assert log.also_deleted["Check-ins at these sites"] == 1
    titles = [block["title"] for block in log.copy]
    assert titles == ["Sous-projet", "Inspection du chantier", "Check-ins"]
    record_block = log.copy[0]
    assert record_block["rows"][0][record_block["columns"].index("Nom du sous-projet")] == "Forage Séguéla"

    # The trace is a table, and its copy downloads as Excel with one sheet per table.
    client = web(boss)
    assert "Test data before the real collection" in client.get(
        reverse("datahub:table", kwargs={"slug": "deletions"})).content.decode()
    book = openpyxl.load_workbook(io.BytesIO(
        client.get(reverse("datahub:deletion_copy", kwargs={"pk": log.pk})).content))
    assert book.sheetnames == ["Sous-projet", "Inspection du chantier", "Check-ins"]


def test_deleting_a_follow_up_form_keeps_the_sub_project_and_the_check_in(boss, forms, here):
    response = web(boss).post(delete_url(f"response-{forms[1].pk}"), {
        "which": "selected", "ids": [here["response"].pk], "confirmed": "1", "expected": "1", "reason": "Doublon",
    })
    assert response.status_code == 302
    assert not FollowUpEventResponse.objects.exists()
    assert TrackableObjectInstance.objects.count() == 1 and Visit.objects.count() == 1
    assert Worksite.objects.filter(pk=here["site"].pk).exists()


def test_deleting_a_check_in_keeps_the_site_and_the_forms(boss, ft, forms, here):
    enrich(here, ft)
    response = web(boss).post(delete_url("check-ins"), {
        "which": "all", "confirmed": "1", "expected": "1", "typed_count": "1", "reason": "Essai",
    })
    assert response.status_code == 302
    assert not Visit.objects.exists() and not Photo.objects.exists() and not VisitEvent.objects.exists()
    assert Worksite.objects.filter(pk=here["site"].pk).exists() and TrackableObjectInstance.objects.count() == 1
    kept = FollowUpEventResponse.objects.get()
    assert kept.visit_id is None


def test_a_check_in_in_progress_is_left_alone_with_the_rows_that_would_take_it(boss, forms, here):
    """The agent is on the site and must be able to check out (non-negotiable 4)."""
    Visit.objects.filter(pk=here["visit"].pk).update(state=VisitState.IN_PROGRESS, checked_out_at=None)
    client = web(boss)
    for slug in ("check-ins", f"record-{forms[0].pk}"):
        response = client.post(delete_url(slug), {
            "which": "all", "confirmed": "1", "expected": "1", "typed_count": "1", "reason": "Essai",
        })
        assert response.status_code == 302
    assert Visit.objects.count() == 1 and TrackableObjectInstance.objects.count() == 1
    assert not DeletionLog.objects.exists()
    assert deletion.plan(CheckInTable(), Visit.objects.all()).skipped == 1
    assert deletion.plan(RecordTable(forms[0]), TrackableObjectInstance.objects.all()).skipped == 1


def test_deleting_follows_the_filters_of_the_page(boss, forms, here, elsewhere):
    query = f"?unit={elsewhere['region'].pk}"
    response = web(boss).post(delete_url("check-ins", query), {
        "which": "all", "confirmed": "1", "expected": "1", "typed_count": "1", "reason": "Essai",
    })
    assert response.status_code == 302 and response.url.endswith(query)
    assert list(Visit.objects.values_list("pk", flat=True)) == [here["visit"].pk]
    assert DeletionLog.objects.get().filters == {"unit_id": str(elsewhere["region"].pk)}


def test_an_administrator_limited_to_units_deletes_only_there(boss, region, forms, here, elsewhere):
    boss.administrative_units.add(region)
    client = web(boss)
    response = client.post(delete_url("check-ins"), {
        "which": "selected", "ids": [str(elsewhere["visit"].pk)], "confirmed": "1", "expected": "1", "reason": "x",
    })
    assert response.status_code == 302 and Visit.objects.count() == 2
    client.post(delete_url("check-ins"), {
        "which": "all", "confirmed": "1", "expected": "1", "typed_count": "1", "reason": "x",
    })
    assert list(Visit.objects.values_list("pk", flat=True)) == [elsewhere["visit"].pk]
    # The trace of deletions is read by people who see everything.
    assert client.get(reverse("datahub:deletion_copy", kwargs={"pk": DeletionLog.objects.get().pk})).status_code == 403


def test_a_deletion_never_marks_a_visit_missed(boss, forms, here, elsewhere):
    """Non-negotiable 1: cleaning data is not a path to `missed`."""
    web(boss).post(delete_url(f"response-{forms[1].pk}"), {
        "which": "all", "confirmed": "1", "expected": "2", "typed_count": "2", "reason": "x",
    })
    assert not Visit.objects.filter(state=VisitState.MISSED).exists()
    assert set(Visit.objects.values_list("state", flat=True)) == {VisitState.VERIFIED}


# --- API for reporting tools -------------------------------------------------------------------


def token_client(user):
    raw, _obj = ApiToken.mint(user=user, name="Power BI")
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    return client


def test_api_lists_the_tables_and_serves_them_with_a_token(staff, forms, here, elsewhere):
    client = token_client(staff)
    listing = client.get(reverse("api_data_tables")).json()
    by_slug = {item["slug"]: item for item in listing}
    assert by_slug["check-ins"]["rows"] == 2 and by_slug["check-ins"]["csv"].endswith("/data/tables/check-ins/csv/")
    assert f"record-{forms[0].pk}" in by_slug and f"response-{forms[1].pk}" in by_slug

    rows = client.get(reverse("api_data_table", kwargs={"slug": f"response-{forms[1].pk}"})).json()
    assert len(rows) == 2 and rows[0]["Taux d'exécution"] == "40" and rows[0]["Site ID"]

    response = client.get(reverse("api_data_table_csv", kwargs={"slug": "check-ins"}))
    assert response.status_code == 200 and response["Content-Type"].startswith("text/csv")
    text = b"".join(response.streaming_content).decode("utf-8-sig")
    lines = list(csv.reader(io.StringIO(text)))
    assert lines[0] == [str(c) for c in CheckInTable().columns()] and len(lines) == 3


def test_api_matches_the_download_of_the_page(staff, forms, here):
    slug = f"response-{forms[1].pk}"
    page = web(staff).get(reverse("datahub:table_export", kwargs={"slug": slug, "fmt": "csv"})).content.decode()
    api = b"".join(token_client(staff).get(
        reverse("api_data_table_csv", kwargs={"slug": slug})).streaming_content).decode("utf-8-sig")
    assert list(csv.reader(io.StringIO(api))) == list(csv.reader(io.StringIO(page)))
    assert [str(c) for c in ResponseTable(forms[1]).columns()] == next(csv.reader(io.StringIO(api)))


def test_api_rows_are_those_of_the_token_s_account(regional, forms, here, elsewhere):
    """A departmental account reads its département only, as on the pages."""
    client = token_client(regional)
    rows = client.get(reverse("api_data_table", kwargs={"slug": "check-ins"})).json()
    assert [row["Row ID"] for row in rows] == [str(here["visit"].pk)]
    assert client.get(reverse("api_data_table", kwargs={"slug": "check-ins"}) + f"?unit={elsewhere['region'].pk}").json() == []


def test_api_refuses_no_token_field_agents_and_writes(ft, staff, forms, here):
    url = reverse("api_data_table", kwargs={"slug": "check-ins"})
    assert APIClient().get(url).status_code == 401
    assert token_client(ft).get(url).status_code == 403
    assert token_client(ft).get(reverse("api_data_tables")).status_code == 403
    client = token_client(staff)
    assert client.post(url, {}).status_code in (403, 405)
    assert client.delete(url).status_code in (403, 405)
    assert client.get(reverse("api_data_table", kwargs={"slug": "record-999999"})).status_code == 404
    assert Client().get(reverse("api_data_table_csv", kwargs={"slug": "check-ins"})).status_code in (401, 403)
