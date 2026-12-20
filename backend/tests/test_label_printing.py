import json
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from starlette.testclient import TestClient

from app.core.exceptions import AppError
from app.main import app
from app.services.label_render import (
    label_data_from_product,
    label_fields_from_product,
    render_labels_document,
    render_placeholders,
    sanitize_label_image_src,
)
from app.services.label_templates import (
    _normalize_html,
    _normalize_logos,
    _normalize_paper,
    _normalize_print_settings,
    protocol_templates,
)
from app.services.regos_prices.fetch_item_price_log.fetch_item_price_log import select_recent_prices
from app.models.print_job import PRINT_JOB_DEAD, PRINT_JOB_FAILED, PRINT_JOB_SENT, PrintJob
from app.services.print_gateway import MAX_ATTEMPTS, StationConn, build_print_job, gateway
from app.services.user_label_print import _effective_settings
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


@pytest.fixture
def gateway_db(session_factory, monkeypatch):
    import app.database as database_module

    monkeypatch.setattr(database_module, "async_session_factory", session_factory)
    return session_factory


async def _enqueue(session_factory, **kwargs):
    async with session_factory() as session:
        return await gateway.enqueue(session, **kwargs)


async def _job_row(session_factory, job_id: str) -> PrintJob | None:
    async with session_factory() as session:
        return await session.get(PrintJob, job_id)


def _station(company_id: int, station_id: str, printers: list[dict], socket=None) -> StationConn:
    return StationConn(
        company_id=company_id,
        station_id=station_id,
        station_name=station_id,
        location_id=None,
        printers=printers,
        websocket=socket or FakeSocket(),
    )


def test_label_html_rejects_script() -> None:
    with pytest.raises(AppError):
        _normalize_html("<div onclick=\"alert(1)\">{{ name }}</div>")


def test_label_render_escapes_text_and_embeds_barcode() -> None:
    data = label_data_from_product(
        {
            "name": "Milk <1L>",
            "price": 12,
            "barcode": "4006381333931",
            "code": "1001",
            "articul": "ART",
            "sku": "ART",
            "category": "Dairy",
            "unit_name": "pcs",
            "image": "https://cdn.example.test/milk.png",
        },
        "UZS",
    )
    assert "Milk &lt;1L&gt;" == data["name"]
    assert data["current_price"] == ""
    assert data["old_price"] == ""
    assert data["image_src"] == "https://cdn.example.test/milk.png"
    priced = label_data_from_product(
        {"name": "Milk", "price": 12, "barcode": "4006381333931"},
        "UZS",
        (12000, 15000.5),
    )
    assert priced["price"] == "12"
    assert priced["current_price"] == "12000"
    assert priced["old_price"] == "15000.50"
    assert data["barcode_src"].startswith("data:image/png;base64,")
    assert data["qr_src"].startswith("data:image/png;base64,")
    html = render_placeholders(
        '<div>{{ name }}</div><img src="{{ barcode_src }}" /><img src="{{ image_src }}" />',
        data,
    )
    assert "<div>Milk &lt;1L&gt;</div>" in html
    assert "data:image/png;base64," in html
    assert 'src="https://cdn.example.test/milk.png"' in html
    document = render_labels_document(
        {"paper": {"width_mm": 58, "height_mm": 40}, "html": "<body><div>{{ name }}</div></body>"},
        [data],
    )
    assert "size: 58.0mm 40.0mm" in document or "size: 58mm 40mm" in document
    assert "Milk &lt;1L&gt;" in document
    styled = render_labels_document(
        {
            "paper": {"width_mm": 58, "height_mm": 40},
            "html": "<body><div class=\"name\">{{ name }}</div></body>",
            "css": ".name { color: red; }",
        },
        [data],
    )
    assert ".name { color: red; }" in styled


def test_label_image_src_sanitization() -> None:
    assert sanitize_label_image_src("https://cdn.example.test/a.png") == "https://cdn.example.test/a.png"
    assert sanitize_label_image_src("http://cdn.example.test/a.png") == "http://cdn.example.test/a.png"
    assert sanitize_label_image_src("data:image/png;base64,aaa") == "data:image/png;base64,aaa"
    assert sanitize_label_image_src("javascript:alert(1)") == ""
    assert sanitize_label_image_src("  ") == ""
    fields = label_fields_from_product(
        {"name": "X", "barcode": "1", "image": "javascript:alert(1)"},
        "UZS",
    )
    assert fields["image_src"] == ""


def test_label_print_date_field() -> None:
    from datetime import date, time

    from app.services.label_render import format_label_date, format_label_time, sample_label_fields

    assert format_label_date(date(2023, 4, 13)) == "4/13/2023"
    assert format_label_time(time(14, 30)) == "14:30"
    assert format_label_time(time(9, 5)) == "9:05"
    fields = label_fields_from_product({"name": "X", "barcode": "1"}, "UZS")
    assert fields["date"] == format_label_date()
    assert fields["time"] == format_label_time()
    assert sample_label_fields()["date"] == "4/13/2023"
    assert sample_label_fields()["time"] == "14:30"


def test_label_logos_normalize() -> None:
    logos = _normalize_logos(
        [
            {
                "id": "logo-1",
                "name": "Primary",
                "src": "data:image/png;base64,aaa",
                "max_width": 48,
            }
        ]
    )
    assert logos == [
        {
            "id": "logo-1",
            "name": "Primary",
            "src": "data:image/png;base64,aaa",
            "max_width": 48,
        }
    ]
    with pytest.raises(AppError):
        _normalize_logos([{"name": "Bad", "src": "https://example.test/logo.png"}])
    with pytest.raises(AppError):
        _normalize_logos(
            [
                {"name": "A", "src": "data:image/png;base64,aaa"},
                {"name": "a", "src": "data:image/png;base64,bbb"},
            ]
        )


def test_legacy_print_settings_become_one_service() -> None:
    state = _normalize_print_settings({"printer_name": "Shelf", "token": "abc"})
    assert state["printer_name"] == "Shelf"
    assert state["token"] == "abc"
    assert len(state["services"]) == 1
    assert state["services"][0]["name"] == "Shelf"
    assert state["services"][0]["printer_name"] == "Shelf"
    assert state["services"][0]["is_default"] is True


def test_protocol_templates_include_css() -> None:
    html = protocol_templates(
        {
            "templates": [
                {
                    "id": "1",
                    "version": 2,
                    "paper": {"width_mm": 58, "height_mm": 40},
                    "html": "<html><head></head><body><div></div></body></html>",
                    "css": ".name { color: red; }",
                }
            ]
        }
    )[0]["html"]
    assert "<style>" in html
    assert ".name { color: red; }" in html
    assert "</head>" in html


def test_protocol_templates_expand_logo_img() -> None:
    html = protocol_templates(
        {
            "templates": [
                {
                    "id": "1",
                    "version": 1,
                    "paper": {"width_mm": 58, "height_mm": 40},
                    "html": (
                        '<div>{{logoImg "primary"}}</div><p>{{logoImg "Stamp" 48}}</p>'
                        '<i>{{logoImg "Missing"}}</i><b>{{ name }}</b>'
                    ),
                    "css": "",
                    "logos": [
                        {"id": "a", "name": "Primary", "src": "data:image/png;base64,AAA", "max_width": None},
                        {"id": "c", "name": "Stamp", "src": "data:image/png;base64,CCC", "max_width": 20},
                    ],
                }
            ]
        }
    )[0]["html"]
    assert '<div><img src="data:image/png;base64,AAA" alt="Primary" /></div>' in html
    assert (
        '<p><img src="data:image/png;base64,CCC" alt="Stamp" style="max-width:48px;height:auto;" /></p>'
        in html
    )
    assert "<i></i>" in html
    assert "<b>{{ name }}</b>" in html
    assert "logoImg" not in html


def test_label_fields_can_skip_code_images() -> None:
    with (
        patch("app.services.label_render.barcode_png_data_uri") as barcode_mock,
        patch("app.services.label_render.qr_png_data_uri") as qr_mock,
    ):
        fields = label_fields_from_product(
            {"name": "Milk <1L>", "barcode": "4006381333931"},
            "UZS",
            include_barcode_src=False,
            include_qr_src=False,
        )
    barcode_mock.assert_not_called()
    qr_mock.assert_not_called()
    assert "barcode_src" not in fields
    assert "qr_src" not in fields
    assert fields["barcode"] == "4006381333931"
    assert fields["name"] == "Milk <1L>"


def _regos_item(item_id: int, name: str, barcode: str, quantity: int) -> dict:
    return {
        "item": {
            "id": item_id,
            "name": name,
            "articul": f"ART-{item_id}",
            "code": str(item_id),
            "base_barcode": barcode,
            "unit": {"name": "pcs", "type": "pcs"},
            "group": {"name": "Dairy"},
        },
        "quantity": {"allowed": quantity},
        "price": 12000,
    }


@pytest.mark.asyncio
async def test_print_labels_sends_template_data_with_one_regos_call(client: AsyncClient) -> None:
    reg = await register_owner(client, email="label-fast@test.com", company_name="Label Fast")
    token = reg.json()["access_token"]
    company_id = reg.json()["user"]["company_id"]
    headers = {"Authorization": f"Bearer {token}"}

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
    company = await client.get("/api/v1/company/settings/label-templates", headers=headers)
    template_id = company.json()["settings"]["templates"][0]["id"]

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

    products_regos = AsyncMock(
        return_value={
            "ok": True,
            "result": [
                _regos_item(101, "Milk", "4006381333931", 5),
                _regos_item(102, "Tea", "4601234567893", 2),
            ],
        }
    )
    defaults_regos = AsyncMock()
    price_log_regos = AsyncMock()
    with (
        patch("app.services.regos_products.regos_async_api_request_for_company", products_regos),
        patch("app.services.regos_defaults.regos_async_api_request_for_company", defaults_regos),
        patch(
            "app.services.regos_prices.fetch_item_price_log.fetch_item_price_log."
            "regos_async_api_request_for_company",
            price_log_regos,
        ),
        patch("app.services.label_render.barcode_png_data_uri") as barcode_mock,
        patch("app.services.label_render.qr_png_data_uri") as qr_mock,
    ):
        response = await client.post(
            "/api/v1/labels/print",
            headers=headers,
            json={
                "template_id": template_id,
                "product_ids": [101, 102],
                "copies": 1,
                "copies_by_product_id": {"101": 3},
                "warehouse_id": 11,
                "price_type_id": 22,
            },
        )

    assert response.status_code == 200, response.text
    assert response.json()["delivered"] == 2
    products_regos.assert_awaited_once()
    assert products_regos.call_args[0][2] == "item/getext"
    assert products_regos.call_args[0][3]["stock_id"] == 11
    assert products_regos.call_args[0][3]["price_type_id"] == 22
    defaults_regos.assert_not_called()
    price_log_regos.assert_not_called()
    barcode_mock.assert_not_called()
    qr_mock.assert_not_called()

    jobs = [json.loads(message)["job"] for message in socket.sent]
    assert [job["copies"] for job in jobs] == [3, 1]
    for job in jobs:
        assert job["templateId"] == template_id
        assert "html" not in job
        assert "barcode_src" not in job["data"]
        assert "qr_src" not in job["data"]
        assert job["data"]["currency"] == "UZS"
    assert jobs[0]["data"]["barcode"] == "4006381333931"
    assert jobs[1]["data"]["name"] == "Tea"


@pytest.mark.asyncio
async def test_print_labels_rejects_out_of_range_copies(client: AsyncClient) -> None:
    reg = await register_owner(client, email="label-copies@test.com", company_name="Label Copies")
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    response = await client.post(
        "/api/v1/labels/print",
        headers=headers,
        json={"product_ids": [1], "copies": 1, "copies_by_product_id": {"1": 100}},
    )
    assert response.status_code == 422


def test_normalize_paper_defaults_orientation_to_portrait() -> None:
    paper = _normalize_paper({"width_mm": 58, "height_mm": 40})
    assert paper == {"width_mm": 58.0, "height_mm": 40.0, "orientation": "portrait"}


def test_normalize_paper_accepts_landscape() -> None:
    paper = _normalize_paper({"widthMm": 100, "heightMm": 50, "orientation": "Landscape"})
    assert paper["orientation"] == "landscape"
    assert paper["width_mm"] == 100.0
    assert paper["height_mm"] == 50.0


def test_normalize_paper_invalid_orientation_becomes_portrait() -> None:
    paper = _normalize_paper({"width_mm": 40, "height_mm": 30, "orientation": "diagonal"})
    assert paper["orientation"] == "portrait"


def test_protocol_templates_include_paper_orientation() -> None:
    templates = protocol_templates(
        {
            "templates": [
                {
                    "id": "1",
                    "version": 1,
                    "paper": {"width_mm": 58, "height_mm": 40, "orientation": "landscape"},
                    "html": "<div></div>",
                    "css": "",
                },
                {
                    "id": "2",
                    "version": 1,
                    "paper": {"width_mm": 40, "height_mm": 30},
                    "html": "<div></div>",
                    "css": "",
                },
            ]
        }
    )
    assert templates[0]["paper"] == {
        "widthMm": 58.0,
        "heightMm": 40.0,
        "orientation": "landscape",
    }
    assert templates[1]["paper"]["orientation"] == "portrait"


def test_select_recent_prices_skips_duplicate_current_value() -> None:
    current, old = select_recent_prices(
        [
            {"id": 1, "last_update": 10, "value": 100},
            {"id": 2, "last_update": 20, "value": 120},
            {"id": 3, "last_update": 30, "value": 120},
        ]
    )
    assert current == 120
    assert old == 100

    only_current, missing_old = select_recent_prices([{"id": 4, "last_update": 5, "value": 80}])
    assert only_current == 80
    assert missing_old is None


@pytest.mark.asyncio
async def test_gateway_queues_when_no_station_matches(gateway_db) -> None:
    job = build_print_job(template_id="label", printer_name="Labels", copies=1, data={"name": "A"})
    job_ids, delivered = await _enqueue(
        gateway_db,
        company_id=1,
        printer_name="Labels",
        station_id=None,
        jobs=[job],
    )
    assert delivered == 0
    assert job_ids == [job["id"]]
    assert await _job_row(gateway_db, job["id"]) is not None

    receipt_only = FakeSocket()
    await gateway.register(
        StationConn(
            company_id=1,
            station_id="pc-1",
            station_name="PC",
            location_id=None,
            printers=[{"name": "Labels", "kind": "receipt", "enabled": True}],
            websocket=receipt_only,
        )
    )
    _, still_offline = await _enqueue(
        gateway_db,
        company_id=1,
        printer_name="Labels",
        station_id=None,
        jobs=[build_print_job(template_id="label", printer_name="Labels", copies=2, data={"name": "B"})],
    )
    assert still_offline == 0
    assert receipt_only.sent == []


@pytest.mark.asyncio
async def test_gateway_sends_to_matching_receipt_printer(gateway_db) -> None:
    socket = FakeSocket()
    await gateway.register(
        StationConn(
            company_id=3,
            station_id="counter",
            station_name="Counter",
            location_id=None,
            printers=[{"name": "Receipts", "kind": "receipt", "enabled": True}],
            websocket=socket,
        )
    )
    job = build_print_job(
        template_id="tpl",
        printer_name="Receipts",
        copies=1,
        data={"name": "Sale"},
        html="<html><body>receipt</body></html>",
        kind="receipt",
    )
    job_ids, delivered = await _enqueue(
        gateway_db,
        company_id=3,
        printer_name="Receipts",
        station_id=None,
        jobs=[job],
    )
    assert delivered == 1
    assert job_ids == [job["id"]]
    assert socket.sent
    assert '"kind": "receipt"' in socket.sent[0]

    label_only = FakeSocket()
    await gateway.register(
        StationConn(
            company_id=3,
            station_id="labels",
            station_name="Labels",
            location_id=None,
            printers=[{"name": "Receipts", "kind": "label", "enabled": True}],
            websocket=label_only,
        )
    )
    _, delivered_again = await _enqueue(
        gateway_db,
        company_id=3,
        printer_name="Receipts",
        station_id=None,
        jobs=[
            build_print_job(
                template_id="tpl",
                printer_name="Receipts",
                copies=1,
                data={"name": "Sale 2"},
                html="<html><body>receipt2</body></html>",
                kind="receipt",
            )
        ],
    )
    assert delivered_again == 1
    assert label_only.sent == []


@pytest.mark.asyncio
async def test_gateway_sends_to_matching_label_printer(gateway_db) -> None:
    socket = FakeSocket()
    await gateway.register(
        StationConn(
            company_id=7,
            station_id="warehouse",
            station_name="Warehouse",
            location_id=None,
            printers=[{"name": "Warehouse labels", "kind": "label", "enabled": True}],
            websocket=socket,
        )
    )
    job = build_print_job(
        template_id="tpl",
        printer_name="warehouse labels",
        copies=2,
        data={"name": "Tea"},
    )
    job_ids, delivered = await _enqueue(
        gateway_db,
        company_id=7,
        printer_name="warehouse labels",
        station_id="warehouse",
        jobs=[job],
    )
    assert delivered == 1
    assert job_ids == [job["id"]]
    assert socket.sent
    assert '"type": "print"' in socket.sent[0]
    assert job["id"] in socket.sent[0]

    other = FakeSocket()
    await gateway.register(
        StationConn(
            company_id=7,
            station_id="shop",
            station_name="Shop",
            location_id=None,
            printers=[{"name": "Warehouse labels", "kind": "label", "enabled": True}],
            websocket=other,
        )
    )
    targeted = build_print_job(template_id="tpl", printer_name="Warehouse labels", copies=1, data={})
    _, delivered_one = await _enqueue(
        gateway_db,
        company_id=7,
        printer_name="Warehouse labels",
        station_id="shop",
        jobs=[targeted],
    )
    assert delivered_one == 1
    assert other.sent
    assert socket.sent == [socket.sent[0]]


@pytest.mark.asyncio
async def test_pending_job_retargets_only_connected_label_printer(gateway_db) -> None:
    job = build_print_job(template_id="label", printer_name="Labels", copies=1, data={"name": "A"})
    _, delivered = await _enqueue(
        gateway_db,
        company_id=1,
        printer_name="Labels",
        station_id=None,
        jobs=[job],
    )
    assert delivered == 0

    printers = [{"name": "Xprinter", "kind": "label", "enabled": True}]
    await gateway.register(
        StationConn(
            company_id=1,
            station_id="pc-1",
            station_name="PC",
            location_id=None,
            printers=printers,
            websocket=FakeSocket(),
        )
    )
    pending = await gateway.pending_payloads(1, "pc-1", printers)
    assert pending[0]["printerName"] == "Xprinter"
    row = await _job_row(gateway_db, job["id"])
    assert row.printer_name == "Xprinter"
    assert row.status == PRINT_JOB_SENT
    assert row.assigned_station_id == "pc-1"

    receipt = [{"name": "Labels", "kind": "receipt", "enabled": True}]
    assert await gateway.pending_payloads(1, "desk", receipt) == []


@pytest.mark.asyncio
async def test_failed_result_keeps_job_and_resends_on_hello(gateway_db) -> None:
    printers = [{"name": "Labels", "kind": "label", "enabled": True}]
    socket = FakeSocket()
    await gateway.register(_station(1, "pc-1", printers, socket))
    job = build_print_job(template_id="label", printer_name="Labels", copies=1, data={})
    _, delivered = await _enqueue(
        gateway_db, company_id=1, printer_name="Labels", station_id=None, jobs=[job]
    )
    assert delivered == 1

    status = await gateway.record_result(1, job["id"], False, "QRCoder missing")
    assert status == PRINT_JOB_FAILED
    row = await _job_row(gateway_db, job["id"])
    assert row.attempts == 1
    assert row.last_error == "QRCoder missing"
    assert row.assigned_station_id is None

    replay = await gateway.pending_payloads(1, "pc-1", printers)
    assert [payload["id"] for payload in replay] == [job["id"]]


@pytest.mark.asyncio
async def test_job_is_dead_after_max_failures(gateway_db) -> None:
    printers = [{"name": "Labels", "kind": "label", "enabled": True}]
    await gateway.register(_station(1, "pc-1", printers))
    job = build_print_job(template_id="label", printer_name="Labels", copies=1, data={})
    await _enqueue(gateway_db, company_id=1, printer_name="Labels", station_id=None, jobs=[job])

    statuses = [await gateway.record_result(1, job["id"], False, "boom") for _ in range(MAX_ATTEMPTS)]
    assert statuses[-1] == PRINT_JOB_DEAD
    assert await gateway.pending_payloads(1, "pc-1", printers) == []


@pytest.mark.asyncio
async def test_ok_result_deletes_job(gateway_db) -> None:
    printers = [{"name": "Labels", "kind": "label", "enabled": True}]
    await gateway.register(_station(1, "pc-1", printers))
    job = build_print_job(template_id="label", printer_name="Labels", copies=1, data={})
    await _enqueue(gateway_db, company_id=1, printer_name="Labels", station_id=None, jobs=[job])

    assert await gateway.record_result(1, job["id"], True, None) == "done"
    assert await _job_row(gateway_db, job["id"]) is None
    assert await gateway.record_result(2, "unknown", True, None) is None


@pytest.mark.asyncio
async def test_expired_jobs_are_not_resent(gateway_db) -> None:
    from datetime import datetime, timedelta, timezone

    job = build_print_job(template_id="label", printer_name="Labels", copies=1, data={})
    await _enqueue(gateway_db, company_id=1, printer_name="Labels", station_id=None, jobs=[job])
    async with gateway_db() as session:
        row = await session.get(PrintJob, job["id"])
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        await session.commit()

    printers = [{"name": "Labels", "kind": "label", "enabled": True}]
    await gateway.register(_station(1, "pc-1", printers))
    assert await gateway.pending_payloads(1, "pc-1", printers) == []


@pytest.mark.asyncio
async def test_job_goes_to_one_of_two_matching_stations(gateway_db) -> None:
    printers = [{"name": "Labels", "kind": "label", "enabled": True}]
    first, second = FakeSocket(), FakeSocket()
    await gateway.register(_station(1, "b-station", printers, second))
    await gateway.register(_station(1, "a-station", printers, first))
    job = build_print_job(template_id="label", printer_name="Labels", copies=1, data={})
    _, delivered = await _enqueue(
        gateway_db, company_id=1, printer_name="Labels", station_id=None, jobs=[job]
    )

    assert delivered == 1
    assert len(first.sent) == 1
    assert second.sent == []
    row = await _job_row(gateway_db, job["id"])
    assert row.assigned_station_id == "a-station"
    assert await gateway.pending_payloads(1, "b-station", printers) == []


@pytest.mark.asyncio
async def test_resolve_label_printer_prefers_configured_name() -> None:
    for station_id, printer_name in (("alpha", "Alpha"), ("labels", "Labels")):
        await gateway.register(
            StationConn(
                company_id=1,
                station_id=station_id,
                station_name=station_id,
                location_id=None,
                printers=[{"name": printer_name, "kind": "label", "enabled": True}],
                websocket=FakeSocket(),
            )
        )
    resolved, names = await gateway.resolve_label_printer(1, "Labels", None)
    assert resolved == "Labels"
    assert names == ["Alpha", "Labels"]

    ambiguous, ambiguous_names = await gateway.resolve_label_printer(1, "Shelf", None)
    assert ambiguous is None
    assert ambiguous_names == ["Alpha", "Labels"]


@pytest.mark.asyncio
async def test_label_templates_seed_patch_and_reject_script(client: AsyncClient) -> None:
    reg = await register_owner(client, email="labels@test.com", company_name="Label Co")
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    response = await client.get("/api/v1/company/settings/label-templates", headers=headers)
    assert response.status_code == 200
    settings = response.json()["settings"]
    assert len(settings["templates"]) == 1
    assert settings["templates"][0]["paper"]["width_mm"] == 58
    assert settings["print"]["printer_name"] == "Labels"
    assert settings["print"]["token"]
    assert len(settings["print"]["services"]) == 1
    assert settings["print"]["services"][0]["is_default"] is True
    assert settings["print"]["services"][0]["printer_name"] == "Labels"
    assert settings["templates"][0]["css"]

    templates = settings["templates"]
    templates[0]["name"] = "Shelf label"
    patched = await client.patch(
        "/api/v1/company/settings/label-templates",
        headers=headers,
        json={"templates": templates, "default_template_id": templates[0]["id"]},
    )
    assert patched.status_code == 200
    assert patched.json()["settings"]["templates"][0]["name"] == "Shelf label"

    templates[0]["html"] = "<script>alert(1)</script>"
    rejected = await client.patch(
        "/api/v1/company/settings/label-templates",
        headers=headers,
        json={"templates": templates},
    )
    assert rejected.status_code == 400

    renamed = await client.patch(
        "/api/v1/company/settings/label-print",
        headers=headers,
        json={"printer_name": "Warehouse labels"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["settings"]["print"]["printer_name"] == "Warehouse labels"
    default_service = next(
        item for item in renamed.json()["settings"]["print"]["services"] if item["is_default"]
    )
    assert default_service["printer_name"] == "Warehouse labels"

    added = await client.patch(
        "/api/v1/company/settings/label-print",
        headers=headers,
        json={
            "services": [
                default_service,
                {
                    "id": "shop-service",
                    "name": "Shop",
                    "printer_name": "Shop labels",
                    "is_default": False,
                },
            ]
        },
    )
    assert added.status_code == 200
    added_services = added.json()["settings"]["print"]["services"]
    assert [item["printer_name"] for item in added_services] == ["Warehouse labels", "Shop labels"]
    assert added.json()["settings"]["print"]["printer_name"] == "Warehouse labels"

    stations = await client.get("/api/v1/labels/stations", headers=headers)
    assert stations.status_code == 200
    assert stations.json()["stations"] == []

    missing = await client.post(
        "/api/v1/labels/print",
        headers=headers,
        json={"product_ids": [1], "copies": 1},
    )
    assert missing.status_code in {400, 409, 502}


def test_print_job_carries_rendered_html() -> None:
    job = build_print_job(
        template_id="tpl",
        printer_name="Labels",
        copies=2,
        data={"name": "Tea"},
        html="<div>{{ name }}</div>",
    )
    assert job["html"] == "<div>{{ name }}</div>"
    assert job["copies"] == 2
    assert job["data"] == {"name": "Tea"}
    plain = build_print_job(template_id="tpl", printer_name="Labels", copies=1, data={})
    assert "html" not in plain


@pytest.mark.asyncio
async def test_label_sample_row_is_not_escaped(client: AsyncClient) -> None:
    reg = await register_owner(client, email="label-sample@test.com", company_name="Label Sample")
    token = reg.json()["access_token"]
    response = await client.post(
        "/api/v1/labels/sample-row",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    row = response.json()["row"]
    assert row["name"] == "Sample product"
    assert row["price"] == "12000"
    assert row["barcode_src"].startswith("data:image/png;base64,")
    assert row["qr_src"].startswith("data:image/png;base64,")


def test_print_gateway_rejects_bad_token(client: AsyncClient) -> None:
    del client
    with TestClient(app) as sync_client:
        with sync_client.websocket_connect("/print-gateway/ws") as websocket:
            websocket.send_json({"type": "auth", "token": "nope", "stationId": "pc"})
            message = websocket.receive_json()
            assert message["type"] == "auth_failed"


def test_effective_user_label_print_keeps_printer_name() -> None:
    company = {
        "templates": [{"id": "tpl-1", "name": "Default"}],
        "default_template_id": "tpl-1",
        "print": {
            "services": [
                {"id": "svc-1", "name": "Labels", "printer_name": "Labels", "is_default": True}
            ]
        },
    }
    effective = _effective_settings(
        company,
        {
            "template_id": "tpl-1",
            "service_id": "svc-1",
            "printer_name": "  Xprinter  ",
            "method": "service",
            "prompt_before_print": False,
            "use_warehouse_quantity": True,
        },
    )
    assert effective["printer_name"] == "Xprinter"
    assert effective["prompt_before_print"] is False
    assert effective["use_warehouse_quantity"] is True

    cleared = _effective_settings(
        company,
        {
            "template_id": "tpl-1",
            "service_id": "svc-1",
            "printer_name": "   ",
            "method": "service",
            "prompt_before_print": True,
            "use_warehouse_quantity": False,
        },
    )
    assert cleared["printer_name"] is None
    assert cleared["use_warehouse_quantity"] is False

    missing = _effective_settings(company, {"template_id": "tpl-1", "service_id": "svc-1"})
    assert missing["printer_name"] is None
    assert missing["use_warehouse_quantity"] is False


@pytest.mark.asyncio
async def test_user_label_print_settings_persist_printer_name(client: AsyncClient) -> None:
    reg = await register_owner(client, email="label-printer-pref@test.com", company_name="Label Pref")
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    company = await client.get("/api/v1/company/settings/label-templates", headers=headers)
    assert company.status_code == 200
    template_id = company.json()["settings"]["templates"][0]["id"]
    service_id = company.json()["settings"]["print"]["services"][0]["id"]

    patched = await client.patch(
        "/api/v1/me/settings/label-print",
        headers=headers,
        json={
            "template_id": template_id,
            "service_id": service_id,
            "printer_name": "Xprinter",
            "method": "service",
            "prompt_before_print": False,
            "use_warehouse_quantity": True,
        },
    )
    assert patched.status_code == 200
    assert patched.json()["settings"]["printer_name"] == "Xprinter"
    assert patched.json()["settings"]["use_warehouse_quantity"] is True

    loaded = await client.get("/api/v1/me/settings/label-print", headers=headers)
    assert loaded.status_code == 200
    assert loaded.json()["settings"]["printer_name"] == "Xprinter"
    assert loaded.json()["settings"]["use_warehouse_quantity"] is True

    cleared = await client.patch(
        "/api/v1/me/settings/label-print",
        headers=headers,
        json={
            "template_id": template_id,
            "service_id": service_id,
            "printer_name": "",
            "method": "service",
            "prompt_before_print": False,
            "use_warehouse_quantity": False,
        },
    )
    assert cleared.status_code == 200
    assert cleared.json()["settings"]["printer_name"] is None
    assert cleared.json()["settings"]["use_warehouse_quantity"] is False


def test_build_print_job_bartender_carries_document_and_omits_html() -> None:
    job = build_print_job(
        template_id="tpl-1",
        printer_name="Labels",
        copies=2,
        data={"name": "Coffee", "price": "25000"},
        html="<div>ignored</div>",
        engine="bartender",
        document="PriceTag.btw",
    )
    assert job["engine"] == "bartender"
    assert job["document"] == "PriceTag.btw"
    assert "html" not in job
    assert job["data"] == {"name": "Coffee", "price": "25000"}


@pytest.mark.asyncio
async def test_gateway_routes_jobs_by_engine_and_keeps_receipts_on_all_stations(gateway_db) -> None:
    html_sock = FakeSocket()
    bt_sock = FakeSocket()
    await gateway.register(
        StationConn(
            company_id=9,
            station_id="html-pc",
            station_name="HTML PC",
            location_id=None,
            printers=[
                {"name": "Labels", "kind": "label", "enabled": True},
                {"name": "Receipts", "kind": "receipt", "enabled": True},
            ],
            websocket=html_sock,
            engine="html",
        )
    )
    await gateway.register(
        StationConn(
            company_id=9,
            station_id="bt-pc",
            station_name="BT PC",
            location_id=None,
            printers=[
                {"name": "Labels", "kind": "label", "enabled": True},
                {"name": "Receipts", "kind": "receipt", "enabled": True},
            ],
            websocket=bt_sock,
            engine="bartender",
            bartender_version="11.3",
            bartender_documents=[{"name": "PriceTag.btw", "data_sources": ["name", "price"]}],
        )
    )

    bt_job = build_print_job(
        template_id="tpl",
        printer_name="Labels",
        copies=1,
        data={"name": "Milk"},
        engine="bartender",
        document="PriceTag.btw",
    )
    _, delivered_bt = await _enqueue(
        gateway_db, company_id=9, printer_name="Labels", station_id=None, jobs=[bt_job]
    )
    assert delivered_bt == 1
    assert len(bt_sock.sent) == 1
    assert html_sock.sent == []

    html_job = build_print_job(
        template_id="tpl",
        printer_name="Labels",
        copies=1,
        data={"name": "Bread"},
    )
    _, delivered_html = await _enqueue(
        gateway_db, company_id=9, printer_name="Labels", station_id=None, jobs=[html_job]
    )
    assert delivered_html == 1
    assert len(html_sock.sent) == 1
    assert len(bt_sock.sent) == 1

    # Receipts still deliver to a BarTender label station
    receipt_job = build_print_job(
        template_id="rcpt",
        printer_name="Receipts",
        copies=1,
        data={"total": "100"},
        html="<div>Receipt</div>",
        kind="receipt",
    )
    _, delivered_rcpt = await _enqueue(
        gateway_db, company_id=9, printer_name="Receipts", station_id="bt-pc", jobs=[receipt_job]
    )
    assert delivered_rcpt == 1
    assert len(bt_sock.sent) == 2


@pytest.mark.asyncio
async def test_ws_auth_and_printers_switch_engine_and_print_bartender_jobs(
    client: AsyncClient, gateway_db
) -> None:
    del gateway_db
    reg = await register_owner(client, email="bt-flow@test.com", company_name="BT Flow")
    access_token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {access_token}"}

    initial = await client.get("/api/v1/company/settings/label-templates", headers=headers)
    assert initial.status_code == 200
    print_token = initial.json()["settings"]["print"]["token"]
    template_id = initial.json()["settings"]["templates"][0]["id"]
    assert initial.json()["settings"]["print"]["engine"] == "html"

    # Seed stored catalog defaults so /labels/print needs only item/getext
    from app.services import settings as settings_service

    me = await client.get("/api/v1/auth/me", headers=headers)
    company_id = me.json()["company"]["id"]
    import app.database as database_module
    async with database_module.async_session_factory() as session:
        await settings_service.patch_company_settings(
            session,
            company_id,
            {
                "regos_defaults": {
                    "warehouse": {"id": 11, "name": "Main"},
                    "price_type": {"id": 22, "name": "Retail"},
                    "currency": {"id": 1, "name": "UZS", "code_chr": "UZS"},
                }
            },
        )
        await session.commit()

    products_regos = AsyncMock(
        return_value={
            "ok": True,
            "result": [_regos_item(101, "Green Tea", "4780000000012", 5)],
        }
    )

    with TestClient(app) as sync_client:
        with sync_client.websocket_connect("/print-gateway/ws") as ws:
            ws.send_json(
                {
                    "type": "auth",
                    "token": print_token,
                    "stationId": "bt-station-1",
                    "stationName": "Warehouse BT",
                    "engine": "bartender",
                    "bartender": {
                        "version": "11.3",
                        "documents": [
                            {"name": "PriceTag.btw", "dataSources": ["name", "price", "barcode"]},
                            {"name": "ShelfTag.btw", "dataSources": ["name", "price"]},
                        ],
                    },
                    "printers": [{"name": "Labels", "kind": "label", "enabled": True}],
                }
            )
            hello = ws.receive_json()
            assert hello["type"] == "hello"

            after_auth = await client.get("/api/v1/company/settings/label-templates", headers=headers)
            print_cfg = after_auth.json()["settings"]["print"]
            assert print_cfg["engine"] == "bartender"
            assert print_cfg["bartender"]["version"] == "11.3"
            assert print_cfg["bartender"]["document"] == "PriceTag.btw"
            assert print_cfg["bartender"]["station_id"] == "bt-station-1"
            assert [d["name"] for d in print_cfg["bartender"]["documents"]] == [
                "PriceTag.btw",
                "ShelfTag.btw",
            ]

            # Admin picks ShelfTag.btw; invalid document is rejected
            bad_doc = await client.patch(
                "/api/v1/company/settings/label-print",
                headers=headers,
                json={"bartender_document": "NonExistent.btw"},
            )
            assert bad_doc.status_code == 400

            picked = await client.patch(
                "/api/v1/company/settings/label-print",
                headers=headers,
                json={"bartender_document": "ShelfTag.btw"},
            )
            assert picked.status_code == 200
            assert picked.json()["settings"]["print"]["bartender"]["document"] == "ShelfTag.btw"

            # Print labels -> job carries engine=bartender, document=ShelfTag.btw, raw data, no html
            with patch(
                "app.services.regos_products.regos_async_api_request_for_company", products_regos
            ):
                printed = await client.post(
                    "/api/v1/labels/print",
                    headers=headers,
                    json={
                        "template_id": template_id,
                        "product_ids": [101],
                        "copies": 2,
                        "warehouse_id": 11,
                        "price_type_id": 22,
                        "html_pages": ["<div>should-be-ignored</div>"],
                    },
                )
            assert printed.status_code == 200, printed.text
            assert printed.json()["delivered"] == 1

            pushed = ws.receive_json()
            assert pushed["type"] == "print"
            job = pushed["job"]
            assert job["engine"] == "bartender"
            assert job["document"] == "ShelfTag.btw"
            assert "html" not in job
            assert job["copies"] == 2
            assert job["data"]["name"] == "Green Tea"
            assert job["data"]["barcode"] == "4780000000012"

            # If ShelfTag.btw disappears in a "printers" update, document falls back to first doc
            ws.send_json(
                {
                    "type": "printers",
                    "engine": "bartender",
                    "bartender": {
                        "version": "11.3",
                        "documents": [
                            {"name": "OnlyTag.btw", "dataSources": ["name"]},
                        ],
                    },
                    "printers": [{"name": "Labels", "kind": "label", "enabled": True}],
                }
            )
            # Send a ping to synchronize with the ws loop processing "printers"
            ws.send_json({"type": "ping"})
            assert ws.receive_json()["type"] == "pong"

            after_fallback = await client.get(
                "/api/v1/company/settings/label-templates", headers=headers
            )
            assert (
                after_fallback.json()["settings"]["print"]["bartender"]["document"]
                == "OnlyTag.btw"
            )

            # Station switches back to HTML -> company engine reverts to "html"
            ws.send_json(
                {
                    "type": "printers",
                    "engine": "html",
                    "printers": [{"name": "Labels", "kind": "label", "enabled": True}],
                }
            )
            ws.send_json({"type": "ping"})
            assert ws.receive_json()["type"] == "pong"

            reverted = await client.get("/api/v1/company/settings/label-templates", headers=headers)
            assert reverted.json()["settings"]["print"]["engine"] == "html"

