-- =====================================================================
--  Phase 3 - Traceability & IoT Telemetry data mart (DuckDB)
--    FactSensorReading     transaction            (grain: one sensor reading)              <- 07
--    FactHourlyExposure    aggregate per hour     (grain: device x hour)                   <- FactSensorReading
--    FactExcursionEvent    accumulating snapshot  (grain: one alarm period of one device)  <- FactSensorReading
--    FactLotExposure       bridge / factless      (grain: event x warehouse lot)           <- event x 03 / 04
--  Conformed: DimMedicine (SCD2), DimDate, DimBatch, DimWarehouse, DimCarrier + FactInboundDelivery (03) and
--  FactInventorySnapshot (04) of Phase 2.
-- =====================================================================
CREATE SCHEMA IF NOT EXISTS stage;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_device_key  START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_zone_key    START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_vehicle_key START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_tel_profile_key START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_reading_key START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_event_key   START 1;

CREATE TABLE IF NOT EXISTS meta.trc_etl_batch (
    etl_batch_id INTEGER, dag_run_id VARCHAR, refresh_no INTEGER, started_at TIMESTAMP, ended_at TIMESTAMP,
    reading_rows BIGINT, first_event TIMESTAMP, last_event TIMESTAMP, ingest_modes VARCHAR
);

-- ---------------------------------------------------------------- DimDevice (SCD1)
CREATE TABLE IF NOT EXISTS dwh.dim_device (
    device_key       INTEGER PRIMARY KEY,
    device_id        VARCHAR UNIQUE,
    device_type      VARCHAR,
    asset_type       VARCHAR,          -- 'WarehouseZone' (fixed sensor) | 'Shipment' (logger that travels with one shipment)
    home_id          VARCHAR,          -- zone id or shipment id
    interval_minutes SMALLINT,         -- longest normal time between two readings
    source_stream    VARCHAR,
    updated_at       TIMESTAMP
);
-- ---------------------------------------------------------------- DimStorageZone (SCD1; inferred limits)
CREATE TABLE IF NOT EXISTS dwh.dim_storage_zone (
    zone_key         INTEGER PRIMARY KEY,
    storage_zone_id  VARCHAR UNIQUE,
    warehouse_id     VARCHAR,
    zone_type        VARCHAR,          -- 'Cold room (2-8 C)' | 'Ambient (15-25 C)'
    min_temp_c       DECIMAL(4,1),     -- allowed limits = limits of the medicines stored in this type of zone (DimMedicine)
    max_temp_c       DECIMAL(4,1),
    max_humidity_pct DECIMAL(4,1),
    has_sensor       BOOLEAN,
    updated_at       TIMESTAMP
);
-- ---------------------------------------------------------------- DimVehicle (SCD1)
-- The source has no truck or plane number, so a "vehicle" is one carrier's vehicle type (assumption).
CREATE TABLE IF NOT EXISTS dwh.dim_vehicle (
    vehicle_key     INTEGER PRIMARY KEY,
    vehicle_id      VARCHAR UNIQUE,
    carrier_id      VARCHAR,
    carrier_name    VARCHAR,
    transport_mode  VARCHAR,
    is_refrigerated BOOLEAN,
    updated_at      TIMESTAMP
);
-- ---------------------------------------------------------------- DimTelemetryProfile (junk dimension of 7 flags)
CREATE TABLE IF NOT EXISTS dwh.dim_telemetry_profile (
    telemetry_profile_key INTEGER PRIMARY KEY,
    alert_severity        VARCHAR,
    temp_status           VARCHAR,     -- 'In range' | 'Too warm' | 'Too cold'   (own range check, not the file flag)
    humidity_breach       BOOLEAN,
    shock_breach          BOOLEAN,
    door_open             BOOLEAN,
    reading_quality       VARCHAR,
    late_arrival          BOOLEAN,
    profile_hash          VARCHAR UNIQUE
);
-- ---------------------------------------------------------------- DimHour (role: event hour)
CREATE TABLE IF NOT EXISTS dwh.dim_hour (hour_key SMALLINT PRIMARY KEY, hour_label VARCHAR, day_part VARCHAR);

CREATE TABLE IF NOT EXISTS dwh.fact_sensor_reading (
    reading_key           BIGINT,
    event_date_key        INTEGER,
    event_hour_key        SMALLINT,
    device_key            INTEGER,
    zone_key              INTEGER,     -- -1 for transport loggers
    warehouse_key         INTEGER,
    vehicle_key           INTEGER,     -- -1 for fixed sensors
    telemetry_profile_key INTEGER,
    sensor_reading_id     VARCHAR,     -- degenerate dimensions
    shipment_id           VARCHAR,
    event_ts              TIMESTAMP,
    temperature_c         DECIMAL(6,2),
    humidity_pct          DECIMAL(5,2),
    shock_g               DECIMAL(6,3),
    battery_pct           DECIMAL(5,2),
    signal_dbm            SMALLINT,
    latitude              DOUBLE,
    longitude             DOUBLE,
    min_temp_c            DECIMAL(4,1),  -- limit used for this reading (from DimMedicine)
    max_temp_c            DECIMAL(4,1),
    max_humidity_pct      DECIMAL(4,1),
    temp_deviation_c      DECIMAL(6,2),  -- degrees outside the allowed range (0 = inside)
    file_flag_differs     BOOLEAN,       -- the flag in the file disagrees with our own check
    latency_seconds       INTEGER,
    ingest_mode           VARCHAR,       -- 'batch' | 'stream'
    ods_row_id            BIGINT,
    etl_batch_id          INTEGER,
    loaded_at             TIMESTAMP
);

CREATE TABLE IF NOT EXISTS dwh.fact_hourly_exposure (
    device_key           INTEGER,
    zone_key             INTEGER,
    vehicle_key          INTEGER,
    exposure_date_key    INTEGER,
    exposure_hour_key    SMALLINT,
    exposure_hour_ts     TIMESTAMP,
    shipment_id          VARCHAR,
    readings             SMALLINT,
    min_temperature_c    DECIMAL(6,2),
    avg_temperature_c    DECIMAL(6,2),
    max_temperature_c    DECIMAL(6,2),
    avg_humidity_pct     DECIMAL(5,2),
    max_shock_g          DECIMAL(6,3),
    door_open_readings   SMALLINT,
    out_of_range_minutes INTEGER,        -- time until the next reading (or the normal interval, if shorter)
    degree_hours         DECIMAL(10,2)  -- degrees outside the range x hours
    -- no PRIMARY KEY: rows are replaced inside one transaction; a DQ check tests the grain device x hour
);

CREATE TABLE IF NOT EXISTS dwh.fact_excursion_event (
    event_key         BIGINT,
    event_type        VARCHAR,           -- 'Temperature' | 'Humidity' | 'Shock' | 'Sensor silent'
    device_key        INTEGER,
    zone_key          INTEGER,
    warehouse_key     INTEGER,
    vehicle_key       INTEGER,
    start_date_key    INTEGER,           -- milestones: started, detected, ended
    detected_date_key INTEGER,
    end_date_key      INTEGER,           -- -1 while the event is still open
    shipment_id       VARCHAR,
    start_ts          TIMESTAMP,
    detected_ts       TIMESTAMP,
    end_ts            TIMESTAMP,
    event_status      VARCHAR,           -- 'Open' | 'Closed'
    severity          VARCHAR,           -- 'Critical' | 'Warning'
    direction         VARCHAR,           -- 'Too warm' | 'Too cold' | NULL
    readings          INTEGER,
    duration_hours    DECIMAL(8,2),
    peak_value        DECIMAL(8,2),
    peak_deviation    DECIMAL(8,2),
    degree_hours      DECIMAL(10,2),
    mean_kinetic_temp_c DECIMAL(6,2),    -- 24 h window (cold) / 30 days (ambient) / whole trip (shipment)
    max_allowed_c     DECIMAL(4,1),
    updated_at        TIMESTAMP
);

CREATE TABLE IF NOT EXISTS dwh.fact_lot_exposure (
    event_key         BIGINT,
    medicine_key      INTEGER,
    batch_key         INTEGER,
    warehouse_key     INTEGER,
    carrier_key       INTEGER,
    exposure_date_key INTEGER,
    exposure_stage    VARCHAR,           -- 'In warehouse' | 'In transit'
    warehouse_lot_id  VARCHAR,
    shipment_id       VARCHAR,
    packs_exposed     INTEGER,
    value_exposed_usd DECIMAL(14,2),
    disposition       VARCHAR
);
