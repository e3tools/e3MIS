"""Departmental and national teams (Brice, 20 Nov 2026): they read supervision for their area, the
departmental level may take over validations (BR-10 amended), and the phone identifier is
information only."""

import pytest
from django.contrib.gis.geos import Point

from administrativelevels.models import AdministrativeUnit
from authorization.models import Role
from datetime import date

from fieldmonitoring.registry.models import ProvisionalCoordinate, Worksite, WorksiteAssignment
from fieldmonitoring.visits.models import Visit
from tests.fieldmonitoring.conftest import BASE_LAT, BASE_LNG, make_user

pytestmark = pytest.mark.django_db


@pytest.fixture
def unverified(ft, worksite, check_in):
    return check_in(ft, worksite, accuracy_m=500).json()["id"]


@pytest.fixture
def elsewhere(levels):
    """Another région with its own commune, SC, agent and site."""
    region = AdministrativeUnit.objects.create(name="Poro", level=levels["region"])
    commune = AdministrativeUnit.objects.create(name="Korhogo", level=levels["commune"], parent=region)
    village = AdministrativeUnit.objects.create(name="Lataha", level=levels["village"], parent=commune)
    sc = make_user("salif", Role.SC, commune=commune)
    ft = make_user("yacouba", Role.FT, commune=commune, supervisor=sc)
    site = Worksite.objects.create(name="École E-1", village=village, location=Point(BASE_LNG, BASE_LAT, srid=4326))
    WorksiteAssignment.objects.create(user=ft, worksite=site, assigned_on=date(2026, 1, 1))
    return {"region": region, "sc": sc, "ft": ft, "site": site, "specialist": make_user(
        "poro", Role.REGIONAL_SPECIALIST, region=region)}


# --- Reading supervision ------------------------------------------------------------------


def test_regional_specialist_reads_the_team_of_their_region_only(regional, ft, sc, elsewhere, client_for):
    body = client_for(regional).get("/api/v1/team/presence/").json()
    names = {r["full_name"] for r in body["rows"]}
    assert names == {"Ibrahim", "Koffi"}
    row = next(r for r in body["rows"] if r["full_name"] == "Ibrahim")
    assert row["commune"] == "Dabou" and row["supervisor"] == "Koffi"


def test_national_specialist_reads_every_team(national, ft, elsewhere, client_for):
    names = {r["full_name"] for r in client_for(national).get("/api/v1/team/presence/").json()["rows"]}
    assert {"Ibrahim", "Yacouba"} <= names


def test_facilitator_still_cannot_read_supervision(ft, client_for):
    assert client_for(ft).get("/api/v1/team/presence/").status_code == 403
    assert client_for(ft).get("/api/v1/review/queue/").status_code == 403


def test_regional_queue_lists_what_waits_in_the_region(regional, elsewhere, unverified, check_in, client_for):
    other = check_in(elsewhere["ft"], elsewhere["site"], accuracy_m=500).json()["id"]
    queue = client_for(regional).get("/api/v1/review/queue/").json()
    assert [v["id"] for v in queue] == [unverified]
    assert queue[0]["user"]["commune"] == "Dabou" and queue[0]["user"]["supervisor"] == "Koffi"
    assert other in [v["id"] for v in client_for(elsewhere["specialist"]).get("/api/v1/review/queue/").json()]


def test_regional_specialist_opens_a_profile_in_their_region_only(regional, ft, elsewhere, client_for):
    client = client_for(regional)
    assert client.get(f"/api/v1/users/{ft.pk}/profile/").status_code == 200
    assert client.get(f"/api/v1/users/{elsewhere['ft'].pk}/profile/").status_code == 403


# --- Taking over (BR-10 amended) ----------------------------------------------------------


def test_br10_regional_specialist_takes_over_a_review_in_their_region(regional, unverified, client_for):
    body = client_for(regional).post(f"/api/v1/review/{unverified}/", {"resolution": "verified"}, format="json")
    assert body.status_code == 200 and body.json()["state"] == "verified"
    assert Visit.objects.get(pk=unverified).resolved_by == regional


def test_br10_regional_specialist_cannot_decide_outside_their_region(regional, elsewhere, check_in, client_for):
    visit_id = check_in(elsewhere["ft"], elsewhere["site"], accuracy_m=500).json()["id"]
    response = client_for(regional).post(f"/api/v1/review/{visit_id}/", {"resolution": "missed"}, format="json")
    assert response.status_code == 403


def test_br10_national_specialist_reads_but_does_not_decide(national, unverified, client_for):
    client = client_for(national)
    assert [v["id"] for v in client.get("/api/v1/review/queue/").json()] == [unverified]
    assert client.post(f"/api/v1/review/{unverified}/", {"resolution": "verified"}, format="json").status_code == 403


def test_br10_regional_specialist_own_visit_still_goes_to_the_rdp(regional, rdp, unmapped_worksite, check_in, client_for):
    visit_id = check_in(regional, unmapped_worksite).json()["id"]
    assert visit_id not in [v["id"] for v in client_for(regional).get("/api/v1/review/queue/").json()]
    response = client_for(regional).post(f"/api/v1/review/{visit_id}/", {"resolution": "verified"}, format="json")
    assert response.status_code == 403
    assert visit_id in [v["id"] for v in client_for(rdp).get("/api/v1/review/queue/").json()]


def test_no_path_to_missed_without_a_human_when_the_region_takes_over(regional, unverified, client_for):
    client_for(regional).post(f"/api/v1/review/{unverified}/", {"resolution": "missed"}, format="json")
    visit = Visit.objects.get(pk=unverified)
    assert visit.state == "missed" and visit.resolved_by_id == regional.pk


def test_regional_specialist_confirms_a_position_in_their_region(regional, ft, unmapped_worksite, elsewhere, client_for):
    here = ProvisionalCoordinate.objects.create(
        worksite=unmapped_worksite, location=Point(BASE_LNG, BASE_LAT, srid=4326), captured_by=ft)
    far_site = Worksite.objects.create(name="Puits P-2", village=elsewhere["site"].village, location=None)
    there = ProvisionalCoordinate.objects.create(
        worksite=far_site, location=Point(BASE_LNG, BASE_LAT, srid=4326), captured_by=elsewhere["ft"])
    client = client_for(regional)
    listed = client.get("/api/v1/coordinates/pending/").json()
    assert [r["worksite"]["id"] for r in listed["results"]] == [str(unmapped_worksite.pk)]
    assert client.post(f"/api/v1/coordinates/{here.pk}/confirm/").status_code == 200
    assert client.post(f"/api/v1/coordinates/{there.pk}/confirm/").status_code == 404
    unmapped_worksite.refresh_from_db()
    assert unmapped_worksite.location is not None


def test_national_specialist_does_not_confirm_positions(national, client_for):
    assert client_for(national).get("/api/v1/coordinates/pending/").status_code == 403


# --- Check-in list ------------------------------------------------------------------------


def test_worksites_carry_their_region_for_the_check_in_filter(regional, worksite, client_for):
    site = client_for(regional).get(f"/api/v1/worksites/nearby/?lat={BASE_LAT}&lng={BASE_LNG}").json()[0]
    assert site["region"] == "Béré" and site["commune"] == "Dabou" and site["village"]["name"] == "Séguéla"


def test_sc_checks_in_at_any_site_of_their_commune(sc, worksite, check_in):
    assert check_in(sc, worksite).status_code == 201


# --- Phone identifier ---------------------------------------------------------------------


def flags(response):
    return {f["kind"] for f in response.json()["flags"]}


def test_device_id_is_stored_and_never_changes_the_state(ft, worksite, check_in):
    response = check_in(ft, worksite, device_id="phone-A")
    assert response.json()["state"] == "in_progress" and response.json()["device_id"] == "phone-A"
    assert not flags(response) & {"device_changed", "device_shared"}


def test_device_changed_is_a_flag_only(ft, worksite, check_in):
    check_in(ft, worksite, device_id="phone-A")
    response = check_in(ft, worksite, device_id="phone-B")
    assert "device_changed" in flags(response)
    assert response.json()["state"] == "in_progress"  # information: never unverified, never missed


def test_device_shared_between_accounts_is_a_flag_only(ft, fc, sc, worksite, check_in):
    check_in(sc, worksite, device_id="phone-A")
    response = check_in(ft, worksite, device_id="phone-A")
    assert "device_shared" in flags(response) and response.json()["state"] == "in_progress"
    detail = next(f["detail"] for f in response.json()["flags"] if f["kind"] == "device_shared")
    assert [u["full_name"] for u in detail["users"]] == ["Koffi"]


def test_builds_without_a_device_id_keep_working(ft, worksite, check_in):
    check_in(ft, worksite, device_id="phone-A")
    response = check_in(ft, worksite)
    assert response.status_code == 201 and response.json()["device_id"] == ""
    assert not flags(response) & {"device_changed", "device_shared"}
