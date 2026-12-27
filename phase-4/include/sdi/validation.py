"""Row-level validation rules applied at ingestion (before rows enter the ODS).

Rules from the Phase-1 spec: price > 0, valid dates, non-null SKU IDs - plus non-null business keys
for every domain.  Each rule returns a boolean Series (True = row violates the rule).
"""
from __future__ import annotations

import pandas as pd

from sdi.domains import Domain

MIN_DATE, MAX_DATE = pd.Timestamp("2022-01-01"), pd.Timestamp("2030-12-31")


def _blank(s: pd.Series) -> pd.Series:
    return s.isna() | (s.astype(str).str.strip() == "")


def _bad_date(s: pd.Series, fmt: str | None = None) -> pd.Series:
    d = pd.to_datetime(s.astype(str).str[:10], format="%Y-%m-%d", errors="coerce")
    return d.isna() | (d < MIN_DATE) | (d > MAX_DATE)


def _not_positive(s: pd.Series) -> pd.Series:
    v = pd.to_numeric(s, errors="coerce")
    return v.isna() | (v <= 0)


def _negative(s: pd.Series) -> pd.Series:
    v = pd.to_numeric(s, errors="coerce")
    return v.isna() | (v < 0)


def _outside(s: pd.Series, lo: float, hi: float) -> pd.Series:
    v = pd.to_numeric(s, errors="coerce")
    return v.isna() | (v < lo) | (v > hi)


def rules_for(domain: Domain) -> list[tuple[str, callable]]:
    rules: list[tuple[str, callable]] = [
        (f"null {c}", (lambda df, c=c: _blank(df[c]))) for c in domain.required
    ]
    if domain.code == "05":
        rules += [
            ("invalid SalesDate", lambda df: _bad_date(df["SalesDate"])),
            ("UnitRetailPriceUSD <= 0", lambda df: _not_positive(df["UnitRetailPriceUSD"])),
            ("QuantitySoldPacks <= 0", lambda df: _not_positive(df["QuantitySoldPacks"])),
            ("MedicineID not SKU pattern", lambda df: ~df["MedicineID"].astype(str).str.match(r"^MED\d{3}$")),
        ]
    elif domain.code == "06":
        rules += [
            ("invalid DemandMonth", lambda df: _bad_date(df["DemandMonth"])),
            ("ForecastDemandPacks < 0", lambda df: _negative(df["ForecastDemandPacks"])),
            ("MedicineID not SKU pattern", lambda df: ~df["MedicineID"].astype(str).str.match(r"^MED\d{3}$")),
        ]
    elif domain.code == "04":       # Phase 2: warehouse lot snapshots
        rules += [
            ("invalid SnapshotDate", lambda df: _bad_date(df["SnapshotDate"])),
            ("invalid BatchExpiryDate", lambda df: _bad_date(df["BatchExpiryDate"])),
            ("ClosingQuantityPacks < 0", lambda df: _negative(df["ClosingQuantityPacks"])),
            ("MedicineID not SKU pattern", lambda df: ~df["MedicineID"].astype(str).str.match(r"^MED\d{3}$")),
            ("WarehouseID not WH pattern", lambda df: ~df["WarehouseID"].astype(str).str.match(r"^WH\d{3}$")),
        ]
    elif domain.code == "02":
        rules += [
            ("invalid OrderDate", lambda df: _bad_date(df["OrderDate"])),
            ("ReleasedQuantityPacks < 0", lambda df: _negative(df["ReleasedQuantityPacks"])),
        ]
    elif domain.code == "03":
        rules += [
            ("invalid DispatchDate", lambda df: _bad_date(df["DispatchDate"])),
            ("ReceivedQuantityPacks < 0", lambda df: _negative(df["ReceivedQuantityPacks"])),
        ]
    elif domain.code == "07":       # Phase 3: sensor telemetry
        rules += [
            ("invalid EventTimestampUTC", lambda df: _bad_date(df["EventTimestampUTC"])),
            ("TemperatureC not a plausible number", lambda df: _outside(df["TemperatureC"], -40, 60)),
            ("RelativeHumidityPct outside 0-100", lambda df: _outside(df["RelativeHumidityPct"], 0, 100)),
        ]
    elif domain.code == "01":
        rules += [
            ("RecommendedRetailPriceUSD <= 0", lambda df: _not_positive(df["RecommendedRetailPriceUSD"])),
            ("WholesalePriceUSD <= 0", lambda df: _not_positive(df["WholesalePriceUSD"])),
        ]
    return rules


def validate(df: pd.DataFrame, domain: Domain) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Returns (valid_rows, rejected_rows_with_reason)."""
    reasons = pd.Series("", index=df.index, dtype=object)
    for name, fn in rules_for(domain):
        hit = fn(df)
        reasons = reasons.where(~hit | (reasons != ""), name)
    bad = reasons != ""
    rejected = df[bad].copy()
    rejected["_reason"] = reasons[bad]
    return df[~bad], rejected
