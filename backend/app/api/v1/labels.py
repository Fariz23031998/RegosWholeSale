import asyncio
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, require_any_permission, require_permission
from app.core.exceptions import bad_request, conflict
from app.database import get_db
from app.schemas.labels import (
    LabelCustomVariableTestRequest,
    LabelCustomVariableTestResponse,
    LabelCustomVariableTestResult,
    LabelFieldRow,
    LabelPreviewRequest,
    LabelPrintRequest,
    LabelPrintResponse,
    LabelRenderRequest,
    LabelRenderResponse,
    LabelRowsResponse,
    LabelSampleRowResponse,
    LabelStationsResponse,
)
from app.services import label_custom_vars, label_render
from app.services import label_templates as label_templates_service
from app.services import regos_defaults as regos_defaults_service
from app.services import regos_products as regos_products_service
from app.services.print_gateway import build_print_job, gateway, matching_printer_name
from app.services.regos_prices.fetch_item_price_log.fetch_item_price_log import fetch_item_price_logs

router = APIRouter(prefix="/labels", tags=["labels"])


@router.get("/stations", response_model=LabelStationsResponse)
async def list_label_stations(
    current: CurrentUser = Depends(require_any_permission("labels.print", "settings.manage")),
    session: AsyncSession = Depends(get_db),
) -> LabelStationsResponse:
    settings = await label_templates_service.get_label_settings(session, current.company_id)
    printer_name = settings["print"]["printer_name"]
    active_engine = settings["print"].get("engine") or "html"
    return LabelStationsResponse(
        printer_name=printer_name,
        stations=gateway.list_stations(
            current.company_id, printer_name, required_engine=active_engine
        ),
    )


@router.post("/preview", response_model=LabelRenderResponse)
async def preview_label_template(
    body: LabelPreviewRequest,
    current: CurrentUser = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_db),
) -> LabelRenderResponse:
    template = {
        "paper": {"width_mm": body.width_mm, "height_mm": body.height_mm},
        "html": body.html,
        "css": body.css,
    }
    label_templates_service._normalize_html(body.html)
    label_templates_service._normalize_css(body.css)
    sample = await _sample_row_with_custom_variables(session, current.company_id)
    fragment = label_render.render_labels_document(template, [label_render.escape_label_row(sample)])
    return LabelRenderResponse(
        html=label_render.wrap_preview_document(fragment),
        width_mm=body.width_mm,
        height_mm=body.height_mm,
        count=1,
    )


@router.post("/sample-row", response_model=LabelSampleRowResponse)
async def sample_label_row(
    current: CurrentUser = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_db),
) -> LabelSampleRowResponse:
    row = await _sample_row_with_custom_variables(session, current.company_id)
    return LabelSampleRowResponse(row=LabelFieldRow(**row))


@router.post("/custom-variables/test", response_model=LabelCustomVariableTestResponse)
async def test_label_custom_variables(
    body: LabelCustomVariableTestRequest,
    current: CurrentUser = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_db),
) -> LabelCustomVariableTestResponse:
    variables = label_custom_vars.normalize_custom_variables(
        [item.model_dump() for item in body.custom_variables]
    )
    if body.product_id is None:
        row = label_render.sample_label_fields()
    else:
        _template, rows, _quantities = await _load_label_rows(
            session,
            current,
            LabelRenderRequest(product_ids=[body.product_id], price_type_id=body.price_type_id),
            expand_copies=False,
            raw=True,
            include_barcode_src=False,
            include_qr_src=False,
            custom_variables=variables,
            apply_custom_variables=False,
        )
        row = rows[0]
    results = await asyncio.to_thread(label_custom_vars.test_variables, variables, row)
    return LabelCustomVariableTestResponse(
        results=[
            LabelCustomVariableTestResult(name=item.name, value=item.value, error=item.error)
            for item in results
        ]
    )


async def _sample_row_with_custom_variables(session: AsyncSession, company_id: int) -> dict[str, str]:
    settings = await label_templates_service.get_label_settings(session, company_id)
    row = label_render.sample_label_fields()
    await label_custom_vars.apply_custom_variables(settings.get("custom_variables"), [row])
    return row


@router.post("/rows", response_model=LabelRowsResponse)
async def list_label_rows(
    body: LabelRenderRequest,
    current: CurrentUser = Depends(require_permission("labels.print")),
    session: AsyncSession = Depends(get_db),
) -> LabelRowsResponse:
    template, rows, quantities = await _load_label_rows(
        session, current, body, expand_copies=False, raw=True
    )
    paper = template["paper"]
    return LabelRowsResponse(
        html=template.get("html") or "",
        css=template.get("css") or "",
        width_mm=float(paper["width_mm"]),
        height_mm=float(paper["height_mm"]),
        logos=template.get("logos") or [],
        rows=[LabelFieldRow(**row) for row in rows],
        quantities=quantities,
    )


@router.post("/render", response_model=LabelRenderResponse)
async def render_product_labels(
    body: LabelRenderRequest,
    current: CurrentUser = Depends(require_permission("labels.print")),
    session: AsyncSession = Depends(get_db),
) -> LabelRenderResponse:
    template, rows, _quantities = await _load_label_rows(session, current, body, expand_copies=True)
    fragment = label_render.render_labels_document(template, rows)
    paper = template["paper"]
    return LabelRenderResponse(
        html=fragment,
        width_mm=float(paper["width_mm"]),
        height_mm=float(paper["height_mm"]),
        count=len(rows),
    )


@router.post("/print", response_model=LabelPrintResponse)
async def print_product_labels(
    body: LabelPrintRequest,
    current: CurrentUser = Depends(require_permission("labels.print")),
    session: AsyncSession = Depends(get_db),
) -> LabelPrintResponse:
    settings = await label_templates_service.get_label_settings(session, current.company_id)
    # The Print Service renders its cached template and draws barcode/QR itself, so send raw fields only.
    template, rows, quantities = await _load_label_rows(
        session,
        current,
        body,
        settings=settings,
        expand_copies=False,
        raw=True,
        include_barcode_src=False,
        include_qr_src=False,
    )
    configured_name = settings["print"]["printer_name"]
    active_engine = settings["print"].get("engine") or "html"
    is_bartender = active_engine == "bartender"
    bt_document = (
        (settings["print"].get("bartender") or {}).get("document")
        if is_bartender
        else None
    )
    requested_name = body.printer_name.strip() if isinstance(body.printer_name, str) else ""
    resolved_name, online_names = await gateway.resolve_label_printer(
        current.company_id,
        configured_name,
        body.station_id,
        required_engine=active_engine,
    )
    if requested_name:
        matched = matching_printer_name(online_names, requested_name)
        if matched is None and online_names:
            raise conflict(
                f'Label printer "{requested_name}" is not connected.',
                "LABEL_PRINTER_MISMATCH",
            )
        printer_name = matched or configured_name
    elif resolved_name is None and online_names:
        listed = ", ".join(online_names)
        raise conflict(
            f'Label printer "{configured_name}" is not on the connected Print Service. '
            f"Connected label printers: {listed}.",
            "LABEL_PRINTER_MISMATCH",
        )
    else:
        printer_name = resolved_name or configured_name
    if is_bartender or body.html_pages is None:
        pages: list[str | None] = [None] * len(rows)
    elif len(body.html_pages) != len(rows):
        raise bad_request("Label HTML count does not match products.", "INVALID_LABEL_HTML")
    else:
        pages = [label_templates_service.normalize_rendered_html(page) for page in body.html_pages]
    copies_by_product_id = body.copies_by_product_id or {}
    jobs = []
    for product_id, row, page, quantity in zip(_label_product_ids(body), rows, pages, quantities):
        if body.use_warehouse_quantity:
            copies = quantity
        else:
            copies = copies_by_product_id.get(product_id, body.copies)
        if copies < 1:
            continue
        jobs.append(
            build_print_job(
                template_id=template["id"],
                printer_name=printer_name,
                copies=copies,
                data=row,
                html=None if is_bartender else page,
                engine="bartender" if is_bartender else None,
                document=bt_document if is_bartender else None,
            )
        )
    if not jobs:
        raise bad_request(
            "No labels to print for the selected warehouse quantity.",
            "NO_LABEL_QUANTITY",
        )
    job_ids, delivered = await gateway.enqueue(
        session,
        company_id=current.company_id,
        printer_name=printer_name,
        station_id=body.station_id,
        jobs=jobs,
    )
    return LabelPrintResponse(
        job_ids=job_ids,
        delivered=delivered,
        pending=len(job_ids) - delivered,
    )


def _stock_quantity(product: dict) -> int:
    try:
        stock = float(product.get("stock") or 0)
    except (TypeError, ValueError):
        stock = 0.0
    if stock < 1:
        return 0
    return min(99, int(stock))


def _label_product_ids(body: LabelRenderRequest | LabelPrintRequest) -> list[int]:
    return [product_id for product_id in dict.fromkeys(body.product_ids) if product_id > 0]


def _option_id(option: Any) -> int | None:
    if not isinstance(option, dict):
        return None
    option_id = option.get("id")
    return option_id if isinstance(option_id, int) and option_id > 0 else None


async def _resolve_label_catalog_defaults(
    session: AsyncSession,
    current: CurrentUser,
    warehouse_id: int | None,
    price_type_id: int | None,
) -> dict[str, Any]:
    """Stored defaults plus overrides, calling REGOS only for a non-default price type or missing currency."""
    stored = await regos_defaults_service.get_effective_stored_regos_defaults(
        session, current.id, current.company_id
    )
    await regos_defaults_service.assert_catalog_scope_allowed(
        session,
        current.company_id,
        current.id,
        current.permissions,
        warehouse_id=warehouse_id,
        price_type_id=price_type_id,
        defaults=stored,
    )
    resolved = dict(stored)
    # Labels only need the stock id for item/getext (never the warehouse firm).
    if warehouse_id is not None and warehouse_id != _option_id(stored.get("warehouse")):
        resolved["warehouse"] = {"id": warehouse_id, "name": ""}
    if price_type_id is not None and price_type_id != _option_id(stored.get("price_type")):
        price_type, currency = await regos_defaults_service._resolve_price_type_reference(
            session, current.company_id, price_type_id
        )
        resolved["price_type"] = price_type
        resolved["currency"] = currency
    elif _option_id(resolved.get("price_type")) and not _option_id(resolved.get("currency")):
        _price_type, currency = await regos_defaults_service._resolve_price_type_reference(
            session, current.company_id, _option_id(resolved.get("price_type"))
        )
        resolved["currency"] = currency
    return resolved


async def _load_label_rows(
    session: AsyncSession,
    current: CurrentUser,
    body: LabelRenderRequest | LabelPrintRequest,
    settings: dict | None = None,
    *,
    expand_copies: bool,
    raw: bool = False,
    include_barcode_src: bool | None = None,
    include_qr_src: bool | None = None,
    custom_variables: list[dict[str, Any]] | None = None,
    apply_custom_variables: bool = True,
) -> tuple[dict, list[dict[str, str]], list[int]]:
    if settings is None:
        settings = await label_templates_service.get_label_settings(session, current.company_id)
    template = label_templates_service.find_template(settings, body.template_id)
    template_html = template.get("html") or ""
    if include_barcode_src is None:
        include_barcode_src = "barcode_src" in template_html
    if include_qr_src is None:
        include_qr_src = "qr_src" in template_html
    product_ids = _label_product_ids(body)
    defaults = await _resolve_label_catalog_defaults(
        session, current, body.warehouse_id, body.price_type_id
    )
    products = await regos_products_service.get_products_by_ids(
        session,
        current.company_id,
        current.id,
        product_ids,
        defaults=defaults,
    )
    if len(products) != len(product_ids):
        raise bad_request("One or more products could not be loaded.", "LABEL_PRODUCTS_NOT_FOUND")
    currency = label_render.currency_label(defaults.get("currency"))
    if custom_variables is None:
        custom_variables = settings.get("custom_variables") or []
    uses_price_log = (
        "current_price" in template_html
        or "old_price" in template_html
        or _bartender_uses_price_log(settings)
        or label_custom_vars.references_price_log(custom_variables)
    )
    price_logs = (
        await fetch_item_price_logs(session, current.company_id, product_ids, body.price_type_id)
        if body.price_type_id and uses_price_log
        else {}
    )
    by_id = {int(product["regos_item_id"]): product for product in products}
    ordered = [by_id[product_id] for product_id in product_ids]
    quantities = [_stock_quantity(product) for product in ordered]
    use_warehouse_quantity = bool(getattr(body, "use_warehouse_quantity", False))
    if expand_copies:
        if use_warehouse_quantity:
            repeats = [max(0, quantity) for quantity in quantities]
        else:
            repeats = [body.copies for _ in ordered]
    else:
        repeats = [1 for _ in ordered]
    product_rows = [
        label_render.label_fields_from_product(
            product,
            currency,
            price_logs.get(int(product["regos_item_id"])),
            include_barcode_src=include_barcode_src,
            include_qr_src=include_qr_src,
        )
        for product in ordered
    ]
    if apply_custom_variables:
        await label_custom_vars.apply_custom_variables(custom_variables, product_rows)
    if not raw:
        product_rows = [label_render.escape_label_row(row) for row in product_rows]
    rows = [
        dict(row)
        for row, repeat in zip(product_rows, repeats)
        for _ in range(repeat)
    ]
    return template, rows, quantities


def _bartender_uses_price_log(settings: dict[str, Any]) -> bool:
    print_cfg = settings.get("print") or {}
    if print_cfg.get("engine") != "bartender":
        return False
    bt = print_cfg.get("bartender") or {}
    doc_name = str(bt.get("document") or "").strip().casefold()
    docs = bt.get("documents") or []
    target = (
        next(
            (
                item
                for item in docs
                if str(item.get("name") or "").strip().casefold() == doc_name
            ),
            None,
        )
        if doc_name
        else (docs[0] if docs else None)
    )
    if not isinstance(target, dict):
        return False
    sources = {str(src).strip().casefold() for src in (target.get("data_sources") or [])}
    return "current_price" in sources or "old_price" in sources

