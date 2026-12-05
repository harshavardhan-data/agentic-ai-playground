from pydantic import BaseModel,Field
from typing import Literal

class QualityIssue(BaseModel):
    type: str
    severity: Literal["info", "warning"]
    detail: str

class ColumnProfile(BaseModel):
    name: str
    dtype: str
    null_count: int
    null_pct: float
    unique_count: int
    # optional — only populated for numeric
    min: float | None = None
    max: float | None = None
    mean: float | None = None
    median: float | None = None
    p25:float | None = None
    p90:float | None = None
    # optional — only populated for low-cardinality categoricals
    top_values: list[tuple[str, int]] | None = None
    quality_audit: list[QualityIssue] = Field(default_factory=list)


class DataProfileResult(BaseModel):
    row_count: int
    col_count: int
    columns: list[ColumnProfile]
    total_null_count: int
    duplicate_row_count: int
    



