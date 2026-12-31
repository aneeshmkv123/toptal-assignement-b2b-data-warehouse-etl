-- B2B platform source database (PostgreSQL)

CREATE TABLE IF NOT EXISTS country (
    country_code CHAR(2) PRIMARY KEY,
    country_name VARCHAR(100) NOT NULL
);

-- clients and suppliers live in the same table, company_type tells them apart
CREATE TABLE IF NOT EXISTS company (
    company_id   SERIAL PRIMARY KEY,
    cuit         CHAR(11) NOT NULL UNIQUE,
    company_name VARCHAR(150) NOT NULL,
    company_type VARCHAR(10) NOT NULL CHECK (company_type IN ('CLIENT', 'SUPPLIER')),
    email        VARCHAR(150),
    phone        VARCHAR(30),
    address      VARCHAR(200),
    city         VARCHAR(100),
    country_code CHAR(2) NOT NULL REFERENCES country (country_code),
    created_at   TIMESTAMP NOT NULL DEFAULT now(),
    updated_at   TIMESTAMP NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS product_category (
    category_id   SERIAL PRIMARY KEY,
    category_name VARCHAR(100) NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS product (
    product_id    SERIAL PRIMARY KEY,
    supplier_id   INT NOT NULL REFERENCES company (company_id),
    category_id   INT NOT NULL REFERENCES product_category (category_id),
    sku           VARCHAR(30) NOT NULL UNIQUE,
    product_name  VARCHAR(150) NOT NULL,
    default_price NUMERIC(12, 2) NOT NULL CHECK (default_price >= 0),
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMP NOT NULL DEFAULT now(),
    updated_at    TIMESTAMP NOT NULL DEFAULT now()
);

-- price list of each client company
CREATE TABLE IF NOT EXISTS catalog (
    catalog_id  SERIAL PRIMARY KEY,
    company_id  INT NOT NULL REFERENCES company (company_id),
    product_id  INT NOT NULL REFERENCES product (product_id),
    price       NUMERIC(12, 2) NOT NULL CHECK (price >= 0),
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMP NOT NULL DEFAULT now(),
    updated_at  TIMESTAMP NOT NULL DEFAULT now(),
    UNIQUE (company_id, product_id)
);

-- end customers (people)
CREATE TABLE IF NOT EXISTS customer (
    customer_id     SERIAL PRIMARY KEY,
    document_number VARCHAR(20) NOT NULL UNIQUE,
    full_name       VARCHAR(150) NOT NULL,
    date_of_birth   DATE NOT NULL,
    email           VARCHAR(150),
    phone           VARCHAR(30),
    city            VARCHAR(100),
    country_code    CHAR(2) REFERENCES country (country_code),
    created_at      TIMESTAMP NOT NULL DEFAULT now(),
    updated_at      TIMESTAMP NOT NULL DEFAULT now()
);

-- a company can have many customers and a customer can buy through many companies
CREATE TABLE IF NOT EXISTS company_customer (
    company_id  INT NOT NULL REFERENCES company (company_id),
    customer_id INT NOT NULL REFERENCES customer (customer_id),
    created_at  TIMESTAMP NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, customer_id)
);

-- users of client companies who log into the website (username shows up in the weblog)
CREATE TABLE IF NOT EXISTS platform_user (
    user_id    SERIAL PRIMARY KEY,
    company_id INT NOT NULL REFERENCES company (company_id),
    username   VARCHAR(50) NOT NULL UNIQUE,
    email      VARCHAR(150),
    is_active  BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP NOT NULL DEFAULT now(),
    updated_at TIMESTAMP NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS orders (
    order_id         BIGSERIAL PRIMARY KEY,
    order_number     VARCHAR(20) NOT NULL UNIQUE,
    company_id       INT NOT NULL REFERENCES company (company_id),
    customer_id      INT NOT NULL REFERENCES customer (customer_id),
    order_date       TIMESTAMP NOT NULL,
    status           VARCHAR(15) NOT NULL CHECK (status IN ('PLACED', 'SHIPPED', 'DELIVERED', 'CANCELLED')),
    shipping_address VARCHAR(200),
    shipping_city    VARCHAR(100),
    shipping_country CHAR(2) REFERENCES country (country_code),
    total_amount     NUMERIC(14, 2) NOT NULL DEFAULT 0,
    created_at       TIMESTAMP NOT NULL DEFAULT now(),
    updated_at       TIMESTAMP NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS order_item (
    order_item_id BIGSERIAL PRIMARY KEY,
    order_id      BIGINT NOT NULL REFERENCES orders (order_id),
    product_id    INT NOT NULL REFERENCES product (product_id),
    quantity      INT NOT NULL CHECK (quantity > 0),
    unit_price    NUMERIC(12, 2) NOT NULL CHECK (unit_price >= 0),
    line_amount   NUMERIC(14, 2) NOT NULL,
    created_at    TIMESTAMP NOT NULL DEFAULT now(),
    UNIQUE (order_id, product_id)
);

-- indexes for joins and for incremental extracts on updated_at
CREATE INDEX IF NOT EXISTS ix_company_country ON company (country_code);
CREATE INDEX IF NOT EXISTS ix_product_supplier ON product (supplier_id);
CREATE INDEX IF NOT EXISTS ix_catalog_product ON catalog (product_id);
CREATE INDEX IF NOT EXISTS ix_platform_user_company ON platform_user (company_id);
CREATE INDEX IF NOT EXISTS ix_orders_company ON orders (company_id);
CREATE INDEX IF NOT EXISTS ix_orders_customer ON orders (customer_id);
CREATE INDEX IF NOT EXISTS ix_orders_order_date ON orders (order_date);
CREATE INDEX IF NOT EXISTS ix_orders_updated_at ON orders (updated_at);
CREATE INDEX IF NOT EXISTS ix_order_item_product ON order_item (product_id);
