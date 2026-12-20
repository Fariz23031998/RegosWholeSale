from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from helpers import register_owner

FULL_DEFAULTS = {
    "warehouse": {"id": 1, "name": "Main"},
    "price_type": {"id": 2, "name": "Retail"},
    "partner": {"id": 3, "name": "Walk-in"},
    "currency": {"id": 4, "name": "UZS"},
    "firm": {"id": 5, "name": "Firm"},
    "payment_category": {"id": 6, "name": "Cash"},
    "attached_user": {"id": 7, "name": "Cashier"},
    "zero_quantity": False,
    "zero_price": False,
}


@patch("app.services.regos_defaults.regos_async_api_request_for_company", new_callable=AsyncMock)
@pytest.mark.asyncio
async def test_user_regos_defaults_fallback_to_company(
    mock_regos: AsyncMock, client: AsyncClient
) -> None:
    mock_regos.side_effect = [
        {"result": [{"id": 1, "name": "Main", "firm": {"id": 5, "name": "Firm"}}]},
        {"result": [{"id": 2, "name": "Retail", "currency": {"id": 4, "name": "UZS"}}]},
        {"result": [{"id": 10, "name": "Alt WH", "firm": {"id": 50, "name": "Alt Firm"}}]},
        {"result": [{"id": 20, "name": "Alt PT", "currency": {"id": 40, "name": "USD"}}]},
        {"result": [{"id": 10, "name": "Alt WH", "firm": {"id": 50, "name": "Alt Firm"}}]},
        {"result": [{"id": 20, "name": "Alt PT", "currency": {"id": 40, "name": "USD"}}]},
        {"result": [{"id": 1, "name": "Main", "firm": {"id": 5, "name": "Firm"}}]},
        {"result": [{"id": 2, "name": "Retail", "currency": {"id": 4, "name": "UZS"}}]},
    ]

    reg = await register_owner(client, email="user-regos@test.com", company_name="User Regos Co")
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    owner_id = reg.json()["user"]["id"]

    await client.patch(
        "/api/v1/company/settings",
        headers=headers,
        json={"settings": {"regos_defaults": FULL_DEFAULTS}},
    )

    initial = await client.get(f"/api/v1/users/{owner_id}/settings/regos-defaults", headers=headers)
    assert initial.status_code == 200
    assert initial.json()["defaults"]["warehouse"]["id"] == 1
    assert initial.json()["defaults"]["partner"]["id"] == 3

    patched = await client.patch(
        f"/api/v1/users/{owner_id}/settings/regos-defaults",
        headers=headers,
        json={"warehouse_id": 10, "price_type_id": 20},
    )
    assert patched.status_code == 200
    assert patched.json()["defaults"]["warehouse"]["id"] == 10
    assert patched.json()["defaults"]["price_type"]["id"] == 20
    assert patched.json()["defaults"]["partner"]["id"] == 3

    cleared = await client.delete(
        f"/api/v1/users/{owner_id}/settings/regos-defaults", headers=headers
    )
    assert cleared.status_code == 200
    assert cleared.json()["defaults"]["warehouse"]["id"] == 1
    assert cleared.json()["defaults"]["price_type"]["id"] == 2


async def _employee_headers(
    client: AsyncClient, owner_headers: dict, *, login: str, permission_codes: list[str]
) -> dict:
    created = await client.post(
        "/api/v1/users",
        headers=owner_headers,
        json={
            "login": login,
            "password": "employee123",
            "display_name": "Employee",
            "role": "employee",
            "permission_rules": [{"code": code, "effect": "allow"} for code in permission_codes],
        },
    )
    assert created.status_code in (200, 201)
    emp_login = await client.post(
        "/api/v1/auth/login",
        json={"login": login, "password": "employee123"},
    )
    return {"Authorization": f"Bearer {emp_login.json()['access_token']}"}


@patch("app.services.regos_defaults.regos_async_api_request_for_company", new_callable=AsyncMock)
@pytest.mark.asyncio
async def test_my_regos_defaults_catalog_filters_require_dedicated_permissions(
    mock_regos: AsyncMock, client: AsyncClient
) -> None:
    mock_regos.return_value = {"result": []}

    reg = await register_owner(
        client, email="catalog-filter-perms@test.com", company_name="Catalog Filter Co"
    )
    owner_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    emp_headers = await _employee_headers(
        client,
        owner_headers,
        login="catalog-filter-qty",
        permission_codes=["pos.toggle_zero_quantity"],
    )

    allowed = await client.patch(
        "/api/v1/me/settings/regos-defaults",
        headers=emp_headers,
        json={"zero_quantity": True},
    )
    assert allowed.status_code == 200
    assert allowed.json()["defaults"]["zero_quantity"] is True

    denied = await client.patch(
        "/api/v1/me/settings/regos-defaults",
        headers=emp_headers,
        json={"zero_price": True},
    )
    assert denied.status_code == 403

    owner_patch = await client.patch(
        "/api/v1/me/settings/regos-defaults",
        headers=owner_headers,
        json={"zero_quantity": True, "zero_price": True},
    )
    assert owner_patch.status_code == 200
