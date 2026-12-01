"""Data Oversampling Layer - synthesises new batch records for all 7 source files.

Method (see report section 2):
  * Refresh 0  = bootstrap: the 7 historical files (2023-2025) are dropped in the landing zone.
  * Refresh n  = one new calendar quarter of business (n=1 -> Q1-2026, n=2 -> Q2-2026 ...).
      - 05 Pharmacy sales : seasonal bootstrap - rows are resampled from the same calendar month of
        2024-2025, given new IDs / dates, and re-priced from the *current* master price list so that
        Gross = Qty x Price, Net = Gross - Discount, Tax = 6 % of Net, COGS = Qty x Wholesale,
        Margin = Net - COGS always hold.  Monthly volume = 15,000 x 1.08^t x seasonal index.
      - 06 Hospital demand: full 12 hospitals x medicines x 3 months grid, driven by the same month of
        2025 as template; stock is rolled forward (Opening(m) = Closing(m-1)), replenishment
        self-corrects toward target stock, unfulfilled demand / stockout days / service level are
        recomputed, so business identities stay true.
      - 01 Master data    : full snapshot with scenario changes (price rises, new SKU, supplier change)
        that exercise SCD Type-2 in the warehouse.
      - 02/03/04/07       : structural bootstrap of the same quarter of 2025, time-shifted, new IDs.
  * The last STREAM_SHARE_DAYS days of sales are not written to the Excel batch but to the stream
    buffer, from where the streaming DAG replays them as real-time POS events.
  * 0.3 % deliberately invalid rows are injected into the batch files so that the validation step
    (price > 0, valid dates, non-null SKU) has something to reject - visible on the DE dashboards.
"""
from __future__ import annotations

import json
import shutil
from datetime import date

import numpy as np
import pandas as pd

from sdi import config
from sdi.domains import DOMAINS

PROMO_PCT = {"LOYALTY5": 0.05, "ONLINE10": 0.10, "SEASON5": 0.05, "WELLNESS8": 0.08, "None": 0.0}
TAX_RATE = 0.06

# ----------------------------------------------------------------- business scenarios per refresh
SCENARIOS: dict[int, dict] = {
    1: {
        "label": "Q1-2026: list-price increase on 5 SKUs, HOSP005 adds 120 beds",
        "price_change": {"MED005": 1.06, "MED012": 1.05, "MED021": 1.07, "MED040": 1.04, "MED055": 1.06},
        "hospital_beds": {"HOSP005": 120},
        # Phase 2 (inventory mart): MRP over-plan floods Midwest DC; WMS change breaks FEFO picking at WH004
        "inventory": {"overstock": {"WH002": {"MED012": 2.6, "MED021": 2.6}},
                      "fefo_lapse": {"WH004": 0.18}},
    },
    2: {
        "label": "Q2-2026: launch of cold-chain SKU MED064, Semaglutide supply shortage, PHR030 relocates",
        "new_medicine": {
            "template": "MED007", "MedicineID": "MED064", "InternalSKU": "SKU-01-0064",
            "GenericName": "Insulin Degludec", "FictionalBrandName": "ClariInsulin64",
            "RecommendedRetailPriceUSD": 54.60, "WholesalePriceUSD": 41.30, "UnitManufacturingCostUSD": 10.40,
            "launch_share": 0.40,
        },
        "supplier_change": {"MED009": "SUP012"},
        "pharmacy_relocation": {"PHR030": ("Austin", "TX")},
        "shortage": {"MED009": {"demand_uplift": 1.35, "supply_cap": 0.72}},
        # Phase 2: Semaglutide inbound cut (stockouts), MED064 lots at the cold-chain hub,
        # a near-expiry wave of 2-8 C lots at WH006 (expiry pulled forward by a supplier recall notice)
        "inventory": {"inbound_cut": {"MED009": 0.35},
                      "new_sku": {"MED064": ("MED007", 0.40)},
                      "near_expiry": {"WH006": (25, 95)}},
    },
}


# ----------------------------------------------------------------- helpers
def gs1_check_digit(body13: str) -> str:
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body13)))
    return str((10 - total % 10) % 10)


def gtin_for(med_id: str) -> str:
    body = "095060000" + f"{int(med_id[3:]):04d}"  # MED041 -> 0950600000041 + check digit
    return body + gs1_check_digit(body)


def quarter_for_refresh(refresh_no: int) -> tuple[pd.Timestamp, pd.Timestamp]:
    start = pd.Timestamp(config.REFRESH_ANCHOR) + pd.DateOffset(months=3 * (refresh_no - 1))
    end = start + pd.DateOffset(months=3) - pd.Timedelta(days=1)
    return start, end


def _read(code: str) -> pd.DataFrame:
    path = next(config.SOURCE_DIR.glob(f"{code}_*.csv"))
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def _load_state() -> dict:
    if config.STATE_FILE.exists():
        return json.loads(config.STATE_FILE.read_text())
    return {"generated": []}


def _save_state(state: dict) -> None:
    config.STATE_FILE.write_text(json.dumps(state, indent=2, default=str))


def _write_excel(df: pd.DataFrame, name: str) -> str:
    """Write to a temp name first, then rename -> the file-watcher never sees half-written files."""
    final = config.LANDING_DIR / name
    tmp = config.LANDING_DIR / f".{name}.tmp"
    df = df.astype(str).replace({"nan": ""})
    with pd.ExcelWriter(tmp, engine="xlsxwriter" if _has_xlsxwriter() else "openpyxl") as xw:
        df.to_excel(xw, index=False, sheet_name="data")
    tmp.rename(final)
    return final.name


def _has_xlsxwriter() -> bool:
    try:
        import xlsxwriter  # noqa: F401
        return True
    except ImportError:
        return False


def _seasonal_index(h: pd.DataFrame) -> dict[int, float]:
    """Monthly seasonality from hospital consumption (clinical seasonality, not lot-posting noise)."""
    x = h.assign(m=h.DemandMonth.str[5:7].astype(int), c=h.ConsumedQuantityPacks.astype(float))
    g = x.groupby("m").c.sum()
    return (g / g.mean()).to_dict()


QTY_OUT = ("ShippedQuantityPacks", "TransferOutQuantityPacks", "DamagedQuantityPacks", "ExpiredQuantityPacks")


def _reroll_lots(w: pd.DataFrame, lots: set[str]) -> pd.DataFrame:
    """Recompute daily balances of the given lots so the stock identity holds after a scenario change.

    opening(t) = closing(t-1); outflows are capped by what is physically there (shipments first),
    quarantine / reserved are capped by closing; flags and status follow the new balance and expiry."""
    if not lots:
        return w
    w = w.copy()
    num = [c for c in w.columns if c.endswith("QuantityPacks") and c not in ("AllocatedBinCapacityPacks", "WarehouseTotalCapacityPacks")]
    idx = w.index[w.WarehouseLotID.isin(lots)]
    sub = w.loc[idx].sort_values(["WarehouseLotID", "SnapshotDate"])
    vals = {c: pd.to_numeric(sub[c]).to_numpy(dtype=float) for c in num}
    lot_arr, n = sub.WarehouseLotID.to_numpy(), len(sub)
    for i in range(n):
        if i > 0 and lot_arr[i] == lot_arr[i - 1]:
            vals["OpeningQuantityPacks"][i] = vals["ClosingQuantityPacks"][i - 1]
        have = vals["OpeningQuantityPacks"][i] + vals["ReceivedQuantityPacks"][i] + vals["TransferInQuantityPacks"][i] \
            + min(vals["AdjustmentQuantityPacks"][i], 0) * 0 + max(vals["AdjustmentQuantityPacks"][i], 0)
        for c in QTY_OUT:
            take = min(vals[c][i], max(have, 0))
            vals[c][i], have = take, have - take
        if vals["AdjustmentQuantityPacks"][i] < 0:
            adj = max(vals["AdjustmentQuantityPacks"][i], -have)
            vals["AdjustmentQuantityPacks"][i], have = adj, have + adj
        close = vals["OpeningQuantityPacks"][i] + vals["ReceivedQuantityPacks"][i] + vals["TransferInQuantityPacks"][i] \
            - sum(vals[c][i] for c in QTY_OUT) + vals["AdjustmentQuantityPacks"][i]
        vals["ClosingQuantityPacks"][i] = close
        vals["QuarantineQuantityPacks"][i] = min(vals["QuarantineQuantityPacks"][i], close)
        vals["ReservedQuantityPacks"][i] = min(vals["ReservedQuantityPacks"][i], close - vals["QuarantineQuantityPacks"][i])
        vals["AvailableQuantityPacks"][i] = close - vals["QuarantineQuantityPacks"][i] - vals["ReservedQuantityPacks"][i]
        vals["PickedQuantityPacks"][i] = min(vals["PickedQuantityPacks"][i], vals["ShippedQuantityPacks"][i] + vals["ReservedQuantityPacks"][i])
    for c in num:
        sub[c] = vals[c].astype(int).astype(str)
    days = (pd.to_datetime(sub.BatchExpiryDate) - pd.to_datetime(sub.SnapshotDate)).dt.days
    sub["DaysToExpiry"] = days.clip(lower=0).astype(str)
    close = vals["ClosingQuantityPacks"]
    sub["StockoutFlag"] = np.where(close <= 0, "Y", "N")
    sub["NearExpiryFlag"] = np.where((days > 0) & (days <= 180), "Y", "N")
    sub["InventoryStatus"] = np.select(
        [close <= 0, days <= 0, sub.InventoryStatus == "Quarantined", days <= 180],
        ["Depleted", "Expired", "Quarantined", "Near expiry"], "Available")
    w.loc[sub.index, sub.columns] = sub
    return w


# ----------------------------------------------------------------- refresh 0 (bootstrap)
def bootstrap_history() -> list[dict]:
    """Copy the provided 2023-2025 files into the landing zone (initial historical load)."""
    config.ensure_dirs()
    stats = []
    for code, dom in DOMAINS.items():
        src = next(config.SOURCE_DIR.glob(f"{code}_*.csv"))
        dst_name = f"{code}_{dom.ods_table[7:]}_R0_history_2023_2025.csv"
        tmp = config.LANDING_DIR / f".{dst_name}.tmp"
        shutil.copyfile(src, tmp)
        tmp.rename(config.LANDING_DIR / dst_name)
        rows = sum(1 for _ in open(src, encoding="utf-8")) - 1
        stats.append(dict(refresh_no=0, domain_code=code, domain_name=dom.name, file_name=dst_name,
                          target="batch", rows_generated=rows, bad_rows_injected=0,
                          period_start="2023-01-01", period_end=config.HISTORY_END))
    state = _load_state()
    state.setdefault("generated", [])
    if 0 not in state["generated"]:
        state["generated"].append(0)
    _save_state(state)
    return stats


# ----------------------------------------------------------------- refresh n >= 1
class RefreshGenerator:
    def __init__(self, refresh_no: int):
        assert refresh_no >= 1
        self.n = refresh_no
        self.start, self.end = quarter_for_refresh(refresh_no)
        self.rng = np.random.default_rng(config.RANDOM_SEED + refresh_no)
        self.state = _load_state()
        self.scn = SCENARIOS.get(refresh_no, {})
        self.stats: list[dict] = []
        self.months = pd.period_range(self.start, self.end, freq="M")

    # ---- shared ------------------------------------------------------
    def _seq(self, key: str, default: int) -> int:
        return int(self.state.get("seq", {}).get(key, default))

    def _set_seq(self, key: str, value: int) -> None:
        self.state.setdefault("seq", {})[key] = int(value)

    def _stat(self, code, file_name, target, rows, bad=0):
        self.stats.append(dict(refresh_no=self.n, domain_code=code, domain_name=DOMAINS[code].name,
                               file_name=file_name, target=target, rows_generated=int(rows),
                               bad_rows_injected=int(bad), period_start=str(self.start.date()),
                               period_end=str(self.end.date())))

    def _inject_bad_rows(self, df: pd.DataFrame, kind: str) -> tuple[pd.DataFrame, int]:
        k = max(1, int(round(len(df) * config.DQ_INJECTION_RATE)))
        idx = self.rng.choice(df.index.values, size=k, replace=False)
        df = df.astype(str)
        for j, i in enumerate(idx):
            mode = j % 3
            if kind == "05":
                if mode == 0:
                    df.at[i, "UnitRetailPriceUSD"] = str(-abs(float(df.at[i, "UnitRetailPriceUSD"])))
                elif mode == 1:
                    df.at[i, "MedicineID"] = ""
                else:
                    df.at[i, "SalesDate"] = f"{self.start.year}-02-30"
            elif kind == "04":
                if mode == 0:
                    df.at[i, "ClosingQuantityPacks"] = "-" + str(df.at[i, "ClosingQuantityPacks"])
                elif mode == 1:
                    df.at[i, "MedicineID"] = ""
                else:
                    df.at[i, "SnapshotDate"] = f"{self.start.year}-02-30"
            elif kind == "06":
                if mode == 0:
                    df.at[i, "MedicineID"] = ""
                elif mode == 1:
                    df.at[i, "DemandMonth"] = "2026-13-01"
                else:
                    df.at[i, "ForecastDemandPacks"] = "-5"
        return df, k

    # ---- 01 master -----------------------------------------------------
    def master(self) -> pd.DataFrame:
        if "master" in self.state:
            m = pd.DataFrame(self.state["master"])
        else:
            m = _read("01")
        eff = f"{self.start.day}/{self.start.month:02d}/{self.start.year}"  # same d/mm/yyyy text as ERP
        for med, f in self.scn.get("price_change", {}).items():
            i = m.index[m.MedicineID == med]
            for c in ("WholesalePriceUSD", "RecommendedRetailPriceUSD"):
                m.loc[i, c] = (m.loc[i, c].astype(float) * f).round(2).astype(str)
            m.loc[i, "EffectiveFromDate"] = eff
        for med, sup in self.scn.get("supplier_change", {}).items():
            i = m.index[m.MedicineID == med]
            m.loc[i, "PrimarySupplierID"] = sup
            m.loc[i, "EffectiveFromDate"] = eff
        nm = self.scn.get("new_medicine")
        if nm and nm["MedicineID"] not in set(m.MedicineID):
            row = m[m.MedicineID == nm["template"]].iloc[0].copy()
            for c in ("MedicineID", "InternalSKU", "GenericName", "FictionalBrandName",
                      "RecommendedRetailPriceUSD", "WholesalePriceUSD", "UnitManufacturingCostUSD"):
                row[c] = str(nm[c])
            row["EffectiveFromDate"] = eff
            m = pd.concat([m, row.to_frame().T], ignore_index=True)
        self.state["master"] = m.to_dict(orient="records")
        self.master_df = m
        name = _write_excel(m, f"01_master_R{self.n}_{self.start:%Y}Q{self.start.quarter}.xlsx")
        self._stat("01", name, "batch", len(m))
        return m

    # ---- 05 sales ------------------------------------------------------
    def sales(self, s_hist: pd.DataFrame, seas: dict[int, float]) -> None:
        m = self.master_df.set_index("MedicineID")
        pool = s_hist[s_hist.SalesDate.str[:4].isin(["2024", "2025"])].copy()
        pool["mm"] = pool.SalesDate.str[5:7].astype(int)
        pool["lag"] = (pd.to_datetime(pool.SalesDate) - pd.to_datetime(pool.PharmacyDeliveryDate)).dt.days
        dow_w = pd.to_datetime(pool.SalesDate).dt.dayofweek.value_counts(normalize=True).sort_index().values
        nm = self.scn.get("new_medicine")
        shortage = self.scn.get("shortage", {})
        frames = []
        for p in self.months:
            t_years = (p.to_timestamp() - pd.Timestamp("2025-07-01")).days / 365.25
            n = int(round(config.SALES_BASE_MONTHLY * config.SALES_ANNUAL_GROWTH ** t_years
                          * seas[p.month] * self.rng.normal(1, 0.03)))
            sub = pool[pool.mm == p.month]
            smp = sub.sample(n=n, replace=True, random_state=int(self.rng.integers(1e9)))
            for med, sc in shortage.items():  # demand surge on short-supplied SKU
                extra = smp[smp.MedicineID == med]
                k = int(len(extra) * (sc["demand_uplift"] - 1))
                if k:
                    smp = pd.concat([smp, extra.sample(k, replace=True, random_state=1)])
            if nm:
                tpl = smp[smp.MedicineID == nm["template"]]
                k = int(len(tpl) * nm["launch_share"])
                new = tpl.sample(k, replace=True, random_state=2).copy()
                new["MedicineID"] = nm["MedicineID"]
                new["GenericName"] = nm["GenericName"]
                smp = pd.concat([smp, new])
            # dates: weekday-weighted day in month + original time of day
            days = pd.date_range(p.start_time, p.end_time.normalize(), freq="D")
            w = np.array([dow_w[d.dayofweek] for d in days]); w = w / w.sum()
            chosen = self.rng.choice(days, size=len(smp), p=w)
            smp = smp.assign(_d=pd.to_datetime(chosen)).sort_values("_d")
            frames.append(smp)
        df = pd.concat(frames, ignore_index=True)

        # ---- identifiers
        seq0 = self._seq("sale", 500_000)
        df["SalesTransactionID"] = [f"SALE-{i:09d}" for i in range(seq0 + 1, seq0 + len(df) + 1)]
        self._set_seq("sale", seq0 + len(df))
        rx0 = self._seq("rx", 500_000)
        is_rx = df.PrescriptionRequiredFlag.eq("Y").values
        rx_ids = np.full(len(df), "", dtype=object)
        rx_ids[is_rx] = [f"RX-{i:09d}" for i in range(rx0 + 1, rx0 + is_rx.sum() + 1)]
        df["PrescriptionID"] = rx_ids
        self._set_seq("rx", rx0 + int(is_rx.sum()))
        df["SalesDate"] = df._d.dt.strftime("%Y-%m-%d")
        df["SalesTimestampUTC"] = df.SalesDate + "T" + df.SalesTimestampUTC.str[11:]
        df["PharmacyDeliveryDate"] = (df._d - pd.to_timedelta(df.lag, unit="D")).dt.strftime("%Y-%m-%d")
        dte = df.DaysToExpiryAtSale.astype(int)
        df["BatchExpiryDate"] = (df._d + pd.to_timedelta(dte, unit="D")).dt.strftime("%Y-%m-%d")
        g = df.groupby(["PharmacyID", "MedicineID", "PharmacyDeliveryDate"]).ngroup()
        o0 = self._seq("pho", 10_000)
        df["PharmacyOrderID"] = [f"PHO-{o0 + i + 1:07d}" for i in g]
        df["PharmacyDeliveryID"] = [f"PHD-{o0 + i + 1:07d}" for i in g]
        self._set_seq("pho", o0 + int(g.max()) + 1)
        df["GTIN14"] = df.MedicineID.map(gtin_for)
        # ---- re-pricing from the current master (keeps all money identities true)
        qty = df.QuantitySoldPacks.astype(int)
        price = df.MedicineID.map(m.RecommendedRetailPriceUSD.astype(float))
        whs = df.MedicineID.map(m.WholesalePriceUSD.astype(float))
        gross = (qty * price).round(2)
        disc = (gross * df.PromotionCode.map(PROMO_PCT).fillna(0)).round(2)
        net = (gross - disc).round(2)
        df["UnitRetailPriceUSD"] = price.round(2)
        df["GrossSalesAmountUSD"] = gross
        df["DiscountAmountUSD"] = disc
        df["NetSalesAmountUSD"] = net
        df["SalesTaxUSD"] = (net * TAX_RATE).round(2)
        df["CostOfGoodsSoldUSD"] = (qty * whs).round(2)
        df["GrossMarginUSD"] = (net - df.CostOfGoodsSoldUSD).round(2)
        for ph, (city, st) in self.scn.get("pharmacy_relocation", {}).items():
            df.loc[df.PharmacyID == ph, ["PharmacyCity", "PharmacyState"]] = [city, st]
        cols = list(s_hist.columns)
        df = df[cols]

        # ---- split: batch (Excel) vs stream (last N days, replayed as POS events)
        cut = (self.end - pd.Timedelta(days=config.STREAM_SHARE_DAYS - 1)).strftime("%Y-%m-%d")
        batch, stream = df[df.SalesDate < cut], df[df.SalesDate >= cut]
        batch, bad = self._inject_bad_rows(batch.reset_index(drop=True), "05")
        name = _write_excel(batch, f"05_pharmacy_sales_R{self.n}_{self.start:%Y}Q{self.start.quarter}.xlsx")
        self._stat("05", name, "batch", len(batch), bad)
        sname = f"pos_events_R{self.n}.csv"
        stream.to_csv(config.STREAM_BUFFER_DIR / sname, index=False)
        self._stat("05", sname, "stream", len(stream))

    # ---- 06 hospital demand -------------------------------------------
    def hospital(self, h_hist: pd.DataFrame) -> None:
        h = h_hist.copy()
        num = [c for c in h.columns if c.endswith(("Packs", "Cases", "Admissions", "Encounters", "Days"))
               or c in ("ServiceLevelPct", "DemandTrendIndex", "LicensedBeds", "ICUBeds")]
        for c in num:
            h[c] = pd.to_numeric(h[c])
        closing = self.state.get("hosp_closing")
        if closing is None:
            last = h[h.DemandMonth == h.DemandMonth.max()]
            closing = {f"{r.HospitalID}|{r.MedicineID}": int(r.ClosingStockPacks) for r in last.itertuples()}
        beds = self.state.get("beds", {})
        for hid, add in self.scn.get("hospital_beds", {}).items():
            beds[hid] = beds.get(hid, 0) + add
        self.state["beds"] = beds
        nm = self.scn.get("new_medicine") or self.state.get("new_medicine")
        if nm:
            self.state["new_medicine"] = nm
        shortage = self.scn.get("shortage", {})
        seq0 = self._seq("hdem", 27_216)
        out = []
        for p in self.months:
            yrs = p.year - 2025
            g = config.DEMAND_ANNUAL_GROWTH ** yrs
            tpl = h[h.DemandMonth == f"2025-{p.month:02d}-01"].copy()
            if nm:
                t2 = tpl[tpl.MedicineID == nm["template"]].copy()
                t2["MedicineID"] = nm["MedicineID"]
                t2["GenericName"] = nm["GenericName"]
                for c in ("ForecastDemandPacks", "RequestedQuantityPacks", "ApprovedQuantityPacks",
                          "ReceivedQuantityPacks", "DispensedQuantityPacks", "ConsumedQuantityPacks",
                          "OpeningStockPacks", "ClosingStockPacks", "EmergencyRequestQuantityPacks"):
                    t2[c] = (t2[c] * nm["launch_share"]).round().clip(lower=5)
                tpl = pd.concat([tpl, t2])
            for r in tpl.itertuples(index=False):
                r = r._asdict()
                key = f"{r['HospitalID']}|{r['MedicineID']}"
                opening = int(closing.get(key, r["OpeningStockPacks"]))
                drv = g * (1.05 if r["HospitalID"] in beds else 1.0)
                fc = max(5, int(round(r["ForecastDemandPacks"] * drv * self.rng.normal(1, 0.04))))
                ratio_cf = r["ConsumedQuantityPacks"] / max(r["ForecastDemandPacks"], 1)
                ratio_cd = r["ConsumedQuantityPacks"] / max(r["DispensedQuantityPacks"], 1)
                true_cons = fc * ratio_cf * self.rng.normal(1, 0.05)
                sc = shortage.get(r["MedicineID"])
                if sc:
                    true_cons *= sc["demand_uplift"]
                need_disp = int(round(true_cons / ratio_cd))
                req = int(round(fc * r["RequestedQuantityPacks"] / max(r["ForecastDemandPacks"], 1)
                                + 0.5 * (r["OpeningStockPacks"] - opening)))
                req = max(req, int(0.2 * fc))
                appr = int(round(req * r["ApprovedQuantityPacks"] / max(r["RequestedQuantityPacks"], 1)))
                recv = int(round(appr * r["ReceivedQuantityPacks"] / max(r["ApprovedQuantityPacks"], 1)))
                if sc:
                    recv = int(round(recv * sc["supply_cap"]))
                waste = int(r["WastageQuantityPacks"])
                avail = max(opening + recv - waste, 0)
                disp = min(need_disp, avail)
                unf = need_disp - disp
                cons = int(round(disp * ratio_cd))
                close = opening + recv - disp - waste
                so_days = 0 if unf == 0 else int(min(30, max(1, round(30 * unf / max(need_disp, 1)))))
                svc = round(100 * disp / max(disp + unf, 1), 2)
                closing[key] = close
                row = dict(r)
                seq0 += 1
                row.update(
                    HospitalDemandRecordID=f"HDEM-{seq0:08d}", DemandMonth=f"{p.year}-{p.month:02d}-01",
                    GTIN14=gtin_for(r["MedicineID"]),
                    LicensedBeds=int(r["LicensedBeds"]) + beds.get(r["HospitalID"], 0),
                    EstimatedDiseaseCases=int(round(r["EstimatedDiseaseCases"] * drv * self.rng.normal(1, .03))),
                    DiseaseRelatedAdmissions=int(round(r["DiseaseRelatedAdmissions"] * drv * self.rng.normal(1, .03))),
                    OutpatientEncounters=int(round(r["OutpatientEncounters"] * drv * self.rng.normal(1, .03))),
                    ForecastDemandPacks=fc, RequestedQuantityPacks=req, ApprovedQuantityPacks=appr,
                    ReceivedQuantityPacks=recv,
                    EmergencyRequestQuantityPacks=int(round(r["EmergencyRequestQuantityPacks"] * g)) + (int(unf * .5) if sc else 0),
                    OpeningStockPacks=opening, DispensedQuantityPacks=disp, ConsumedQuantityPacks=cons,
                    WastageQuantityPacks=waste, ClosingStockPacks=close, UnfulfilledDemandPacks=unf,
                    StockoutDays=so_days, ServiceLevelPct=svc,
                    MedicationRequestStatus="Partially fulfilled" if unf > 0 else "Completed",
                    DemandTrendIndex=round(float(r["DemandTrendIndex"]) * self.rng.normal(1, 0.02), 3),
                )
                out.append(row)
        self._set_seq("hdem", seq0)
        self.state["hosp_closing"] = closing
        df = pd.DataFrame(out)[list(h_hist.columns)]
        df, bad = self._inject_bad_rows(df, "06")
        name = _write_excel(df, f"06_hospital_demand_R{self.n}_{self.start:%Y}Q{self.start.quarter}.xlsx")
        self._stat("06", name, "batch", len(df), bad)


    # ---- 02 / 03 / 04 : coherent supply-chain quarter (Phase 2) --------------
    def inventory_domains(self) -> None:
        """Manufacturing -> delivery -> warehouse-lot snapshots for one new quarter.

        The same quarter of 2025 is the template (time-shifted by whole years, so seasonality, lot sizes and
        expiry profiles are realistic).  All business keys are re-issued *consistently across the three files*
        (batch, manufacturing order, shipment, lot), so 04 -> 03 -> 02 referential integrity holds.  Lots carried
        into the quarter reference batches / shipments made before it: those keys are new too and arrive in
        the DWH as inferred (late-arriving) dimension members.  Scenario changes are applied to receipts and
        expiry dates, then every affected lot's daily balance is re-rolled so the stock identity
        closing = opening + received + transfer-in - shipped - transfer-out - damaged - expired + adjustment
        stays true.
        """
        yr_off = self.start.year - 2025
        q = self.start.quarter
        inv = self.scn.get("inventory", {})

        def window(df, col):
            d = pd.to_datetime(df[col].str[:10], errors="coerce")
            return df[(d.dt.year == 2025) & (d.dt.quarter == q)].copy().reset_index(drop=True)

        m02, s03, w04 = window(_read("02"), "OrderDate"), window(_read("03"), "DispatchDate"), window(_read("04"), "SnapshotDate")
        # ---- new SKU: clone the template SKU's rows
        for new_id, (tpl_id, share) in inv.get("new_sku", {}).items():
            gt = gtin_for(new_id)
            for df_name in ("m02", "s03", "w04"):
                df = locals()[df_name]
                c = df[df.MedicineID == tpl_id].copy()
                c["MedicineID"], c["GTIN14"] = new_id, gt
                for col in [x for x in c.columns if x.endswith("QuantityPacks") and x != "AllocatedBinCapacityPacks"] + \
                           [x for x in ("FreightCostUSD", "LaborCostUSD", "MaterialCostUSD", "OverheadCostUSD", "TotalManufacturingCostUSD") if x in c.columns]:
                    c[col] = (pd.to_numeric(c[col]) * share).round(2 if col.endswith("USD") else 0).astype(int if not col.endswith("USD") else float).astype(str)
                for key in ("ProductionBatchID", "ManufacturingOrderID", "ShipmentID", "InboundShipmentID", "WarehouseLotID"):
                    if key in c.columns:
                        c[key] = c[key] + "#" + new_id          # distinct keys, re-issued below
                if df_name == "m02":
                    m02 = pd.concat([m02, c], ignore_index=True)
                elif df_name == "s03":
                    s03 = pd.concat([s03, c], ignore_index=True)
                else:
                    w04 = pd.concat([w04, c], ignore_index=True)
        # ---- shift every date by whole years
        for df in (m02, s03, w04):
            for c in [c for c in df.columns if "Date" in c or "Timestamp" in c]:
                v = df[c]
                ok = v.str.len() >= 10
                is_ts = v.str.contains("T", na=False)
                dt = pd.to_datetime(v.where(ok).str[:19], errors="coerce") + pd.DateOffset(years=yr_off)
                df[c] = np.where(~ok, v, np.where(is_ts, dt.dt.strftime("%Y-%m-%dT%H:%M:%SZ"), dt.dt.strftime("%Y-%m-%d")))
        # shifting both dates by whole years can cross a 29-February: recompute the derived day count
        w04["DaysToExpiry"] = (pd.to_datetime(w04.BatchExpiryDate) - pd.to_datetime(w04.SnapshotDate)).dt.days.clip(lower=0).astype(str)
        # ---- re-issue business keys consistently across the three files
        yy = f"{self.start.year % 100:02d}"

        def remap(key, values, fmt, seed):
            uniq = list(dict.fromkeys(v for v in values if v))
            s0 = self._seq(key, seed)
            mp = {v: fmt(s0 + i + 1, v) for i, v in enumerate(uniq)}
            self._set_seq(key, s0 + len(uniq))
            return mp

        bmap = remap("batch", pd.concat([m02.ProductionBatchID, s03.ProductionBatchID, w04.ProductionBatchID]),
                     lambda i, v: f"B{yy}-{v.split('-')[1]}-{i:06d}", 561)
        omap = remap("mo", pd.concat([m02.ManufacturingOrderID, s03.ManufacturingOrderID]),
                     lambda i, v: f"MO-{self.start.year}-{i:05d}", 0)
        smap = remap("shipment", pd.concat([s03.ShipmentID, w04.InboundShipmentID]), lambda i, v: f"MFG-SHP-{i:07d}", 897)
        lmap = remap("lot", w04.WarehouseLotID, lambda i, v: f"WHLOT-{i:07d}", 964)
        m02["ProductionBatchID"], m02["ManufacturingOrderID"] = m02.ProductionBatchID.map(bmap), m02.ManufacturingOrderID.map(omap)
        s03["ProductionBatchID"], s03["ManufacturingOrderID"] = s03.ProductionBatchID.map(bmap), s03.ManufacturingOrderID.map(omap)
        s03["ShipmentID"] = s03.ShipmentID.map(smap)
        w04["ProductionBatchID"], w04["InboundShipmentID"] = w04.ProductionBatchID.map(bmap), w04.InboundShipmentID.map(smap)
        w04["WarehouseLotID"] = w04.WarehouseLotID.map(lmap)
        s0 = self._seq("snap", 112184)
        w04 = w04.sort_values(["SnapshotDate", "WarehouseLotID"]).reset_index(drop=True)
        w04["InventorySnapshotID"] = [f"INV-{i:09d}" for i in range(s0 + 1, s0 + len(w04) + 1)]
        self._set_seq("snap", s0 + len(w04))

        # ---- scenarios on receipts / expiry, then re-roll balances of affected lots
        affected: set[str] = set()
        rec = pd.to_numeric(w04.ReceivedQuantityPacks)

        def scale_receipts(mask, f):
            nonlocal rec
            rec = rec.where(~mask, (rec * f).round())
            affected.update(w04.WarehouseLotID[mask])
            first = mask & (w04.groupby("WarehouseLotID").cumcount() == 0)   # carried-in opening stock too
            w04.loc[first, "OpeningQuantityPacks"] = (pd.to_numeric(w04.OpeningQuantityPacks[first]) * f).round().astype(int).astype(str)

        for wh, meds in inv.get("overstock", {}).items():
            for med, f in meds.items():
                scale_receipts((w04.WarehouseID == wh) & (w04.MedicineID == med), f)
                for df, wcol, cols in ((s03, "DestinationWarehouseID", ("ShippedQuantityPacks", "ReceivedQuantityPacks")),):
                    k = (df[wcol] == wh) & (df.MedicineID == med)
                    for c in cols:
                        df.loc[k, c] = (pd.to_numeric(df.loc[k, c]) * f).round().astype(int).astype(str)
                k = m02.MedicineID == med
                for c in ("PlannedQuantityPacks", "ActualQuantityPacks", "ReleasedQuantityPacks"):
                    m02.loc[k, c] = (pd.to_numeric(m02.loc[k, c]) * min(f, 1.6)).round().astype(int).astype(str)
        for med, f in inv.get("inbound_cut", {}).items():
            scale_receipts(w04.MedicineID == med, f)
            k = s03.MedicineID == med
            for c in ("ShippedQuantityPacks", "ReceivedQuantityPacks"):
                s03.loc[k, c] = (pd.to_numeric(s03.loc[k, c]) * f).round().astype(int).astype(str)
            k = m02.MedicineID == med
            for c in ("ActualQuantityPacks", "ReleasedQuantityPacks"):
                m02.loc[k, c] = (pd.to_numeric(m02.loc[k, c]) * f).round().astype(int).astype(str)
            m02.loc[k, "DelayReason"] = "API supplier allocation"
        w04["ReceivedQuantityPacks"] = rec.astype(int).astype(str)
        w04["PutawayQuantityPacks"] = np.where(pd.to_numeric(w04.PutawayQuantityPacks) > 0, w04.ReceivedQuantityPacks, w04.PutawayQuantityPacks)
        for wh, (lo, hi) in inv.get("near_expiry", {}).items():
            cold = (w04.WarehouseID == wh) & (w04.StorageCondition == "2-8 C")
            last = pd.to_datetime(self.end.date())
            for lot in w04.WarehouseLotID[cold].unique():
                new_exp = last + pd.Timedelta(days=int(self.rng.integers(lo, hi)))
                w04.loc[w04.WarehouseLotID == lot, "BatchExpiryDate"] = new_exp.strftime("%Y-%m-%d")
                affected.add(lot)
        affected.update(w04.WarehouseLotID[w04.MedicineID.isin(list(inv.get("new_sku", {})))])
        w04 = _reroll_lots(w04, affected)
        for wh, share in inv.get("fefo_lapse", {}).items():
            k = (w04.WarehouseID == wh) & (pd.to_numeric(w04.PickedQuantityPacks) > 0)
            hit = k & (self.rng.random(len(w04)) < share)
            w04.loc[hit, "FEFOComplianceFlag"] = "N"

        w04, bad04 = self._inject_bad_rows(w04, "04")
        for code, df, label, bad in (("02", m02, "manufacturing", 0), ("03", s03, "mfr_delivery", 0), ("04", w04, "warehouse", bad04)):
            name = _write_excel(df, f"{code}_{label}_R{self.n}_{self.start:%Y}Q{q}.xlsx")
            self._stat(code, name, "batch", len(df), bad)

    # ---- 07 : structural bootstrap ---------------------------------------
    def other_domain(self, code: str, pk_fmt: tuple[str, str, int]) -> None:
        src = _read(code)
        dcol = DOMAINS[code].date_col
        q = self.start.quarter
        yr_off = self.start.year - 2025
        d = pd.to_datetime(src[dcol].str[:10])
        tpl = src[(d.dt.year == 2025) & (d.dt.quarter == q)].copy()
        tpl = tpl.sample(frac=1.0 * config.SALES_ANNUAL_GROWTH ** yr_off, replace=yr_off > 0,
                         random_state=int(self.rng.integers(1e9))).reset_index(drop=True)
        for c in [c for c in src.columns if "Date" in c or "Timestamp" in c]:
            v = tpl[c]
            mask = v.str.len() >= 10
            is_ts = v.str.contains("T", na=False)
            dt = pd.to_datetime(v.where(mask).str[:19], errors="coerce") + pd.DateOffset(years=yr_off)
            tpl[c] = np.where(~mask, v, np.where(is_ts, dt.dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                                 dt.dt.strftime("%Y-%m-%d")))
        col, prefix, width = pk_fmt
        s0 = self._seq(f"pk{code}", int(src[col].str.extract(r"(\d+)$")[0].astype(int).max()))
        tpl[col] = [f"{prefix}{i:0{width}d}" for i in range(s0 + 1, s0 + len(tpl) + 1)]
        self._set_seq(f"pk{code}", s0 + len(tpl))
        name = _write_excel(tpl, f"{code}_{DOMAINS[code].ods_table[7:]}_R{self.n}_{self.start:%Y}Q{q}.xlsx")
        self._stat(code, name, "batch", len(tpl))

    # ---- run -------------------------------------------------------------
    def run(self, force: bool = False) -> list[dict]:
        config.ensure_dirs()
        if self.n in self.state.get("generated", []) and not force:
            return []
        s_hist, h_hist = _read("05"), _read("06")
        seas = _seasonal_index(h_hist)
        self.master()
        self.sales(s_hist, seas)
        self.hospital(h_hist)
        self.inventory_domains()
        self.other_domain("07", ("SensorReadingID", "IOTR-", 10))
        self.state.setdefault("generated", []).append(self.n)
        _save_state(self.state)
        return self.stats


def log_generation(stats: list[dict]) -> None:
    from sdi.db import pg_conn
    with pg_conn() as c, c.cursor() as cur:
        for s in stats:
            cur.execute(
                """INSERT INTO ops.generation_log (refresh_no, domain_code, domain_name, file_name, target,
                   rows_generated, bad_rows_injected, period_start, period_end)
                   VALUES (%(refresh_no)s,%(domain_code)s,%(domain_name)s,%(file_name)s,%(target)s,
                   %(rows_generated)s,%(bad_rows_injected)s,%(period_start)s,%(period_end)s)""", s)


if __name__ == "__main__":  # pragma: no cover
    import sys
    n = int(sys.argv[1])
    print(bootstrap_history() if n == 0 else RefreshGenerator(n).run(force=True))
