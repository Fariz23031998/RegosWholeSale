from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_current_user, require_any_permission, require_permission
from app.database import get_db
from app.schemas.featured import FeaturedProductMutationResponse, FeaturedProductsResponse
from app.schemas.pos import (
    PosSettingsPatchRequest,
    PosSettingsResponse,
    UserPosSettingsPatchRequest,
    UserPosSettingsResponse,
)
from app.schemas.label_templates import (
    LabelCustomVariablesPatchRequest,
    LabelPrintPatchRequest,
    LabelTemplatesPatchRequest,
    LabelTemplatesResponse,
    UserLabelPrintPatchRequest,
    UserLabelPrintSettingsResponse,
)
from app.schemas.receipt_templates import (
    ReceiptPrintPatchRequest,
    ReceiptTemplatesPatchRequest,
    ReceiptTemplatesResponse,
    UserDocumentPrintPatchRequest,
    UserDocumentPrintSettingsResponse,
)
from app.schemas.exchange_rate_sync import (
    ExchangeRateFormulaPreviewRequest,
    ExchangeRateFormulaPreviewResponse,
    ExchangeRateSyncPatchRequest,
    ExchangeRateSyncResponse,
    ExchangeRateSyncRunResponse,
    ExchangeRateSyncSettings,
)
from app.schemas.settings import (
    RegosDefaultsPatchRequest,
    RegosDefaultsResponse,
    SettingsPatchRequest,
    SettingsResponse,
)
from app.services import featured_products as featured_products_service
from app.services import exchange_rate_sync as exchange_rate_sync_service
from app.services import pos_settings as pos_settings_service
from app.services import label_templates as label_templates_service
from app.services import user_document_print as user_document_print_service
from app.services import user_label_print as user_label_print_service
from app.services import receipt_templates as receipt_templates_service
from app.services import regos_defaults as regos_defaults_service
from app.services import settings as settings_service
from app.core.exceptions import forbidden
from app.services.permissions import CATALOG_FILTER_PERMISSIONS, get_user_with_permissions
from app.services.print_gateway import gateway
from app.services.settings_change import notify_settings_updated

router = APIRouter(tags=["settings"])


@router.get("/company/settings", response_model=SettingsResponse)
async def get_company_settings(
    current: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> SettingsResponse:
    data = await settings_service.get_company_settings(session, current.company_id)
    return SettingsResponse(settings=data)


@router.patch("/company/settings", response_model=SettingsResponse)
async def patch_company_settings(
    body: SettingsPatchRequest,
    current: CurrentUser = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_db),
) -> SettingsResponse:
    data = await settings_service.patch_company_settings(
        session, current.company_id, body.settings
    )
    return SettingsResponse(settings=data)


@router.get("/company/settings/regos-defaults", response_model=RegosDefaultsResponse)
async def get_company_regos_defaults(
    current: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> RegosDefaultsResponse:
    defaults = await regos_defaults_service.get_enriched_regos_defaults(session, current.company_id)
    return RegosDefaultsResponse(defaults=defaults)


@router.patch("/company/settings/regos-defaults", response_model=RegosDefaultsResponse)
async def patch_company_regos_defaults(
    body: RegosDefaultsPatchRequest,
    current: CurrentUser = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_db),
) -> RegosDefaultsResponse:
    defaults = await regos_defaults_service.patch_regos_defaults(
        session,
        current.company_id,
        body.model_dump(exclude_unset=True),
    )
    await notify_settings_updated(session, 
        current.company_id,
        scope="company",
        namespace="regos_defaults",
    )
    return RegosDefaultsResponse(defaults=defaults)


@router.get("/me/settings", response_model=SettingsResponse)
async def get_my_settings(
    current: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> SettingsResponse:
    data = await settings_service.get_user_settings(session, current.id)
    return SettingsResponse(settings=data)


@router.patch("/me/settings", response_model=SettingsResponse)
async def patch_my_settings(
    body: SettingsPatchRequest,
    current: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> SettingsResponse:
    user = await get_user_with_permissions(session, current.id)
    if not user:
        from app.core.exceptions import not_found

        raise not_found("User not found")
    data = await settings_service.patch_user_settings(session, user, body.settings)
    return SettingsResponse(settings=data)


@router.get("/me/settings/regos-defaults", response_model=RegosDefaultsResponse)
async def get_my_regos_defaults(
    current: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> RegosDefaultsResponse:
    defaults = await regos_defaults_service.get_effective_enriched_regos_defaults(
        session, current.id, current.company_id
    )
    return RegosDefaultsResponse(defaults=defaults)


@router.patch("/me/settings/regos-defaults", response_model=RegosDefaultsResponse)
async def patch_my_regos_defaults(
    body: RegosDefaultsPatchRequest,
    current: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> RegosDefaultsResponse:
    patch = body.model_dump(exclude_unset=True)
    for field, code in CATALOG_FILTER_PERMISSIONS.items():
        if field in patch and not current.has(code):
            raise forbidden(f"Missing permission: {code}", "FORBIDDEN")
    user = await get_user_with_permissions(session, current.id)
    if not user:
        from app.core.exceptions import not_found

        raise not_found("User not found")
    defaults = await regos_defaults_service.patch_user_regos_defaults(
        session,
        user,
        patch,
    )
    await notify_settings_updated(session, 
        current.company_id,
        scope="employee",
        namespace="regos_defaults",
        user_id=current.id,
    )
    return RegosDefaultsResponse(defaults=defaults)


@router.get("/me/settings/pos", response_model=UserPosSettingsResponse)
async def get_my_pos_settings(
    current: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> UserPosSettingsResponse:
    settings = await pos_settings_service.get_effective_pos_settings(
        session, current.id, current.company_id
    )
    return UserPosSettingsResponse(settings=settings)


@router.patch("/me/settings/pos", response_model=UserPosSettingsResponse)
async def patch_my_pos_settings(
    body: UserPosSettingsPatchRequest,
    current: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> UserPosSettingsResponse:
    user = await get_user_with_permissions(session, current.id)
    if not user:
        from app.core.exceptions import not_found

        raise not_found("User not found")
    settings = await pos_settings_service.patch_user_pos_settings(
        session,
        user,
        body.model_dump(exclude_unset=True),
    )
    await notify_settings_updated(session, 
        current.company_id,
        scope="employee",
        namespace="pos",
        user_id=current.id,
    )
    return UserPosSettingsResponse(settings=settings)


@router.get("/company/settings/pos", response_model=PosSettingsResponse)
async def get_company_pos_settings(
    current: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> PosSettingsResponse:
    settings = await pos_settings_service.get_pos_settings(session, current.company_id)
    return PosSettingsResponse(settings=settings)


@router.patch("/company/settings/pos", response_model=PosSettingsResponse)
async def patch_company_pos_settings(
    body: PosSettingsPatchRequest,
    current: CurrentUser = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_db),
) -> PosSettingsResponse:
    settings = await pos_settings_service.patch_pos_settings(
        session,
        current.company_id,
        body.model_dump(exclude_unset=True),
    )
    await notify_settings_updated(session, 
        current.company_id,
        scope="company",
        namespace="pos",
    )
    return PosSettingsResponse(settings=settings)


@router.get("/company/settings/receipt-templates", response_model=ReceiptTemplatesResponse)
async def get_company_receipt_templates(
    current: CurrentUser = Depends(
        require_any_permission("documents.print", "settings.manage")
    ),
    session: AsyncSession = Depends(get_db),
) -> ReceiptTemplatesResponse:
    settings = await receipt_templates_service.get_receipt_templates(
        session, current.company_id
    )
    return ReceiptTemplatesResponse(settings=settings)


@router.patch("/company/settings/receipt-templates", response_model=ReceiptTemplatesResponse)
async def patch_company_receipt_templates(
    body: ReceiptTemplatesPatchRequest,
    current: CurrentUser = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_db),
) -> ReceiptTemplatesResponse:
    settings = await receipt_templates_service.patch_receipt_templates(
        session,
        current.company_id,
        body.model_dump(exclude_unset=True),
    )
    label_settings = await label_templates_service.get_label_settings(
        session, current.company_id
    )
    await gateway.broadcast_templates(
        current.company_id,
        [
            *label_templates_service.protocol_templates(label_settings),
            *receipt_templates_service.protocol_templates(settings),
        ],
    )
    await notify_settings_updated(session, 
        current.company_id,
        scope="company",
        namespace="receipt_templates",
    )
    return ReceiptTemplatesResponse(settings=settings)


@router.patch("/company/settings/receipt-print", response_model=ReceiptTemplatesResponse)
async def patch_company_receipt_print(
    body: ReceiptPrintPatchRequest,
    current: CurrentUser = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_db),
) -> ReceiptTemplatesResponse:
    settings = await receipt_templates_service.patch_receipt_print(
        session,
        current.company_id,
        body.model_dump(exclude_unset=True),
    )
    await notify_settings_updated(
        session,
        current.company_id,
        scope="company",
        namespace="receipt_templates",
    )
    return ReceiptTemplatesResponse(settings=settings)


@router.get("/me/settings/document-print", response_model=UserDocumentPrintSettingsResponse)
async def get_my_document_print_settings(
    current: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> UserDocumentPrintSettingsResponse:
    settings = await user_document_print_service.get_effective_user_document_print(
        session, current.id, current.company_id
    )
    return UserDocumentPrintSettingsResponse(settings=settings)


@router.patch("/me/settings/document-print", response_model=UserDocumentPrintSettingsResponse)
async def patch_my_document_print_settings(
    body: UserDocumentPrintPatchRequest,
    current: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> UserDocumentPrintSettingsResponse:
    user = await get_user_with_permissions(session, current.id)
    if not user:
        from app.core.exceptions import not_found

        raise not_found("User not found")
    settings = await user_document_print_service.patch_user_document_print(
        session,
        user,
        body.model_dump(),
    )
    await notify_settings_updated(
        session,
        current.company_id,
        scope="employee",
        namespace="document_print",
        user_id=current.id,
    )
    return UserDocumentPrintSettingsResponse(settings=settings)


@router.get("/company/settings/label-templates", response_model=LabelTemplatesResponse)
async def get_company_label_templates(
    current: CurrentUser = Depends(
        require_any_permission(
            "labels.print",
            "settings.manage",
            "labels.manage_own_print_settings",
            "labels.manage_print_settings",
        )
    ),
    session: AsyncSession = Depends(get_db),
) -> LabelTemplatesResponse:
    settings = await label_templates_service.get_label_settings(session, current.company_id)
    return LabelTemplatesResponse(settings=settings)


@router.patch("/company/settings/label-templates", response_model=LabelTemplatesResponse)
async def patch_company_label_templates(
    body: LabelTemplatesPatchRequest,
    current: CurrentUser = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_db),
) -> LabelTemplatesResponse:
    settings = await label_templates_service.patch_label_templates(
        session,
        current.company_id,
        body.model_dump(exclude_unset=True),
    )
    receipt_settings = await receipt_templates_service.get_receipt_templates(
        session, current.company_id
    )
    await gateway.broadcast_templates(
        current.company_id,
        [
            *label_templates_service.protocol_templates(settings),
            *receipt_templates_service.protocol_templates(receipt_settings),
        ],
    )
    await notify_settings_updated(
        session,
        current.company_id,
        scope="company",
        namespace="label_templates",
    )
    return LabelTemplatesResponse(settings=settings)


@router.patch("/company/settings/label-print", response_model=LabelTemplatesResponse)
async def patch_company_label_print(
    body: LabelPrintPatchRequest,
    current: CurrentUser = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_db),
) -> LabelTemplatesResponse:
    settings = await label_templates_service.patch_label_print(
        session,
        current.company_id,
        body.model_dump(exclude_unset=True),
    )
    await notify_settings_updated(
        session,
        current.company_id,
        scope="company",
        namespace="label_print",
    )
    return LabelTemplatesResponse(settings=settings)


@router.patch("/company/settings/label-custom-variables", response_model=LabelTemplatesResponse)
async def patch_company_label_custom_variables(
    body: LabelCustomVariablesPatchRequest,
    current: CurrentUser = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_db),
) -> LabelTemplatesResponse:
    settings = await label_templates_service.patch_label_custom_variables(
        session,
        current.company_id,
        [item.model_dump() for item in body.custom_variables],
    )
    await notify_settings_updated(
        session,
        current.company_id,
        scope="company",
        namespace="label_templates",
    )
    return LabelTemplatesResponse(settings=settings)


@router.get("/me/settings/label-print", response_model=UserLabelPrintSettingsResponse)
async def get_my_label_print_settings(
    current: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> UserLabelPrintSettingsResponse:
    settings = await user_label_print_service.get_effective_user_label_print(
        session, current.id, current.company_id
    )
    return UserLabelPrintSettingsResponse(settings=settings)


@router.patch("/me/settings/label-print", response_model=UserLabelPrintSettingsResponse)
async def patch_my_label_print_settings(
    body: UserLabelPrintPatchRequest,
    current: CurrentUser = Depends(
        require_any_permission(
            "labels.manage_own_print_settings",
            "labels.manage_print_settings",
        )
    ),
    session: AsyncSession = Depends(get_db),
) -> UserLabelPrintSettingsResponse:
    user = await get_user_with_permissions(session, current.id)
    if not user:
        from app.core.exceptions import not_found

        raise not_found("User not found")
    settings = await user_label_print_service.patch_user_label_print(
        session,
        user,
        body.model_dump(),
    )
    await notify_settings_updated(
        session,
        current.company_id,
        scope="employee",
        namespace="label_print",
        user_id=current.id,
    )
    return UserLabelPrintSettingsResponse(settings=settings)


@router.get("/company/settings/exchange-rate-sync", response_model=ExchangeRateSyncResponse)
async def get_company_exchange_rate_sync_settings(
    current: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> ExchangeRateSyncResponse:
    settings = await exchange_rate_sync_service.get_exchange_rate_sync_settings(
        session, current.company_id
    )
    return ExchangeRateSyncResponse(settings=ExchangeRateSyncSettings.model_validate(settings))


@router.patch("/company/settings/exchange-rate-sync", response_model=ExchangeRateSyncResponse)
async def patch_company_exchange_rate_sync_settings(
    body: ExchangeRateSyncPatchRequest,
    current: CurrentUser = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_db),
) -> ExchangeRateSyncResponse:
    settings = await exchange_rate_sync_service.patch_exchange_rate_sync_settings(
        session,
        current.company_id,
        body.model_dump(exclude_unset=True),
    )
    await notify_settings_updated(session, 
        current.company_id,
        scope="company",
        namespace="exchange_rate_sync",
    )
    return ExchangeRateSyncResponse(settings=ExchangeRateSyncSettings.model_validate(settings))


@router.post("/company/settings/exchange-rate-sync/run", response_model=ExchangeRateSyncRunResponse)
async def run_company_exchange_rate_sync(
    current: CurrentUser = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_db),
) -> ExchangeRateSyncRunResponse:
    result = await exchange_rate_sync_service.sync_exchange_rates_for_company(
        session,
        current.company_id,
        trigger="manual",
    )
    await session.commit()
    return ExchangeRateSyncRunResponse.model_validate(result)


@router.post(
    "/company/settings/exchange-rate-sync/preview",
    response_model=ExchangeRateFormulaPreviewResponse,
)
async def preview_company_exchange_rate_formula(
    body: ExchangeRateFormulaPreviewRequest,
    current: CurrentUser = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_db),
) -> ExchangeRateFormulaPreviewResponse:
    preview = await exchange_rate_sync_service.preview_exchange_rate_formula(
        session,
        current.company_id,
        formula=body.formula,
        currency_code=body.currency_code,
        sample_rate=body.sample_rate,
    )
    return ExchangeRateFormulaPreviewResponse.model_validate(preview)


@router.get("/me/featured-products", response_model=FeaturedProductsResponse)
async def get_my_featured_products(
    current: CurrentUser = Depends(require_permission("pos.access")),
    session: AsyncSession = Depends(get_db),
) -> FeaturedProductsResponse:
    product_ids = await featured_products_service.list_product_ids(session, current.id)
    return FeaturedProductsResponse(product_ids=product_ids)


@router.put("/me/featured-products/{product_id}", response_model=FeaturedProductMutationResponse)
async def add_my_featured_product(
    product_id: int,
    current: CurrentUser = Depends(require_permission("pos.access")),
    session: AsyncSession = Depends(get_db),
) -> FeaturedProductMutationResponse:
    if product_id <= 0:
        from app.core.exceptions import bad_request

        raise bad_request("Invalid product id.", "INVALID_PRODUCT_ID")
    product_ids = await featured_products_service.add_product(session, current.id, product_id)
    return FeaturedProductMutationResponse(product_ids=product_ids, featured=True)


@router.delete("/me/featured-products/{product_id}", response_model=FeaturedProductMutationResponse)
async def remove_my_featured_product(
    product_id: int,
    current: CurrentUser = Depends(require_permission("pos.access")),
    session: AsyncSession = Depends(get_db),
) -> FeaturedProductMutationResponse:
    if product_id <= 0:
        from app.core.exceptions import bad_request

        raise bad_request("Invalid product id.", "INVALID_PRODUCT_ID")
    product_ids = await featured_products_service.remove_product(session, current.id, product_id)
    return FeaturedProductMutationResponse(product_ids=product_ids, featured=False)
