-- Data warehouse: star schema
-- every dimension has an "unknown" row with key -1, facts never have NULL keys

CREATE SCHEMA IF NOT EXISTS dw;

CREATE TABLE IF NOT EXISTS dw.dim_date (
    date_key     INT PRIMARY KEY,          -- yyyymmdd
    full_date    DATE NOT NULL UNIQUE,
    year         SMALLINT NOT NULL,
    quarter      SMALLINT NOT NULL,
    month        SMALLINT NOT NULL,
    month_name   VARCHAR(10) NOT NULL,
    year_month   CHAR(7) NOT NULL,         -- 2026-05
    day          SMALLINT NOT NULL,
    day_of_week  SMALLINT NOT NULL,        -- 1 = monday
    day_name     VARCHAR(10) NOT NULL,
    week_of_year SMALLINT NOT NULL,
    is_weekend   BOOLEAN NOT NULL
);

CREATE TABLE IF NOT EXISTS dw.dim_country (
    country_key  SERIAL PRIMARY KEY,
    country_code CHAR(2) NOT NULL UNIQUE,
    country_name VARCHAR(100) NOT NULL
);

CREATE TABLE IF NOT EXISTS dw.dim_company (
    company_key   SERIAL PRIMARY KEY,
    company_id    INT NOT NULL UNIQUE,
    cuit          VARCHAR(20),
    cuit_is_valid BOOLEAN,
    company_name  VARCHAR(150) NOT NULL,
    company_type  VARCHAR(10) NOT NULL,
    city          VARCHAR(100),
    country_key   INT NOT NULL REFERENCES dw.dim_country (country_key),
    lead_id       VARCHAR(20),             -- marketing lead that became this company
    lead_source   VARCHAR(50),
    created_at    TIMESTAMP,
    dw_updated_at TIMESTAMP NOT NULL DEFAULT now()
);

-- supplier and category are flattened into the product dimension
CREATE TABLE IF NOT EXISTS dw.dim_product (
    product_key      SERIAL PRIMARY KEY,
    product_id       INT NOT NULL UNIQUE,
    sku              VARCHAR(30),
    product_name     VARCHAR(150) NOT NULL,
    category_name    VARCHAR(100),
    supplier_id      INT,
    supplier_name    VARCHAR(150),
    supplier_cuit    VARCHAR(20),
    supplier_country VARCHAR(100),
    default_price    NUMERIC(12, 2),
    is_active        BOOLEAN,
    dw_updated_at    TIMESTAMP NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS dw.dim_customer (
    customer_key    SERIAL PRIMARY KEY,
    customer_id     INT NOT NULL UNIQUE,
    document_number VARCHAR(20),
    full_name       VARCHAR(150) NOT NULL,
    date_of_birth   DATE,                  -- NULL when the source value was impossible
    age_group       VARCHAR(10),
    city            VARCHAR(100),
    country_key     INT NOT NULL REFERENCES dw.dim_country (country_key),
    dw_updated_at   TIMESTAMP NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS dw.dim_user (
    user_key      SERIAL PRIMARY KEY,
    user_id       INT UNIQUE,              -- NULL for usernames seen in the log but not in the platform
    username      VARCHAR(50) NOT NULL UNIQUE,
    company_key   INT NOT NULL REFERENCES dw.dim_company (company_key),
    is_known_user BOOLEAN NOT NULL,
    is_active     BOOLEAN,
    dw_updated_at TIMESTAMP NOT NULL DEFAULT now()
);

-- one row per distinct user agent string
CREATE TABLE IF NOT EXISTS dw.dim_device (
    device_key      SERIAL PRIMARY KEY,
    user_agent_hash CHAR(32) NOT NULL UNIQUE, -- md5 of the user agent
    user_agent      TEXT NOT NULL,
    device_type     VARCHAR(10) NOT NULL,     -- Desktop, Mobile, Tablet, Bot, Other
    device_name     VARCHAR(100) NOT NULL,    -- iPhone, Windows PC, Samsung SM-S911B ...
    device_brand    VARCHAR(50),
    os_name         VARCHAR(50),
    browser_name    VARCHAR(50),
    is_bot          BOOLEAN NOT NULL
);

-- Facts have no foreign keys on purpose: FK checks made the load 2x slower. The ETL always looks the keys
-- up in the dimensions and uses -1 (unknown) when not found, so every key exists.

-- grain: one order line
CREATE TABLE IF NOT EXISTS dw.fact_sales (
    sales_key         BIGSERIAL PRIMARY KEY,
    order_item_id     BIGINT NOT NULL UNIQUE,
    order_id          BIGINT NOT NULL,
    order_number      VARCHAR(20) NOT NULL,
    date_key          INT NOT NULL,
    company_key       INT NOT NULL,
    customer_key      INT NOT NULL,
    product_key       INT NOT NULL,
    ship_country_key  INT NOT NULL,
    order_status      VARCHAR(15) NOT NULL,
    quantity          INT NOT NULL,
    unit_price        NUMERIC(12, 2) NOT NULL,
    line_amount       NUMERIC(14, 2) NOT NULL,
    catalog_price     NUMERIC(12, 2),
    order_datetime    TIMESTAMP NOT NULL,
    run_id            INT,
    dw_updated_at     TIMESTAMP NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_fact_sales_date ON dw.fact_sales (date_key);
CREATE INDEX IF NOT EXISTS ix_fact_sales_company ON dw.fact_sales (company_key);
CREATE INDEX IF NOT EXISTS ix_fact_sales_product ON dw.fact_sales (product_key);

-- grain: one valid weblog line
CREATE TABLE IF NOT EXISTS dw.fact_web_request (
    file_name    VARCHAR(255) NOT NULL,
    line_no      INT NOT NULL,
    date_key     INT NOT NULL,
    request_time TIMESTAMPTZ NOT NULL,
    user_key     INT NOT NULL,
    device_key   INT NOT NULL,
    country_key  INT NOT NULL,
    client_ip    INET NOT NULL,
    run_id       INT,
    -- only the natural key is indexed: the reports scan the whole table and every
    -- extra index made the load of millions of lines much slower
    PRIMARY KEY (file_name, line_no)
);

-- grain: one marketing lead (after removing duplicates)
CREATE TABLE IF NOT EXISTS dw.fact_marketing_lead (
    lead_key        SERIAL PRIMARY KEY,
    lead_id         VARCHAR(20) NOT NULL UNIQUE,
    date_key        INT NOT NULL,
    country_key     INT NOT NULL,
    company_key     INT NOT NULL,  -- matched by CUIT, -1 if not a client
    company_name    VARCHAR(150),
    cuit            VARCHAR(11),
    contact_name    VARCHAR(150),
    contact_email   VARCHAR(150),
    lead_source     VARCHAR(50),
    campaign        VARCHAR(100),
    status          VARCHAR(15) NOT NULL,
    estimated_value NUMERIC(14, 2),
    is_converted    BOOLEAN NOT NULL,
    run_id          INT,
    dw_updated_at   TIMESTAMP NOT NULL DEFAULT now()
);

-- calendar 2020 - 2030
INSERT INTO dw.dim_date
SELECT to_char(d, 'YYYYMMDD')::INT,
       d,
       extract(YEAR FROM d),
       extract(QUARTER FROM d),
       extract(MONTH FROM d),
       trim(to_char(d, 'Month')),
       to_char(d, 'YYYY-MM'),
       extract(DAY FROM d),
       extract(ISODOW FROM d),
       trim(to_char(d, 'Day')),
       extract(WEEK FROM d),
       extract(ISODOW FROM d) IN (6, 7)
FROM generate_series('2020-01-01'::DATE, '2030-12-31'::DATE, INTERVAL '1 day') AS d
ON CONFLICT (date_key) DO NOTHING;

-- unknown members
INSERT INTO dw.dim_date VALUES (-1, '1900-01-01', 1900, 1, 1, 'Unknown', '1900-01', 1, 1, 'Unknown', 1, FALSE)
ON CONFLICT (date_key) DO NOTHING;
INSERT INTO dw.dim_country (country_key, country_code, country_name) VALUES (-1, 'XX', 'Unknown')
ON CONFLICT (country_key) DO NOTHING;
INSERT INTO dw.dim_company (company_key, company_id, company_name, company_type, country_key)
VALUES (-1, -1, 'Unknown', 'UNKNOWN', -1) ON CONFLICT (company_key) DO NOTHING;
INSERT INTO dw.dim_product (product_key, product_id, product_name) VALUES (-1, -1, 'Unknown')
ON CONFLICT (product_key) DO NOTHING;
INSERT INTO dw.dim_customer (customer_key, customer_id, full_name, country_key) VALUES (-1, -1, 'Unknown', -1)
ON CONFLICT (customer_key) DO NOTHING;
INSERT INTO dw.dim_user (user_key, user_id, username, company_key, is_known_user) VALUES (-1, -1, '-', -1, FALSE)
ON CONFLICT (user_key) DO NOTHING;
INSERT INTO dw.dim_device (device_key, user_agent_hash, user_agent, device_type, device_name, is_bot)
VALUES (-1, md5('-'), '-', 'Other', 'Unknown', FALSE) ON CONFLICT (device_key) DO NOTHING;
