"""Registry of the 7 source domains: file pattern -> ODS table, keys and date columns."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Domain:
    code: str               # '05'
    name: str               # human label used on dashboards
    ods_table: str          # table in schema ods
    pk: tuple[str, ...]     # natural / business key in the source file
    date_col: str           # main business date (date coverage metric)
    in_sdi_mart: bool       # consumed by the Phase-1 SDI mart? (02/03/04 feed the Phase-2 inventory mart)
    required: tuple[str, ...] = field(default_factory=tuple)  # NOT NULL checks


DOMAINS: dict[str, Domain] = {
    "01": Domain("01", "Master Data", "src_01_master", ("MedicineID",), "EffectiveFromDate", True,
                 ("MedicineID", "GenericName", "RecommendedRetailPriceUSD")),
    "02": Domain("02", "Manufacturing", "src_02_manufacturing", ("ManufacturingOrderID",), "OrderDate", False,
                 ("ManufacturingOrderID", "MedicineID")),
    "03": Domain("03", "Manufacturer Delivery", "src_03_mfr_delivery", ("ShipmentID", "ShipmentLineNumber"),
                 "DispatchDate", False, ("ShipmentID", "MedicineID")),
    "04": Domain("04", "Warehouse Inventory", "src_04_warehouse", ("InventorySnapshotID",), "SnapshotDate", False,
                 ("InventorySnapshotID", "MedicineID", "WarehouseLotID", "WarehouseID")),
    "05": Domain("05", "Pharmacy Sales", "src_05_pharmacy_sales", ("SalesTransactionID",), "SalesDate", True,
                 ("SalesTransactionID", "MedicineID", "PharmacyID", "SalesDate")),
    "06": Domain("06", "Hospital Demand", "src_06_hospital_demand", ("HospitalDemandRecordID",), "DemandMonth", True,
                 ("HospitalDemandRecordID", "MedicineID", "HospitalID", "DemandMonth")),
    "07": Domain("07", "IoT Telemetry", "src_07_iot", ("SensorReadingID",), "EventTimestampUTC", False,
                 ("SensorReadingID", "DeviceID")),
}


def domain_for_file(filename: str) -> Domain | None:
    """Files are routed by their 2-digit prefix, e.g. '05_pharmacy_sales_R1_2026Q1.xlsx'."""
    prefix = filename[:2]
    return DOMAINS.get(prefix)
