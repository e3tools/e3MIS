"""Sub-project forms (COSO spec, 7 Oct 2026): identification creates the worksite, and the
lifecycle opens inspection → provisional handover → post-handover follow-up.

The forms come from the real seed command, so these tests also check its schemas.
"""
import uuid

import pytest
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import Client

from administrativelevels.models import RURAL, URBAN
from fieldmonitoring.registry.models import DecisionStatus, ProvisionalCoordinate, Worksite
from trackableobjects import lifecycle, visibility
from trackableobjects.management.commands.seed_demo_forms import DEMO_GROUP
from trackableobjects.management.commands import seed_suivi_chantier as spec
from trackableobjects.models import (
    FollowUpEvent,
    FollowUpEventResponse,
    RecordStageChange,
    TrackableObject,
    TrackableObjectInstance,
)

from .conftest import BASE_LAT, BASE_LNG

pytestmark = pytest.mark.django_db

SYNC, PUSH = "/api/v1/forms/sync/", "/api/v1/forms/push/"
PHOTO = "Attachment"


@pytest.fixture
def forms(levels):
    call_command("seed_suivi_chantier", stdout=open("/dev/null", "w"))
    return {
        "record": TrackableObject.objects.get(name=spec.RECORD),
        "f2": FollowUpEvent.objects.get(name=spec.F2),
        "f3": FollowUpEvent.objects.get(name=spec.F3),
        "f4": FollowUpEvent.objects.get(name=spec.F4),
    }


@pytest.fixture
def agent(fc):
    fc.groups.add(Group.objects.get(name=DEMO_GROUP))
    return fc


def push(client_for, user, *items):
    r = client_for(user).post(PUSH, {"items": list(items)}, format="json")
    assert r.status_code == 200, r.content
    return r.json()["results"]


def identification(village, **overrides):
    answers = {
        "nom": "Forage de Séguéla",
        "financement": "FA1",
        "sous_composante": "1.1 – Infrastructures résilientes au climat",
        "secteur": "Eau et assainissement",
        "sous_secteur_s03": "Eau potable",
        "investissements_connexes": ["Château d'eau / réservoir", "Bornes-fontaines"],
        "cout_previsionnel": 24_000_000,
        "village": village.pk,
        "site_physique": True,
        "position": f"{BASE_LAT:.6f} {BASE_LNG:.6f} 8.00",
        "maitrise_ouvrage": "MOC",
        "screening_es": True,
        "categorie_es": "SMES",
        "entreprise": "BTP Sud",
        "montant": 25_000_000,
        "date_demarrage": "2026-09-01",
        "date_fin_prevue": "2027-03-01",
        "photo_initiale_1": PHOTO,
        "photo_initiale_2": PHOTO,
    }
    answers.update(overrides)
    return answers


def inspection(**overrides):
    answers = {
        "phase": "Gros œuvre",
        "taux_physique": 40,
        "taux_financier": 30,
        "entreprise_presente": False,
        "responsable_hse": True,
        "pharmacie": True,
        "signalisation": "Non",
        "travaux_hauteur": False,
        "dechets": "Satisfaisante",
        "incident": False,
        "autre_probleme": False,
        "retard": False,
        "photo_1": PHOTO,
        "photo_2": PHOTO,
    }
    answers.update(overrides)
    return answers


def completed(**overrides):
    """An inspection at "Travaux achevés" with the questions of 4 Dec 2026 (2.3.6–2.3.10, 2.10.2)."""
    answers = inspection(
        phase=spec.DONE, taux_physique=100, taux_financier=95, infrastructures=1, beneficiaires_hommes=120,
        beneficiaires_femmes=130, audit_social=False, retenue_garantie="Oui", retenue_taux=5,
    )
    answers.update(overrides)
    return answers


def handover(decision, **overrides):
    answers = {
        "date_reception": "2026-10-01",
        "parties": ["Commune", "Entreprise"],
        "decision": decision,
        "audit_social": True,
        "audit_date": "2026-10-01",
        "photo_1": PHOTO,
        "photo_2": PHOTO,
    }
    if decision == spec.POSTPONED:
        answers.update(motif_ajournement="Fuite au réservoir", date_nouvelle_reception="2026-11-01")
    else:
        answers["proces_verbal"] = PHOTO
    answers.update(overrides)
    return answers


def post_handover():
    return {
        "reception_definitive": False,
        "etat": "Fonctionnel", "degradations": False, "comite": True, "comite_fonctionnel": True,
        "entretien": False, "usagers": 300, "photo_1": PHOTO, "photo_2": PHOTO,
    }


def new_record(forms, answers):
    return {"kind": "record", "op": "create", "client_uuid": str(uuid.uuid4()),
            "trackable_object_id": forms["record"].pk, "answers": answers}


def new_response(event, record_id, answers):
    return {"kind": "response", "op": "create", "client_uuid": str(uuid.uuid4()),
            "follow_up_event_id": event.pk, "record_id": record_id, "answers": answers}


@pytest.fixture
def subproject(forms, agent, village, client_for):
    [result] = push(client_for, agent, new_record(forms, identification(village)))
    assert result["status"] == "created", result
    return TrackableObjectInstance.objects.get(pk=result["id"])


def answer(client_for, agent, event, record, answers):
    [result] = push(client_for, agent, new_response(event, record.pk, answers))
    assert result["status"] == "created", result
    record.refresh_from_db()
    return result


# --- the seed command -----------------------------------------------------------------------


def test_seed_creates_the_four_forms_and_is_idempotent(forms):
    record = forms["record"]
    assert record.creates_worksite and lifecycle.stage_keys(record)[0] == "works"
    assert set(record.follow_up_events.values_list("name", flat=True)) == {spec.F2, spec.F3, spec.F4}
    versions = {e.pk: e.schema_version for e in FollowUpEvent.objects.all()}
    call_command("seed_suivi_chantier", stdout=open("/dev/null", "w"))
    assert TrackableObject.objects.filter(name=spec.RECORD).count() == 1
    assert {e.pk: e.schema_version for e in FollowUpEvent.objects.all()} == versions


def test_seed_lists_all_37_subsectors():
    assert sum(len(v) for v in spec.SECTORS.values()) == 37 and len(spec.SECTORS) == 8


# --- F1 identification -----------------------------------------------------------------------


def test_identification_creates_worksite_with_coordinates_pending(subproject, agent, village, config):
    assert subproject.stage == "works"
    worksite = Worksite.objects.get(trackable_object_instance=subproject)
    assert worksite.name == "Forage de Séguéla" and worksite.village == village
    # No geofence until a supervisor confirms the position: check-ins are unverified, never missed.
    assert worksite.location is None and worksite.is_provisional
    capture = ProvisionalCoordinate.objects.get(worksite=worksite)
    assert capture.status == DecisionStatus.PENDING and capture.captured_by == agent and capture.accuracy_m == 8
    assert abs(capture.location.y - BASE_LAT) < 1e-6
    assert worksite.assignments.filter(user=agent).exists()
    assert list(subproject.administrative_units.all()) == [village]
    assert worksite.tolerance_m == config.default_tolerance_m  # village zone unknown


@pytest.mark.parametrize("zone, radius", [(URBAN, 50), (RURAL, 100)])
def test_worksite_radius_follows_village_zone(forms, agent, village, client_for, zone, radius):
    village.zone = zone
    village.save()
    push(client_for, agent, new_record(forms, identification(village)))
    assert Worksite.objects.get(village=village).tolerance_m == radius


def test_subsector_is_required_only_for_the_chosen_sector(forms, agent, village, client_for):
    missing = identification(village)
    del missing["sous_secteur_s03"]
    [result] = push(client_for, agent, new_record(forms, missing))
    assert result["status"] == "invalid" and "sous_secteur_s03" in result["errors"]
    [ok] = push(client_for, agent, new_record(forms, identification(village, sous_secteur_s01="Mares")))
    assert ok["status"] == "created"
    assert "sous_secteur_s01" not in TrackableObjectInstance.objects.get(pk=ok["id"]).jsonForm


def test_no_physical_site_still_needs_a_position_but_not_the_photos(forms, agent, village, client_for):
    answers = identification(village, site_physique=False)
    for name in ("photo_initiale_1", "photo_initiale_2"):
        del answers[name]
    [ok] = push(client_for, agent, new_record(forms, answers))
    assert ok["status"] == "created"
    del answers["position"]
    [result] = push(client_for, agent, new_record(forms, answers))
    assert result["status"] == "invalid" and "position" in result["errors"]


def test_editing_the_name_renames_the_worksite(subproject, agent, client_for, village):
    item = {"kind": "record", "op": "update", "id": subproject.pk, "base_version": subproject.version,
            "answers": identification(village, nom="Forage de Séguéla Nord")}
    [result] = push(client_for, agent, item)
    assert result["status"] == "updated"
    assert Worksite.objects.get(trackable_object_instance=subproject).name == "Forage de Séguéla Nord"
    assert Worksite.objects.count() == 1


# --- lifecycle -------------------------------------------------------------------------------


def test_full_lifecycle_works_acceptance_postponed_accepted(subproject, forms, agent, client_for):
    answer(client_for, agent, forms["f2"], subproject, inspection())
    assert subproject.stage == "works"
    answer(client_for, agent, forms["f2"], subproject, completed())
    assert subproject.stage == "acceptance"
    answer(client_for, agent, forms["f3"], subproject, handover(spec.POSTPONED))
    assert subproject.stage == "postponed"
    answer(client_for, agent, forms["f3"], subproject, handover(spec.PRONOUNCED))
    assert subproject.stage == "accepted"
    answer(client_for, agent, forms["f4"], subproject, post_handover())
    assert subproject.stage == "accepted"
    moves = [(c.from_stage, c.to_stage) for c in RecordStageChange.objects.order_by("id")]
    assert moves == [("works", "acceptance"), ("acceptance", "postponed"), ("postponed", "accepted")]


def test_handover_requires_minutes_unless_postponed(subproject, forms, agent, client_for):
    lifecycle._move(subproject, "acceptance")
    no_minutes = handover(spec.PRONOUNCED)
    del no_minutes["proces_verbal"]
    [result] = push(client_for, agent, new_response(forms["f3"], subproject.pk, no_minutes))
    assert result["status"] == "invalid" and "proces_verbal" in result["errors"]


def test_definitive_stop_terminates_and_supervisor_reopens(subproject, forms, agent, client_for, sc):
    stop = inspection(phase=spec.STOPPED, arret_date="2026-10-01", arret_nature=spec.DEFINITIVE,
                      arret_raisons=["Litige foncier"])
    answer(client_for, agent, forms["f2"], subproject, stop)
    assert subproject.stage == "terminated"
    assert list(visibility.available_follow_up_events(agent, subproject)) == []
    assert lifecycle.reopen(subproject, sc, note="Résiliation annulée") == "works"
    change = subproject.stage_changes.first()
    assert (change.from_stage, change.to_stage, change.changed_by, change.note) == (
        "terminated", "works", sc, "Résiliation annulée"
    )


def test_temporary_stop_asks_for_restart_date_and_stays_in_works(subproject, forms, agent, client_for):
    stop = inspection(phase=spec.STOPPED, arret_date="2026-10-01", arret_nature=spec.TEMPORARY,
                      arret_raisons=["Autre"])
    [result] = push(client_for, agent, new_response(forms["f2"], subproject.pk, stop))
    assert result["status"] == "invalid" and {"arret_raison_autre", "reprise_date"} <= set(result["errors"])
    answer(client_for, agent, forms["f2"], subproject,
           {**stop, "arret_raison_autre": "Fête locale", "reprise_date": "2099-01-01"})
    assert subproject.stage == "works"


def test_late_offline_answer_is_kept_but_moves_nothing(subproject, forms, agent, client_for):
    lifecycle._move(subproject, "accepted")
    # An inspection saying "works finished", filled offline before the handover, arrives now.
    result = answer(client_for, agent, forms["f2"], subproject, completed())
    assert FollowUpEventResponse.objects.filter(pk=result["id"]).exists()
    assert subproject.stage == "accepted"


def test_available_events_follow_the_stage(subproject, forms, agent):
    def names():
        return {e.name for e in visibility.available_follow_up_events(agent, subproject)}

    assert names() == {spec.F2}
    lifecycle._move(subproject, "acceptance")
    assert names() == {spec.F2, spec.F3}
    lifecycle._move(subproject, "postponed")
    assert names() == {spec.F2, spec.F3}
    lifecycle._move(subproject, "accepted")
    assert names() == {spec.F4}


def test_record_types_without_stages_are_unchanged(fc):
    plain = TrackableObject.objects.create(name="Plain", description="", jsonForm={})
    record = TrackableObjectInstance.objects.create(trackable_object=plain, jsonForm={})
    lifecycle.on_record_created(record, fc)
    assert record.stage == "" and lifecycle.is_open(FollowUpEvent(stages=["works"]), record)


def test_sync_sends_stages_rules_and_record_stage(subproject, forms, agent, client_for):
    body = client_for(agent).get(SYNC).json()
    [record_type] = [t for t in body["trackable_objects"] if t["id"] == forms["record"].pk]
    assert record_type["stages"][0] == {"key": "works", "label": "Travaux en cours"}
    assert record_type["creates_worksite"] is True
    f3 = next(e for e in body["follow_up_events"] if e["id"] == forms["f3"].pk)
    assert f3["stages"] == ["acceptance", "postponed"] and f3["stage_rules"][0]["to"] == "accepted"
    [record] = [r for r in body["records"] if r["id"] == subproject.pk]
    assert record["stage"] == "works"


# --- MIS: reopen ------------------------------------------------------------------------------


def test_mis_staff_reopen_needs_a_reason(subproject, staff_user):
    lifecycle._move(subproject, "terminated")
    client = Client()
    client.force_login(staff_user)
    url = f"/en/trackable-objects/response/{subproject.pk}/reopen/"
    detail = client.get(f"/en/trackable-objects/response/{subproject.pk}/")
    assert detail.status_code == 200 and "Terminé (résilié)" in detail.content.decode()
    client.post(url, {"note": ""})
    subproject.refresh_from_db()
    assert subproject.stage == "terminated"
    client.post(url, {"note": "Erreur de saisie"})
    subproject.refresh_from_db()
    assert subproject.stage == "works"


# --- coordinates: the communal supervisor confirms -------------------------------------------


def test_sc_confirms_coordinates_of_their_team_only(subproject, sc, other_sc, client_for):
    worksite = Worksite.objects.get(trackable_object_instance=subproject)
    capture = worksite.provisional_coordinates.get()
    assert client_for(other_sc).get("/api/v1/coordinates/pending/").json()["count"] == 0
    assert client_for(other_sc).post(f"/api/v1/coordinates/{capture.pk}/confirm/").status_code == 404
    assert client_for(sc).get("/api/v1/coordinates/pending/").json()["count"] == 1
    assert client_for(sc).post(f"/api/v1/coordinates/{capture.pk}/confirm/").status_code == 200
    worksite.refresh_from_db()
    assert worksite.location is not None and not worksite.is_provisional


# --- village zones ----------------------------------------------------------------------------


def test_import_village_zones_sets_zone_and_worksite_radius(tmp_path, village, worksite):
    sheet = tmp_path / "zones.csv"
    sheet.write_text("Village;Zone\nSéguéla;Urbaine\nNulle part;Rurale\n", encoding="utf-8")
    call_command("import_village_zones", str(sheet), "--update-worksites", stdout=open("/dev/null", "w"))
    village.refresh_from_db()
    worksite.refresh_from_db()
    assert village.zone == URBAN and worksite.tolerance_m == 50


def test_import_village_zones_dry_run_writes_nothing(tmp_path, village):
    sheet = tmp_path / "zones.csv"
    sheet.write_text("Village,Zone\nSeguela,rural\n", encoding="utf-8")
    call_command("import_village_zones", str(sheet), "--dry-run", stdout=open("/dev/null", "w"))
    village.refresh_from_db()
    assert village.zone == ""


# --- population by sex (COSO F2 2.3.7/2.3.8) ---------------------------------------------------------


def test_import_unit_population_sets_both_counts(tmp_path, village):
    sheet = tmp_path / "population.csv"
    sheet.write_text("Village;Hommes;Femmes\nSéguéla;1 204;1310\nNulle part;5;6\n", encoding="utf-8")
    out = tmp_path / "out.txt"
    call_command("import_unit_population", str(sheet), stdout=out.open("w"))
    village.refresh_from_db()
    assert (village.population_male, village.population_female) == (1204, 1310)
    assert "Not found (1)" in out.read_text()


def test_import_unit_population_empty_cell_keeps_value_and_bad_cell_is_listed(tmp_path, village):
    village.population_male, village.population_female = 10, 20
    village.save()
    sheet = tmp_path / "population.csv"
    sheet.write_text("Village,Hommes,Femmes\nSeguela,,25\nSeguela,-3,4\n", encoding="utf-8")
    out = tmp_path / "out.txt"
    call_command("import_unit_population", str(sheet), stdout=out.open("w"))
    village.refresh_from_db()
    assert (village.population_male, village.population_female) == (10, 25)
    assert "Not a whole number (1)" in out.read_text()


def test_import_unit_population_dry_run_writes_nothing(tmp_path, village):
    sheet = tmp_path / "population.csv"
    sheet.write_text("Village,Hommes,Femmes\nSeguela,7,8\n", encoding="utf-8")
    call_command("import_unit_population", str(sheet), "--dry-run", stdout=open("/dev/null", "w"))
    village.refresh_from_db()
    assert village.population_male is None and village.population_female is None


def test_sync_gives_unit_population(forms, agent, village, client_for):
    village.population_male, village.population_female = 300, 320
    village.save()
    units = {u["id"]: u for u in client_for(agent).get(SYNC).json()["administrative_units"]}
    assert (units[village.pk]["population_male"], units[village.pk]["population_female"]) == (300, 320)
    assert units[village.parent_id]["population_male"] is None


def test_mis_edit_form_saves_population(village, client):
    from django.contrib.auth import get_user_model
    from django.urls import reverse

    staff = get_user_model().objects.create_superuser(email="popadmin@example.org", password="x")
    client.force_login(staff)
    url = reverse("administrativelevels:administrative_unit_detail", args=[village.pk])
    response = client.post(url, {"action": "edit", "name": village.name, "zone": "",
                                 "population_male": "150", "population_female": "160"})
    assert response.status_code in (200, 302)
    village.refresh_from_db()
    assert (village.population_male, village.population_female) == (150, 160)
    page = client.get(url).content.decode()
    assert "Population hommes" in page and "Modifier le nom, la zone, la population" in page



# --- 1.17 ≥ 1.16 and the village zone (1.9) ---------------------------------------------------


def test_planned_end_must_not_be_before_start(forms, agent, village, client_for):
    early = identification(village, date_demarrage="2026-09-01", date_fin_prevue="2026-08-31")
    [result] = push(client_for, agent, new_record(forms, early))
    assert result["status"] == "invalid" and "date_fin_prevue" in result["errors"]
    same_day = identification(village, date_demarrage="2026-09-01", date_fin_prevue="2026-09-01")
    [ok] = push(client_for, agent, new_record(forms, same_day))
    assert ok["status"] == "created"


@pytest.mark.parametrize("name", ["entreprise", "montant", "date_demarrage", "date_fin_prevue"])
def test_contract_questions_apply_without_physical_site(forms, agent, village, client_for, name):
    # Brice, 5 Nov 2026: 1.16–1.19 are asked for sub-projects without a physical site too.
    answers = identification(village, site_physique=False)
    for photo in ("photo_initiale_1", "photo_initiale_2"):
        del answers[photo]
    del answers[name]
    [result] = push(client_for, agent, new_record(forms, answers))
    assert result["status"] == "invalid" and name in result["errors"], result


def test_end_date_rule_applies_without_physical_site(forms, agent, village, client_for):
    answers = identification(village, site_physique=False, date_demarrage="2026-09-01", date_fin_prevue="2026-08-31")
    [result] = push(client_for, agent, new_record(forms, answers))
    assert result["status"] == "invalid" and "date_fin_prevue" in result["errors"]


# --- 1.14–1.15 E&S screening (Brice, 5 Nov 2026) --------------------------------------------------


def test_es_category_is_asked_only_after_a_screening(forms, agent, village, client_for):
    no_category = identification(village)
    del no_category["categorie_es"]
    [result] = push(client_for, agent, new_record(forms, no_category))
    assert result["status"] == "invalid" and "categorie_es" in result["errors"]
    not_screened = identification(village, screening_es=False)
    del not_screened["categorie_es"]
    [ok] = push(client_for, agent, new_record(forms, not_screened))
    assert ok["status"] == "created", ok


@pytest.mark.parametrize("category", spec.ES_CATEGORIES)
def test_es_categories_from_the_spreadsheet(forms, agent, village, client_for, category):
    [ok] = push(client_for, agent, new_record(forms, identification(village, categorie_es=category)))
    assert ok["status"] == "created", ok


def test_es_screening_is_required(forms, agent, village, client_for):
    answers = identification(village)
    del answers["screening_es"], answers["categorie_es"]
    [result] = push(client_for, agent, new_record(forms, answers))
    assert result["status"] == "invalid" and "screening_es" in result["errors"]


def test_signage_accepts_not_applicable(subproject, forms, agent, client_for):
    [ok] = push(client_for, agent, new_response(forms["f2"], subproject.pk, inspection(signalisation="NA")))
    assert ok["status"] == "created", ok


def test_sync_gives_village_zone_and_radius(forms, agent, village, client_for):
    village.zone = URBAN
    village.save()
    units = {u["id"]: u for u in client_for(agent).get(SYNC).json()["administrative_units"]}
    assert units[village.pk]["zone"] == URBAN and units[village.pk]["radius_m"] == 50
    assert units[village.parent_id]["zone"] is None and units[village.parent_id]["radius_m"] is None


def test_identification_needs_a_village_not_a_region(forms, agent, region, commune, village, client_for):
    # Field test 15 Oct: a region was picked, so the site fell outside every supervisor's commune.
    for unit in (region, commune):
        [result] = push(client_for, agent, new_record(forms, identification(unit)))
        assert result["status"] == "invalid" and "village" in result["errors"], unit
    [ok] = push(client_for, agent, new_record(forms, identification(village)))
    assert ok["status"] == "created"


def test_correcting_the_village_moves_the_site(subproject, agent, other_commune, levels, client_for):
    # Field test 15 Oct: sites attached to the wrong place are fixed by editing form 1. Since
    # 29 Oct an agent only picks villages of their units, so this one covers both communes.
    from administrativelevels.models import AdministrativeUnit

    agent.administrative_units.add(agent.commune, other_commune)
    right = AdministrativeUnit.objects.create(name="Kpota", level=levels["village"], parent=other_commune, zone=URBAN)
    item = {"kind": "record", "op": "update", "id": subproject.pk, "base_version": subproject.version,
            "answers": identification(right)}
    [result] = push(client_for, agent, item)
    assert result["status"] == "updated", result
    site = Worksite.objects.get(trackable_object_instance=subproject)
    assert (site.village, site.commune) == (right, other_commune)
    assert site.tolerance_m == 50  # urban village, position not confirmed yet
    assert list(TrackableObjectInstance.objects.get(pk=subproject.pk).administrative_units.all()) == [right]


def test_identification_offers_only_villages_of_the_agents_area(forms, agent, other_commune, levels, client_for):
    # Field test 29 Oct: form 1 listed every unit of the country. An agent with only a commune
    # (no unit yet) gets that commune's villages.
    from administrativelevels.models import AdministrativeUnit

    elsewhere = AdministrativeUnit.objects.create(name="Kpota", level=levels["village"], parent=other_commune)
    [result] = push(client_for, agent, new_record(forms, identification(elsewhere)))
    assert result["status"] == "invalid" and "village" in result["errors"]

    sync = client_for(agent).get("/api/v1/forms/sync/").json()
    assert elsewhere.pk not in sync["my_unit_ids"]
    assert agent.commune_id in sync["my_unit_ids"]


def test_staff_without_units_can_still_set_any_village(forms, village, other_commune, levels):
    # The restriction is "my units"; MIS staff manage every record, so it is off for them.
    from administrativelevels.models import AdministrativeUnit
    from utils.json_form_parser import parse_custom_jsonschema

    elsewhere = AdministrativeUnit.objects.create(name="Kpota", level=levels["village"], parent=other_commune)
    form = parse_custom_jsonschema(forms["record"].jsonForm, administrative_level_ids=None)()
    assert set(form.fields["village"].queryset) >= {village, elsewhere}


# --- Brice, 5 Nov 2026: decimal rates, workers not more than the workers present ------------------


def test_execution_rates_accept_decimals(subproject, forms, agent, client_for):
    answers = inspection(taux_physique=42.5, taux_financier=37.25)
    [result] = push(client_for, agent, new_response(forms["f2"], subproject.pk, answers))
    assert result["status"] == "created", result
    saved = FollowUpEventResponse.objects.get(pk=result["id"]).jsonForm
    assert (float(saved["taux_physique"]), float(saved["taux_financier"])) == (42.5, 37.25)


def test_execution_rate_still_not_above_100(subproject, forms, agent, client_for):
    [result] = push(client_for, agent, new_response(forms["f2"], subproject.pk, inspection(taux_physique=100.5)))
    assert result["status"] == "invalid" and "taux_physique" in result["errors"]


@pytest.mark.parametrize("field", ["ouvriers_locaux", "ouvriers_femmes", "ouvriers_jeunes", "ouvriers_enfants"])
def test_workers_breakdown_cannot_exceed_workers_present(subproject, forms, agent, client_for, field):
    present = {"entreprise_presente": True, "conducteur_present": True, "ouvriers": 10, "ouvriers_locaux": 6,
               "ouvriers_femmes": 3, "ouvriers_jeunes": 4, "ouvriers_enfants": 0, "heures_respectees": "Oui",
               "epi": "Tous"}
    [result] = push(client_for, agent, new_response(forms["f2"], subproject.pk, inspection(**{**present, field: 11})))
    assert result["status"] == "invalid" and field in result["errors"], result
    [ok] = push(client_for, agent, new_response(forms["f2"], subproject.pk, inspection(**{**present, field: 10})))
    assert ok["status"] == "created", ok


# --- COSO workbook of 4 Dec 2026 -------------------------------------------------------------


def stored(result):
    return FollowUpEventResponse.objects.get(pk=result["id"]).jsonForm


def test_related_investments_follow_the_sub_sector(forms, agent, village, client_for):
    wrong = identification(village, investissements_connexes=["Abreuvoirs"])  # not for drinking water
    [result] = push(client_for, agent, new_record(forms, wrong))
    assert result["status"] == "invalid" and "investissements_connexes" in result["errors"]


def test_no_related_investment_is_exclusive(forms, agent, village, client_for):
    both = identification(village, investissements_connexes=[spec.NO_INVESTMENT, "Bornes-fontaines"])
    [result] = push(client_for, agent, new_record(forms, both))
    assert result["status"] == "invalid" and "investissements_connexes" in result["errors"]
    [ok] = push(client_for, agent, new_record(forms, identification(village, investissements_connexes=[spec.NO_INVESTMENT])))
    assert ok["status"] == "created"


def test_other_related_investment_must_be_described(forms, agent, village, client_for):
    other = identification(village, investissements_connexes=[spec.OTHER_INVESTMENT])
    [result] = push(client_for, agent, new_record(forms, other))
    assert result["status"] == "invalid" and "investissement_autre" in result["errors"]


def test_every_sub_sector_has_its_related_investments():
    assert set(spec.RELATED) == {s for subsectors in spec.SECTORS.values() for s in subsectors}
    assert all(code in spec.INVESTMENTS for codes in spec.RELATED.values() for code in codes)


def test_reservations_at_completion_are_asked_until_all_lifted(subproject, forms, agent, client_for):
    constat = inspection(phase=spec.COMPLETION, constat_date="2026-10-01", reserves_emises=True,
                         reserves="Peinture", delai_reserves=30, audit_social=False)
    answer(client_for, agent, forms["f2"], subproject, constat)
    [result] = push(client_for, agent, new_response(forms["f2"], subproject.pk, inspection()))
    assert result["status"] == "invalid" and "reserves_levees" in result["errors"]
    answer(client_for, agent, forms["f2"], subproject, inspection(reserves_levees="En partie"))
    answer(client_for, agent, forms["f2"], subproject, inspection(reserves_levees="Toutes"))
    later = answer(client_for, agent, forms["f2"], subproject, inspection(reserves_levees="Aucune"))
    assert "reserves_levees" not in stored(later)  # no longer asked


def test_beneficiaries_come_from_the_village_population(subproject, forms, agent, client_for, village):
    village.population_male, village.population_female = 410, 455
    village.save()
    result = answer(client_for, agent, forms["f2"], subproject,
                    completed(beneficiaires_hommes=1, beneficiaires_femmes=1))
    answers = stored(result)
    assert (answers["beneficiaires_hommes"], answers["beneficiaires_femmes"]) == (410, 455)


def test_beneficiaries_typed_for_a_gie(forms, agent, village, client_for):
    village.population_male, village.population_female = 410, 455
    village.save()
    [rec] = push(client_for, agent, new_record(forms, identification(village, sous_composante=spec.GIE)))
    record = TrackableObjectInstance.objects.get(pk=rec["id"])
    result = answer(client_for, agent, forms["f2"], record, completed(beneficiaires_hommes=12, beneficiaires_femmes=20))
    assert (stored(result)["beneficiaires_hommes"], stored(result)["beneficiaires_femmes"]) == (12, 20)


def test_beneficiaries_typed_when_the_village_has_no_population(subproject, forms, agent, client_for):
    result = answer(client_for, agent, forms["f2"], subproject, completed(beneficiaires_hommes=7, beneficiaires_femmes=9))
    assert stored(result)["beneficiaires_hommes"] == 7


def test_beneficiaries_total_must_be_above_zero(subproject, forms, agent, client_for):
    zero = completed(beneficiaires_hommes=0, beneficiaires_femmes=0)
    [result] = push(client_for, agent, new_response(forms["f2"], subproject.pk, zero))
    assert result["status"] == "invalid" and "beneficiaires_femmes" in result["errors"]


def test_infrastructures_count_only_for_a_physical_site(forms, agent, village, client_for):
    [rec] = push(client_for, agent, new_record(forms, identification(village, site_physique=False)))
    record = TrackableObjectInstance.objects.get(pk=rec["id"])
    no_count = completed()
    del no_count["infrastructures"]
    result = answer(client_for, agent, forms["f2"], record, no_count)
    assert "infrastructures" not in stored(result)


def test_lower_rate_than_last_visit_needs_a_reason(subproject, forms, agent, client_for):
    answer(client_for, agent, forms["f2"], subproject, inspection(taux_physique=40, taux_financier=30))
    lower = inspection(taux_physique=35, taux_financier=30)
    [result] = push(client_for, agent, new_response(forms["f2"], subproject.pk, lower))
    assert result["status"] == "invalid" and "baisse_raison" in result["errors"]
    answer(client_for, agent, forms["f2"], subproject, {**lower, "baisse_raison": "Erreur de saisie corrigée"})
    same = answer(client_for, agent, forms["f2"], subproject, inspection(taux_physique=35, taux_financier=30))
    assert "baisse_raison" not in stored(same)


def test_guarantee_retention_is_asked_once(subproject, forms, agent, client_for):
    answer(client_for, agent, forms["f2"], subproject, completed())
    again = answer(client_for, agent, forms["f2"], subproject, completed(retenue_garantie="Non"))
    assert "retenue_garantie" not in stored(again) and "retenue_taux" not in stored(again)


def test_guarantee_retention_rate_at_most_ten(subproject, forms, agent, client_for):
    [result] = push(client_for, agent, new_response(forms["f2"], subproject.pk, completed(retenue_taux=12)))
    assert result["status"] == "invalid" and "retenue_taux" in result["errors"]


def test_social_audit_carried_to_handover_and_post_handover(subproject, forms, agent, client_for):
    answer(client_for, agent, forms["f2"], subproject, completed(audit_social=False))
    no_audit = handover(spec.PRONOUNCED)
    del no_audit["audit_social"], no_audit["audit_date"]
    [result] = push(client_for, agent, new_response(forms["f3"], subproject.pk, no_audit))
    assert result["status"] == "invalid" and "audit_social" in result["errors"]
    answer(client_for, agent, forms["f3"], subproject, {**no_audit, "audit_social": False})
    [result] = push(client_for, agent, new_response(forms["f4"], subproject.pk, post_handover()))
    assert result["status"] == "invalid" and "audit_social" in result["errors"]
    answer(client_for, agent, forms["f4"], subproject, {**post_handover(), "audit_social": True, "audit_date": "2026-11-02"})
    later = answer(client_for, agent, forms["f4"], subproject, post_handover())
    assert "audit_social" not in stored(later)


def test_social_audit_done_at_completion_is_not_asked_again(subproject, forms, agent, client_for):
    answer(client_for, agent, forms["f2"], subproject, completed(audit_social=True, audit_date="2026-10-01"))
    result = answer(client_for, agent, forms["f3"], subproject, handover(spec.PRONOUNCED))
    assert "audit_social" not in stored(result)


@pytest.mark.parametrize("history, status", [
    ([], "Aucune réserve"),
    ([{"reserves_emises": False}], "Aucune réserve"),
    ([{"reserves_emises": True}], "Non levées"),
    ([{"reserves_emises": True}, {"reserves_levees": "En partie"}], "En partie levées"),
    ([{"reserves_emises": True}, {"reserves_levees": "Toutes"}], "Toutes levées"),
])
def test_handover_shows_the_reservations_status(subproject, forms, agent, client_for, history, status):
    for earlier in history:
        FollowUpEventResponse.objects.create(follow_up_event=forms["f2"], trackable_object_instance=subproject,
                                             created_by=agent, jsonForm=earlier)
    lifecycle._move(subproject, "acceptance")
    result = answer(client_for, agent, forms["f3"], subproject, handover(spec.PRONOUNCED, statut_reserves="Toutes levées"))
    assert stored(result)["statut_reserves"] == status


def test_final_acceptance_after_provisional_and_asked_until_yes(subproject, forms, agent, client_for):
    lifecycle._move(subproject, "acceptance")
    answer(client_for, agent, forms["f3"], subproject, handover(spec.PRONOUNCED, date_reception="2026-10-01"))
    too_early = {**post_handover(), "reception_definitive": True, "date_reception_definitive": "2026-09-01",
                 "garantie_levee": False}
    [result] = push(client_for, agent, new_response(forms["f4"], subproject.pk, too_early))
    assert result["status"] == "invalid" and "date_reception_definitive" in result["errors"]
    answer(client_for, agent, forms["f4"], subproject, {**too_early, "date_reception_definitive": "2026-11-01"})
    # Final acceptance given: 4.2.1 is no longer asked, the guarantee is until it is released.
    [result] = push(client_for, agent, new_response(forms["f4"], subproject.pk, post_handover()))
    assert result["status"] == "invalid" and set(result["errors"]) == {"garantie_levee"}
    answer(client_for, agent, forms["f4"], subproject, {**post_handover(), "garantie_levee": True})
    done = post_handover()
    del done["reception_definitive"]
    last = answer(client_for, agent, forms["f4"], subproject, done)
    assert not {"reception_definitive", "garantie_levee"} & set(stored(last))


def test_correcting_an_answer_looks_only_at_earlier_visits(subproject, forms, agent, client_for):
    first = answer(client_for, agent, forms["f2"], subproject, inspection(taux_physique=40))
    answer(client_for, agent, forms["f2"], subproject, inspection(taux_physique=60))
    item = {"kind": "response", "op": "update", "id": first["id"], "base_version": first["version"],
            "answers": inspection(taux_physique=45)}
    [result] = push(client_for, agent, item)
    assert result["status"] == "updated"  # 45 < 60 came later: no reason asked
