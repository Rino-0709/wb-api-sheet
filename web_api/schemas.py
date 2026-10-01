from __future__ import annotations

from datetime import date, datetime
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

REVISION = "web-2026-09-27"
PROFILE = "readonly-pilot-2026-10-01"
T = TypeVar("T")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Meta(BaseModel):
    request_id: str
    contract_revision: str = REVISION
    implementation_profile: str = PROFILE


class Envelope(BaseModel, Generic[T]):
    data: T
    meta: Meta


class FieldError(BaseModel):
    pointer: str
    code: str
    message: str


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str
    retryable: bool
    field_errors: list[FieldError]
    retry_after_seconds: int | None = None


class ErrorEnvelope(BaseModel):
    error: ErrorDetail


class Page(BaseModel, Generic[T]):
    items: list[T]
    next_cursor: str | None = None
    total: int | None = None


class Period(StrictModel):
    date_from: date
    date_to: date

    @model_validator(mode="after")
    def valid_range(self) -> "Period":
        if self.date_to < self.date_from or (self.date_to - self.date_from).days >= 366:
            raise ValueError("Period must be ordered and contain 1..366 days")
        return self


class Filters(StrictModel):
    product_ids: list[str] = Field(default_factory=list, max_length=100)
    variant_ids: list[str] = Field(default_factory=list, max_length=100)
    brand_ids: list[str] = Field(default_factory=list, max_length=100)
    category_ids: list[str] = Field(default_factory=list, max_length=100)
    group_ids: list[str] = Field(default_factory=list, max_length=100)
    active: Literal["all", "true", "false"] = "all"
    search: str = Field(default="", max_length=200)


class ReportInput(StrictModel):
    kind: Literal["overview", "rnp", "prices", "marketing"] = "overview"
    cabinet_ids: list[str] = Field(min_length=1, max_length=10)
    period: Period
    comparison_period: Period | None = None
    filters: Filters = Field(default_factory=Filters)
    metric_codes: list[str] | None = Field(default=None, min_length=1, max_length=128)
    group_by: list[Literal["cabinet", "product", "date"]] = Field(
        default_factory=lambda: ["product"], min_length=1, max_length=1
    )
    granularity: Literal["day", "week", "month"] = "day"


class FacetInput(StrictModel):
    cabinet_ids: list[str] = Field(min_length=1, max_length=10)
    filters: Filters = Field(default_factory=Filters)
    facet: Literal["brand", "category", "product"]
    search: str = Field(default="", max_length=200)
    cursor: str | None = None
    limit: int = Field(default=50, ge=1, le=200)


class Option(BaseModel):
    id: str
    label: str


class Cell(BaseModel):
    value: str | int | None
    status: Literal["complete", "partial", "missing", "not_applicable", "restricted", "stale"]
    reason: str | None = None
    as_of: str | None = None
    maturity: Literal["final", "maturing", "unknown"] | None = None


class Cabinet(BaseModel):
    id: str
    version: int = 1
    created_at: datetime
    updated_at: datetime
    name: str
    seller_id: str
    status: Literal["active", "paused"]
    linked_sheet: dict | None


class Product(BaseModel):
    id: str
    version: int = 1
    created_at: datetime
    updated_at: datetime
    cabinet_id: str
    nm_id: str
    seller_article: str
    title: str
    image_url: str | None = None
    brand: Option | None
    category: Option | None
    active: bool | None = None
    group_ids: list[str] = Field(default_factory=list)
    variant_count: int | None = None
    current_unit_cost: Cell
    source_status: str = "observed_in_funnel"


class MetricDefinition(BaseModel):
    code: str
    title: str
    unit: str
    scale: int
    aggregation: str
    description: str
    formula_description: str
    source_datasets: list[str]
    allowed_dimensions: list[str]
    required_actions: list[str]
    date_basis: str
    calculation_version: str
    availability: Literal["available", "not_ready"]


class DatasetCoverage(BaseModel):
    dataset: str
    cabinet_id: str
    available_from: date | None
    available_to: date | None
    last_success_at: datetime | None
    complete_through: date | None = None
    status: Literal["complete", "partial", "missing", "stale", "restricted"]
    missing_periods: list[Period] = Field(default_factory=list)
    possibly_incomplete: bool = True
    reason: str | None
    next_attempt_at: datetime | None = None


class Report(BaseModel):
    id: str
    kind: str
    status: Literal["ready"] = "ready"
    input: ReportInput
    data_version: str
    calculation_version: str
    expires_at: datetime
    job_id: None = None
    error: None = None
    coverage: list[DatasetCoverage]


class Dimension(BaseModel):
    key: str
    id: str
    label: str


class ReportRow(BaseModel):
    id: str
    dimensions: list[Dimension]
    cells: dict[str, Cell]
    comparison_cells: dict[str, Cell] | None = None
    change_cells: dict[str, dict[str, Cell]] | None = None
    drilldown_available: bool = False


class ReportSummary(BaseModel):
    cells: dict[str, Cell]
    comparison_cells: dict[str, Cell] | None = None
    change_cells: dict[str, dict[str, Cell]] | None = None
    top_products: list[ReportRow]
    issues: list[dict]


class SeriesPoint(BaseModel):
    bucket: str
    label: str
    cells: dict[str, Cell]
