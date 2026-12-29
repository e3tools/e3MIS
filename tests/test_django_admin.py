"""The Django admin pages used to give someone access and an API token."""
import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from administrativelevels.models import AdministrativeLevel, AdministrativeUnit
from api.models import ApiToken
from authorization.models import CustomUser

pytestmark = pytest.mark.django_db


@pytest.fixture
def superuser():
    return CustomUser.objects.create_superuser("root@example.org", "x")


@pytest.fixture
def units():
    level = AdministrativeLevel.objects.create(name="Test level", order=901)
    return AdministrativeUnit.objects.bulk_create(
        [AdministrativeUnit(name=f"Unit {i}", level=level) for i in range(300)]
    )


def test_user_page_does_not_load_every_unit(client, superuser, units, django_assert_max_num_queries):
    user = CustomUser.objects.create_user("someone@example.org", "x")
    user.administrative_units.add(units[0])
    client.force_login(superuser)
    with django_assert_max_num_queries(40):
        response = client.get(reverse("admin:authorization_customuser_change", args=[user.pk]))
    assert response.status_code == 200
    page = response.content.decode()
    assert "Unit 0 (Test level)" in page
    assert "Unit 299 (Test level)" not in page


def test_user_page_gives_admin_access_and_keeps_units(client, superuser, units):
    user = CustomUser.objects.create_user("someone@example.org", "x")
    client.force_login(superuser)
    response = client.post(reverse("admin:authorization_customuser_change", args=[user.pk]), {
        "email": user.email, "full_name": "Someone", "is_active": "on", "is_staff": "on",
        "device_class": "personal", "onboarded_on": "2026-12-01", "preferred_language": "fr",
        "administrative_units": [units[0].pk, units[5].pk],
    })
    assert response.status_code == 302, response.context["adminform"].form.errors
    user.refresh_from_db()
    assert user.is_staff
    assert set(user.administrative_units.values_list("pk", flat=True)) == {units[0].pk, units[5].pk}


def test_unit_search_and_pages(client, superuser, units):
    client.force_login(superuser)
    found = client.get(reverse("admin:autocomplete"), {
        "app_label": "authorization", "model_name": "customuser", "field_name": "administrative_units",
        "term": "Unit 299",
    }).json()["results"]
    assert [r["text"] for r in found] == ["Unit 299 (Test level)"]
    assert client.get(reverse("admin:administrativelevels_administrativeunit_changelist")).status_code == 200
    assert client.get(
        reverse("admin:administrativelevels_administrativeunit_change", args=[units[0].pk])
    ).status_code == 200


def test_staff_with_token_permissions_creates_a_token(client):
    user = CustomUser.objects.create_user("reporting@example.org", "x", is_staff=True)
    user.user_permissions.set(
        Permission.objects.filter(content_type__app_label="api", codename__in=["add_apitoken", "view_apitoken"])
    )
    client.force_login(user)
    response = client.post(reverse("admin:api_apitoken_add"), {
        "user": user.pk, "name": "Power BI", "prefix": "MIS", "scopes": "[]", "expires_at": "", "revoked_at": "",
        "ttl_hours": "8760", "auto_generate_secret": "on",
    }, follow=True)
    token = ApiToken.objects.get(user=user)
    assert token.expires_at
    raw = f"MIS-{token.public_id}."
    shown = [str(m) for m in response.context["messages"] if raw in str(m)]
    assert shown, "the token must be shown once"
    # Nothing else of the admin is open to this account.
    assert client.get(reverse("admin:authorization_customuser_changelist")).status_code == 403
    secret = shown[0].split("again: ")[1]
    client.logout()
    data = client.get(reverse("api_data_tables"), headers={"authorization": f"Bearer {secret}"})
    assert data.status_code == 200
