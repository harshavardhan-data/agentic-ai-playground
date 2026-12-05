from models.tool_input_schemas import DataFrameProfileInput
from models.tool_context import ToolContext
from tools.registry import registry
import pandas as pd
import math
from models.data_profiling_schemas import DataProfileResult,ColumnProfile,QualityIssue



# 1. Main profiler (pure implementation)
def profile_dataframe(df: pd.DataFrame) -> DataProfileResult:

    row_count, col_count = df.shape

    # Shared calculations
    null_counts = df.isna().sum()
    unique_counts = df.nunique(dropna=True)
    non_null_counts = df.count()

    total_null_count = int(null_counts.sum())
    duplicate_row_count = int(df.duplicated().sum())

    # Vectorized numeric statistics
    numeric_cols = [
        c for c in df.columns if _is_true_numeric(df[c])
    ]

    # numeric_df = df[numeric_cols]

    # numeric_stats = (
    #     numeric_df.describe(percentiles=[0.25, 0.90]).T
    #     if numeric_cols else None
    # )

    columns: list[ColumnProfile] = []

    for col in df.columns:
        series = df[col]

        null_count = int(null_counts[col])
        non_null_count = int(non_null_counts[col])
        unique_count = int(unique_counts[col])

        null_pct = (
            round(null_count / row_count * 100, 2)
            if row_count else 0.0
        )

        profile = ColumnProfile(
            name=str(col),
            dtype=str(series.dtype),
            null_count=null_count,
            null_pct=null_pct,
            unique_count=unique_count,
        )

        if col in numeric_cols:
            # stats = numeric_stats.loc[col]

            # profile.min = _safe_float(stats["min"])
            # profile.max = _safe_float(stats["max"])
            # profile.mean = _safe_float(stats["mean"])
            # profile.median = _safe_float(stats["median"])
            # profile.p25 = _safe_float(stats["25%"])
            # profile.p90 = _safe_float(stats["90%"])
            s = series.dropna()
            profile.min    = _safe_float(s.min())
            profile.max    = _safe_float(s.max())
            profile.mean   = _safe_float(s.mean())
            profile.median = _safe_float(s.median())
            profile.p25    = _safe_float(s.quantile(0.25))
            profile.p90    = _safe_float(s.quantile(0.90))

        elif 0 < unique_count <= 50:
            top = series.value_counts(dropna=True).head(5)
            profile.top_values = [
                (str(k), int(v)) for k, v in top.items()
            ]

        profile.quality_audit = _compute_column_quality_flags(
            series=series,
            profile=profile,
            row_count=row_count
        )
        _check_unparsed_datetime(df,profile)
        columns.append(profile)

    return DataProfileResult(
        row_count=row_count,
        col_count=col_count,
        columns=columns,
        total_null_count=total_null_count,
        duplicate_row_count=duplicate_row_count,
    )


# 2. Registered tool wrapper
# Registry wraps the returned DataProfileResult into ToolExecutionResult.

@registry.register(scope="data",input_schema=DataFrameProfileInput)
def profile_dataset(__context: ToolContext) -> DataProfileResult:

    df = __context.session.sandbox_state.get("df")

    if df is None:
        raise ValueError("No DataFrame Loaded in the current session")

    return profile_dataframe(df)


def _safe_float(v: object) -> float | None:
    if v is None or pd.isna(v):
        return None
    val = float(v)
    return None if math.isnan(val) or math.isinf(val) else val


def _check_unparsed_datetime(
    df: pd.DataFrame,
    profile: ColumnProfile,
    sample_size: int = 1000,
) -> None:

    DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y-%m-%d %H:%M:%S",
    "%d-%m-%Y",
    "%d/%m/%Y",
    )
    if "datetime" in profile.dtype:
        return

    series = df[profile.name]
    if not (
        pd.api.types.is_string_dtype(series)
        or "object" in profile.dtype
        or "string" in profile.dtype
    ):
        return

    sample = series.dropna().head(sample_size)
    if sample.empty:
        return

    for fmt in DATE_FORMATS:
        parsed = pd.to_datetime(sample, format=fmt, errors="coerce")
        if float(parsed.notna().mean()) > 0.9:
            profile.quality_audit.append(
                QualityIssue(
                    type="wrong_dtype",
                    severity="info",
                    detail=f"Stored as {profile.dtype}, but matches format {fmt}.",
                )
            )
            return

def _is_true_numeric(series: pd.Series) -> bool:
    return pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series)


def _compute_column_quality_flags(series: pd.Series, profile: ColumnProfile, row_count: int) -> list[QualityIssue]:
    issues: list[QualityIssue] = []
    positive_metric_keywords = ("price", "revenue", "amount", "count")
    is_num = _is_true_numeric(series)

    if profile.null_pct > 50:
        issues.append(QualityIssue(
            type="high_nulls",
            severity="warning",
            detail=f"Null percentage is {profile.null_pct}% (greater than 50%).",
        ))
    elif profile.null_pct > 20:
        issues.append(QualityIssue(
            type="high_nulls",
            severity="info",
            detail=f"Null percentage is {profile.null_pct}% (greater than 20%).",
        ))

    if profile.unique_count == 1:
        issues.append(QualityIssue(
            type="constant_column",
            severity="info",
            detail="Column contains only a single unique value.",
        ))

    if not is_num and row_count > 0 and profile.unique_count > (0.8 * row_count):
        issues.append(QualityIssue(
            type="high_cardinality",
            severity="info",
            detail=f"High cardinality: {profile.unique_count} unique values out of {row_count} rows.",
        ))

    if is_num and any(kw in profile.name.lower() for kw in positive_metric_keywords):
        if (series.dropna() < 0).any():
            issues.append(QualityIssue(
                type="negative_in_positive_metric",
                severity="warning",
                detail="Column name implies a positive metric, but contains negative values.",
            ))

    return issues