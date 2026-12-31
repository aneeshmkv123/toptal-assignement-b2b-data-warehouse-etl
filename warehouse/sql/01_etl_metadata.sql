-- ETL metadata: runs, steps, checkpoints and rejected rows

CREATE SCHEMA IF NOT EXISTS etl;

-- one row per ETL execution
CREATE TABLE IF NOT EXISTS etl.etl_run (
    run_id        SERIAL PRIMARY KEY,
    job_name      VARCHAR(50) NOT NULL,
    load_type     VARCHAR(15) NOT NULL CHECK (load_type IN ('FULL', 'INCREMENTAL')),
    status        VARCHAR(10) NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    started_at    TIMESTAMP NOT NULL DEFAULT now(),
    finished_at   TIMESTAMP,
    error_message TEXT,
    resumed_run_id INT REFERENCES etl.etl_run (run_id)   -- set when this run continues a failed one
);

-- one row per step of a run (extract_orders, load_fact_sales, ...)
CREATE TABLE IF NOT EXISTS etl.etl_step_run (
    step_run_id   SERIAL PRIMARY KEY,
    run_id        INT NOT NULL REFERENCES etl.etl_run (run_id),
    step_name     VARCHAR(50) NOT NULL,
    status        VARCHAR(10) NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED', 'SKIPPED')),
    started_at    TIMESTAMP NOT NULL DEFAULT now(),
    finished_at   TIMESTAMP,
    rows_read     BIGINT DEFAULT 0,
    rows_inserted BIGINT DEFAULT 0,
    rows_updated  BIGINT DEFAULT 0,
    rows_rejected BIGINT DEFAULT 0,
    error_message TEXT
);
CREATE INDEX IF NOT EXISTS ix_step_run_run ON etl.etl_step_run (run_id);

-- last extracted value per source table, used by incremental loads
CREATE TABLE IF NOT EXISTS etl.etl_watermark (
    source_name VARCHAR(50) PRIMARY KEY,
    last_value  TIMESTAMP NOT NULL,
    run_id      INT REFERENCES etl.etl_run (run_id),
    updated_at  TIMESTAMP NOT NULL DEFAULT now()
);

-- files already processed (weblog days, leads spreadsheet), so a restart skips them
CREATE TABLE IF NOT EXISTS etl.etl_file_log (
    file_name     VARCHAR(255) PRIMARY KEY,
    file_type     VARCHAR(20) NOT NULL,
    file_size     BIGINT,
    status        VARCHAR(10) NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    rows_read     BIGINT DEFAULT 0,
    rows_loaded   BIGINT DEFAULT 0,
    rows_rejected BIGINT DEFAULT 0,
    run_id        INT REFERENCES etl.etl_run (run_id),
    started_at    TIMESTAMP NOT NULL DEFAULT now(),
    finished_at   TIMESTAMP
);

-- bad records: REJECTED = not loaded, FIXED = loaded with a corrected value, FLAGGED = loaded as is
CREATE TABLE IF NOT EXISTS etl.data_issue (
    issue_id     BIGSERIAL PRIMARY KEY,
    run_id       INT REFERENCES etl.etl_run (run_id),
    source       VARCHAR(30) NOT NULL,
    source_file  VARCHAR(255),
    record_ref   VARCHAR(100),
    raw_record   TEXT,
    issue        VARCHAR(200) NOT NULL,
    action       VARCHAR(10) NOT NULL CHECK (action IN ('REJECTED', 'FIXED', 'FLAGGED')),
    created_at   TIMESTAMP NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_data_issue_run ON etl.data_issue (run_id);
CREATE INDEX IF NOT EXISTS ix_data_issue_source ON etl.data_issue (source, issue);
CREATE INDEX IF NOT EXISTS ix_data_issue_file ON etl.data_issue (source_file);

-- CUIT = 11 digits, the last one is a check digit (mod 11)
CREATE OR REPLACE FUNCTION etl.is_valid_cuit(cuit TEXT) RETURNS BOOLEAN AS $$
DECLARE
    digits  TEXT := regexp_replace(coalesce(cuit, ''), '\D', '', 'g');
    weights INT[] := ARRAY[5, 4, 3, 2, 7, 6, 5, 4, 3, 2];
    total   INT := 0;
    check_digit INT;
BEGIN
    IF length(digits) <> 11 THEN
        RETURN FALSE;
    END IF;
    FOR i IN 1..10 LOOP
        total := total + substr(digits, i, 1)::INT * weights[i];
    END LOOP;
    check_digit := 11 - total % 11;
    IF check_digit = 11 THEN
        check_digit := 0;
    END IF;
    RETURN check_digit = substr(digits, 11, 1)::INT;
END;
$$ LANGUAGE plpgsql IMMUTABLE;
