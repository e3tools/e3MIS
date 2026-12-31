"""Brice, 26 Dec 2026: on the demo every form table answered "Server Error (500)" once a row had a
photo. The demo keeps files in a private store, which has no public address; the pages asked it for
one. File answers are now linked to a view of the MIS that checks access and streams the file."""
import pytest
from django.core.files.base import ContentFile
from django.urls import reverse

from subprojects.models import Attachment

from .test_datahub import elsewhere, forms, here, staff, web  # noqa: F401 - fixtures

pytestmark = pytest.mark.django_db

JPEG = b"\xff\xd8\xff\xe0 a photo of the site \xff\xd9"

F2_WITH_PHOTO = {"form": [{
    "page": {"type": "object", "properties": {"taux": {"type": "number"}, "photo": {"type": "file"}},
             "required": ["taux"]},
    "options": {"fields": {"taux": {"label": "Taux d'exécution", "order": 1}, "photo": {"label": "Photo", "order": 2}}},
}]}


@pytest.fixture
def private_store(monkeypatch, settings, tmp_path):
    """Files kept where no public address exists, like the demo's private blob store."""
    settings.MEDIA_ROOT = str(tmp_path)

    def no_address(name):
        raise NotImplementedError("private store")

    # Only the store of the form files: the pages' own static files keep their addresses.
    monkeypatch.setattr(Attachment._meta.get_field("file").storage, "url", no_address, raising=False)


@pytest.fixture
def photo(forms, here, private_store):
    _subproject, inspection = forms
    inspection.jsonForm = F2_WITH_PHOTO
    inspection.save()
    response = here["response"]
    response.jsonForm = {"taux": 40, "photo": "Attachment"}
    response.save()
    attachment = Attachment(follow_up_event_response=response, field_name="photo")
    attachment.file.save("chantier.jpg", ContentFile(JPEG), save=True)
    return attachment


def test_form_table_with_a_photo_opens_on_a_private_store(staff, forms, photo):
    _subproject, inspection = forms
    address = reverse("trackableobjects:attachment_file", kwargs={"pk": photo.pk})
    page = web(staff).get(reverse("datahub:table", kwargs={"slug": f"response-{inspection.pk}"}))
    assert page.status_code == 200
    assert address in page.content.decode()
    download = web(staff).get(reverse("datahub:table_export", kwargs={"slug": f"response-{inspection.pk}", "fmt": "csv"}))
    assert download.status_code == 200
    assert address in download.content.decode("utf-8-sig")


def test_form_page_with_a_photo_opens_on_a_private_store(staff, here, photo):
    page = web(staff).get(reverse("trackableobjects:follow_up_event_response_detail", kwargs={"pk": here["response"].pk}))
    assert page.status_code == 200


def test_the_file_is_served_to_those_who_may_see_its_form(staff, regional, ft, elsewhere, photo):
    address = reverse("trackableobjects:attachment_file", kwargs={"pk": photo.pk})
    answer = web(staff).get(address)
    assert answer.status_code == 200
    assert answer["Content-Type"] == "image/jpeg"
    assert b"".join(answer.streaming_content) == JPEG
    # The departmental level of the form's département sees it; a field facilitator does not.
    assert web(regional).get(address).status_code == 200
    assert web(ft).get(address).status_code == 403


def test_the_file_of_another_departement_is_not_served(regional, forms, elsewhere, private_store):
    attachment = Attachment(follow_up_event_response=elsewhere["response"], field_name="photo")
    attachment.file.save("ailleurs.jpg", ContentFile(JPEG), save=True)
    address = reverse("trackableobjects:attachment_file", kwargs={"pk": attachment.pk})
    assert web(regional).get(address).status_code == 404
