from typing import Literal

from pydantic import BaseModel, Field


class LabelPaper(BaseModel):
    width_mm: float = Field(gt=0, le=500)
    height_mm: float = Field(gt=0, le=500)
    orientation: Literal["portrait", "landscape"] = "portrait"


class LabelTemplateLogo(BaseModel):
    id: str
    name: str = Field(min_length=1, max_length=80)
    src: str
    max_width: int | None = None


class LabelTemplate(BaseModel):
    id: str
    name: str = Field(min_length=1, max_length=120)
    is_default: bool = False
    paper: LabelPaper
    html: str = ""
    css: str = ""
    logos: list[LabelTemplateLogo] = Field(default_factory=list)
    version: int = 1


class LabelPrintService(BaseModel):
    id: str
    name: str = Field(min_length=1, max_length=80)
    printer_name: str = Field(min_length=1, max_length=80)
    is_default: bool = False


class LabelBarTenderDocument(BaseModel):
    name: str
    data_sources: list[str] = Field(default_factory=list)


class LabelBarTenderSettings(BaseModel):
    version: str | None = None
    documents: list[LabelBarTenderDocument] = Field(default_factory=list)
    document: str | None = None
    station_id: str | None = None
    station_name: str | None = None
    reported_at: str | None = None


class LabelPrintSettings(BaseModel):
    printer_name: str
    token: str
    services: list[LabelPrintService] = Field(default_factory=list)
    engine: Literal["html", "bartender"] = "html"
    bartender: LabelBarTenderSettings = Field(default_factory=LabelBarTenderSettings)


class LabelCustomVariable(BaseModel):
    id: str = ""
    name: str = Field(min_length=1, max_length=40)
    code: str = Field(max_length=4_000)
    enabled: bool = True


class LabelTemplatesSettings(BaseModel):
    templates: list[LabelTemplate] = Field(default_factory=list)
    default_template_id: str | None = None
    print: LabelPrintSettings
    custom_variables: list[LabelCustomVariable] = Field(default_factory=list)


class LabelCustomVariablesPatchRequest(BaseModel):
    custom_variables: list[LabelCustomVariable] = Field(default_factory=list, max_length=30)


class LabelTemplatesResponse(BaseModel):
    settings: LabelTemplatesSettings


class LabelTemplatesPatchRequest(BaseModel):
    templates: list[LabelTemplate] | None = None
    default_template_id: str | None = None


class LabelPrintPatchRequest(BaseModel):
    printer_name: str | None = Field(default=None, max_length=80)
    regenerate_token: bool = False
    services: list[LabelPrintService] | None = None
    bartender_document: str | None = Field(default=None, max_length=160)


class UserLabelPrintSettings(BaseModel):
    template_id: str | None = None
    service_id: str | None = None
    printer_name: str | None = Field(default=None, max_length=80)
    method: Literal["service", "browser"] = "service"
    prompt_before_print: bool = True
    use_warehouse_quantity: bool = False


class UserLabelPrintSettingsResponse(BaseModel):
    settings: UserLabelPrintSettings


class UserLabelPrintPatchRequest(BaseModel):
    template_id: str | None = None
    service_id: str | None = None
    printer_name: str | None = Field(default=None, max_length=80)
    method: Literal["service", "browser"] = "service"
    prompt_before_print: bool = True
    use_warehouse_quantity: bool = False
