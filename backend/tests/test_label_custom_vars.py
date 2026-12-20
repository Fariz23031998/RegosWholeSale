import json
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from app.core.exceptions import AppError
from app.services import label_custom_vars
from app.services.label_render import label_data_from_product, label_fields_from_product
from app.services.print_gateway import StationConn, gateway
from app.services.regos_products.helpers.map_product.map_product import map_product
from helpers import register_owner


class FakeSocket:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send_text(self, message: str) -> None:
        self.sent.append(message)


@pytest.fixture(autouse=True)
def reset_gateway():
    gateway.reset()
    yield
    gateway.reset()


def _regos_row(item_id: int = 101, name: str = "Milk") -> dict:
    return {
        "item": {
            "id": item_id,
            "name": name,
            "fullname": f"{name} 3.2% 1L",
            "description": "Fresh <whole> milk",
            "articul": f"ART-{item_id}",
            "code": str(item_id),
            "base_barcode": "4006381333931",
            "unit": {"id": 1, "name": "pcs", "type": "pcs"},
            "group": {"name": "Dairy"},
            "brand": {"id": 5, "name": "Acme"},
            "color": {"id": 6, "name": "White"},
            "size": {"id": 7, "name": "1L"},
            "producer": {"id": 8, "name": "Acme Dairy LLC"},
            "country": {"id": 9, "name": "Uzbekistan"},
            "department": {"id": 10, "name": "Food"},
            "vat": {"id": 11, "name": "VAT 12%", "value": 12},
        },
        "quantity": {"allowed": 3},
        "price": 12000,
    }


def _vars(*pairs: tuple[str, str]) -> list[dict]:
    return label_custom_vars.normalize_custom_variables(
        [{"name": name, "code": code} for name, code in pairs]
    )


def test_map_product_and_label_fields_include_extra_fields() -> None:
    product = map_product(_regos_row())
    fields = label_fields_from_product(product, "UZS", include_barcode_src=False, include_qr_src=False)
    assert fields["brand"] == "Acme"
    assert fields["color"] == "White"
    assert fields["country"] == "Uzbekistan"
    assert fields["department"] == "Food"
    assert fields["description"] == "Fresh <whole> milk"
    assert fields["fullname"] == "Milk 3.2% 1L"
    assert fields["producer"] == "Acme Dairy LLC"
    assert fields["size"] == "1L"
    assert fields["unit"] == "pcs"
    assert fields["vat"] == "VAT 12%"
    assert fields["vat_value"] == "12"

    escaped = label_data_from_product(product, "UZS", include_barcode_src=False, include_qr_src=False)
    assert escaped["description"] == "Fresh &lt;whole&gt; milk"


def test_map_product_tolerates_missing_references() -> None:
    row = _regos_row()
    for key in ("brand", "color", "size", "producer", "country", "department", "vat"):
        row["item"].pop(key)
    product = map_product(row)
    fields = label_fields_from_product(product, "UZS", include_barcode_src=False, include_qr_src=False)
    assert fields["brand"] == ""
    assert fields["vat"] == ""
    assert fields["vat_value"] == ""


def test_custom_variables_run_in_order_and_see_earlier_values() -> None:
    variables = _vars(
        ("brand_size", "return [item.brand, item.size].filter(Boolean).join(' / ');"),
        ("shout", "return item.brand_size.toUpperCase();"),
        ("double_price", "return Number(item.price) * 2;"),
        ("nothing", "return null;"),
    )
    values = label_custom_vars.evaluate_rows(
        variables,
        [{"brand": "Acme", "size": "XL", "price": "100"}, {"brand": "", "size": "S", "price": "5"}],
    )
    assert values == [
        {"brand_size": "Acme / XL", "shout": "ACME / XL", "double_price": "200", "nothing": ""},
        {"brand_size": "S", "shout": "S", "double_price": "10", "nothing": ""},
    ]


def test_failing_custom_variables_yield_empty_string() -> None:
    variables = _vars(
        ("boom", "throw new Error('nope');"),
        ("spin", "while (true) {}"),
        ("after", "return item.boom === '' && item.spin === '' ? 'ok' : 'bad';"),
    )
    values = label_custom_vars.evaluate_rows(variables, [{"name": "A"}])
    assert values == [{"boom": "", "spin": "", "after": "ok"}]

    results = label_custom_vars.test_variables(variables, {"name": "A"})
    assert results[0].error and "nope" in results[0].error
    assert results[1].error
    assert results[2].error is None


def test_custom_variables_are_sandboxed() -> None:
    variables = _vars(
        ("globals", "return [typeof require, typeof fetch, typeof process, typeof XMLHttpRequest].join(',');"),
        ("mutate", "item.name = 'changed'; return 'x';"),
        ("seen", "return item.name;"),
    )
    values = label_custom_vars.evaluate_rows(variables, [{"name": "A"}])
    assert values[0]["globals"] == "undefined,undefined,undefined,undefined"
    assert values[0]["seen"] == "A"


def test_validate_custom_variables() -> None:
    assert label_custom_vars.validate_custom_variables(
        [{"name": "ok_1", "code": "return 1;", "enabled": False}]
    )[0]["enabled"] is False
    for bad in (
        [{"name": "Bad-Name", "code": "return 1;"}],
        [{"name": "1abc", "code": "return 1;"}],
        [{"name": "brand", "code": "return 1;"}],
        [{"name": "a", "code": "return 1;"}, {"name": "a", "code": "return 2;"}],
        [{"name": "a", "code": "   "}],
        [{"name": "a", "code": "return (;"}],
        [{"name": "a", "code": "x" * (label_custom_vars.MAX_CODE_BYTES + 1)}],
    ):
        with pytest.raises(AppError):
            label_custom_vars.validate_custom_variables(bad)


def test_references_price_log_ignores_disabled() -> None:
    assert label_custom_vars.references_price_log(_vars(("p", "return item.old_price;")))
    assert not label_custom_vars.references_price_log(_vars(("p", "return item.price;")))
    disabled = [{"id": "1", "name": "p", "code": "return item.current_price;", "enabled": False}]
    assert not label_custom_vars.references_price_log(disabled)


async def _owner_with_defaults(client: AsyncClient, email: str) -> tuple[dict, int]:
    reg = await register_owner(client, email=email, company_name=email.split("@")[0])
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    saved = await client.patch(
        "/api/v1/company/settings",
        headers=headers,
        json={
            "settings": {
                "regos_defaults": {
                    "warehouse": {"id": 11, "name": "Main"},
                    "price_type": {"id": 22, "name": "Retail"},
                    "currency": {"id": 1, "name": "Sum", "code_chr": "UZS"},
                }
            }
        },
    )
    assert saved.status_code == 200
    return headers, reg.json()["user"]["company_id"]


@pytest.mark.asyncio
async def test_custom_variables_api_save_sample_and_test(client: AsyncClient) -> None:
    headers, _company_id = await _owner_with_defaults(client, "label-vars@test.com")

    rejected = await client.patch(
        "/api/v1/company/settings/label-custom-variables",
        headers=headers,
        json={"custom_variables": [{"name": "price", "code": "return 1;"}]},
    )
    assert rejected.status_code == 400
    assert rejected.json()["code"] == "INVALID_LABEL_CUSTOM_VARIABLE"

    saved = await client.patch(
        "/api/v1/company/settings/label-custom-variables",
        headers=headers,
        json={
            "custom_variables": [
                {"name": "brand_size", "code": "return item.brand + ' ' + item.size;"},
                {"name": "tag", "code": "return '<b>' + item.brand_size + '</b>';"},
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    stored = saved.json()["settings"]["custom_variables"]
    assert [item["name"] for item in stored] == ["brand_size", "tag"]
    assert all(item["id"] for item in stored)

    loaded = await client.get("/api/v1/company/settings/label-templates", headers=headers)
    assert [item["name"] for item in loaded.json()["settings"]["custom_variables"]] == [
        "brand_size",
        "tag",
    ]

    sample = await client.post("/api/v1/labels/sample-row", headers=headers)
    assert sample.status_code == 200
    assert sample.json()["row"]["brand_size"] == "Acme XL"
    assert sample.json()["row"]["tag"] == "<b>Acme XL</b>"

    preview = await client.post(
        "/api/v1/labels/preview",
        headers=headers,
        json={"html": "<body><i>{{ tag }}</i></body>"},
    )
    assert preview.status_code == 200
    assert "<i>&lt;b&gt;Acme XL&lt;/b&gt;</i>" in preview.json()["html"]

    tested = await client.post(
        "/api/v1/labels/custom-variables/test",
        headers=headers,
        json={"custom_variables": [{"name": "bad", "code": "throw new Error('x1');"}]},
    )
    assert tested.status_code == 200
    result = tested.json()["results"][0]
    assert result["name"] == "bad"
    assert result["value"] == ""
    assert "x1" in result["error"]


@pytest.mark.asyncio
async def test_label_rows_and_print_jobs_carry_custom_variables(client: AsyncClient) -> None:
    headers, company_id = await _owner_with_defaults(client, "label-vars-print@test.com")
    saved = await client.patch(
        "/api/v1/company/settings/label-custom-variables",
        headers=headers,
        json={"custom_variables": [{"name": "line", "code": "return item.brand + ' ' + item.color;"}]},
    )
    assert saved.status_code == 200

    socket = FakeSocket()
    await gateway.register(
        StationConn(
            company_id=company_id,
            station_id="pc-1",
            station_name="PC",
            location_id=None,
            printers=[{"name": "Labels", "kind": "label", "enabled": True}],
            websocket=socket,
        )
    )
    products_regos = AsyncMock(return_value={"ok": True, "result": [_regos_row()]})
    with patch("app.services.regos_products.regos_async_api_request_for_company", products_regos):
        rows = await client.post(
            "/api/v1/labels/rows",
            headers=headers,
            json={"product_ids": [101], "warehouse_id": 11, "price_type_id": 22},
        )
        printed = await client.post(
            "/api/v1/labels/print",
            headers=headers,
            json={"product_ids": [101], "copies": 2, "warehouse_id": 11, "price_type_id": 22},
        )

    assert rows.status_code == 200, rows.text
    row = rows.json()["rows"][0]
    assert row["line"] == "Acme White"
    assert row["vat"] == "VAT 12%"
    assert printed.status_code == 200, printed.text
    job = json.loads(socket.sent[0])["job"]
    assert job["data"]["line"] == "Acme White"
    assert job["data"]["brand"] == "Acme"
    assert job["data"]["fullname"] == "Milk 3.2% 1L"


@pytest.mark.asyncio
async def test_bartender_jobs_carry_custom_variables(client: AsyncClient) -> None:
    import app.database as database_module
    from app.services import label_templates as label_templates_service

    headers, company_id = await _owner_with_defaults(client, "label-vars-bt@test.com")
    saved = await client.patch(
        "/api/v1/company/settings/label-custom-variables",
        headers=headers,
        json={"custom_variables": [{"name": "made_in", "code": "return 'Made in ' + item.country;"}]},
    )
    assert saved.status_code == 200
    async with database_module.async_session_factory() as session:
        await label_templates_service.apply_station_engine(
            session,
            company_id,
            station_id="bt-pc",
            engine="bartender",
            version="11.3",
            documents=[{"name": "PriceTag.btw", "data_sources": ["name", "made_in"]}],
        )
        await session.commit()

    socket = FakeSocket()
    await gateway.register(
        StationConn(
            company_id=company_id,
            station_id="bt-pc",
            station_name="BT",
            location_id=None,
            printers=[{"name": "Labels", "kind": "label", "enabled": True}],
            websocket=socket,
            engine="bartender",
            bartender_version="11.3",
            bartender_documents=[{"name": "PriceTag.btw", "data_sources": ["name", "made_in"]}],
        )
    )
    products_regos = AsyncMock(return_value={"ok": True, "result": [_regos_row()]})
    with patch("app.services.regos_products.regos_async_api_request_for_company", products_regos):
        printed = await client.post(
            "/api/v1/labels/print",
            headers=headers,
            json={"product_ids": [101], "copies": 1, "warehouse_id": 11, "price_type_id": 22},
        )
    assert printed.status_code == 200, printed.text
    job = json.loads(socket.sent[0])["job"]
    assert job["engine"] == "bartender"
    assert job["document"] == "PriceTag.btw"
    assert job["data"]["made_in"] == "Made in Uzbekistan"
