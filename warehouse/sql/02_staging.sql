-- Staging: data as it comes from the sources, reloaded on every run

CREATE SCHEMA IF NOT EXISTS staging;

-- B2B database (same columns as the source tables)
CREATE TABLE IF NOT EXISTS staging.stg_country (
    country_code CHAR(2),
    country_name VARCHAR(100)
);

CREATE TABLE IF NOT EXISTS staging.stg_company (
    company_id   INT,
    cuit         VARCHAR(20),
    company_name VARCHAR(150),
    company_type VARCHAR(10),
    email        VARCHAR(150),
    phone        VARCHAR(30),
    address      VARCHAR(200),
    city         VARCHAR(100),
    country_code CHAR(2),
    created_at   TIMESTAMP,
    updated_at   TIMESTAMP
);

CREATE TABLE IF NOT EXISTS staging.stg_product (
    product_id    INT,
    supplier_id   INT,
    category_name VARCHAR(100),
    sku           VARCHAR(30),
    product_name  VARCHAR(150),
    default_price NUMERIC(12, 2),
    is_active     BOOLEAN,
    created_at    TIMESTAMP,
    updated_at    TIMESTAMP
);

CREATE TABLE IF NOT EXISTS staging.stg_customer (
    customer_id     INT,
    document_number VARCHAR(20),
    full_name       VARCHAR(150),
    date_of_birth   DATE,
    email           VARCHAR(150),
    city            VARCHAR(100),
    country_code    CHAR(2),
    created_at      TIMESTAMP,
    updated_at      TIMESTAMP
);

CREATE TABLE IF NOT EXISTS staging.stg_platform_user (
    user_id    INT,
    company_id INT,
    username   VARCHAR(50),
    is_active  BOOLEAN,
    created_at TIMESTAMP,
    updated_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS staging.stg_order_line (
    order_item_id    BIGINT,
    order_id         BIGINT,
    order_number     VARCHAR(20),
    company_id       INT,
    customer_id      INT,
    order_date       TIMESTAMP,
    status           VARCHAR(15),
    shipping_country CHAR(2),
    product_id       INT,
    quantity         INT,
    unit_price       NUMERIC(12, 2),
    line_amount      NUMERIC(14, 2),
    catalog_price    NUMERIC(12, 2),
    updated_at       TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_stg_order_line_id ON staging.stg_order_line (order_item_id);

-- weblog, already parsed by the ETL (bad lines go to etl.data_issue)
CREATE TABLE IF NOT EXISTS staging.stg_weblog (
    file_name    VARCHAR(255) NOT NULL,
    line_no      INT NOT NULL,
    client_ip    VARCHAR(45),
    country_code CHAR(2),
    username     VARCHAR(50),
    request_time TIMESTAMPTZ,
    date_key     INT,
    user_agent   TEXT,
    user_agent_hash CHAR(32)
);
CREATE INDEX IF NOT EXISTS ix_stg_weblog_file ON staging.stg_weblog (file_name);

-- marketing leads, everything as text exactly like in the spreadsheet
CREATE TABLE IF NOT EXISTS staging.stg_marketing_lead (
    file_name       VARCHAR(255),
    row_no          INT,
    lead_id         TEXT,
    company_name    TEXT,
    cuit            TEXT,
    contact_name    TEXT,
    contact_email   TEXT,
    contact_phone   TEXT,
    country         TEXT,
    lead_source     TEXT,
    campaign        TEXT,
    status          TEXT,
    estimated_value TEXT,
    created_date    TEXT
);
