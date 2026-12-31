"""
B2B platform database: extract to staging, then load dimensions and fact_sales.
"""
import csv
import logging
from datetime import datetime, timedelta

from psycopg import sql

from db import b2b_connection, IP_RANGES_FILE
from metadata import upsert

log = logging.getLogger("etl")

FACT_BATCH_SIZE = 250_000
# incremental extracts start a bit before the watermark, to catch rows committed late or written with a
# slightly different clock. Reading a row twice is fine, the loads are upserts.
WATERMARK_LOOKBACK = timedelta(days=1)

# staging table -> (query on the source db, column used for the watermark)
EXTRACTS = {
    "stg_country": ("SELECT country_code, country_name FROM country", None),
    "stg_company": ("""
        SELECT company_id, cuit, company_name, company_type, email, phone, address, city, country_code,
               created_at, updated_at
        FROM company WHERE updated_at > {}""", "updated_at"),
    "stg_product": ("""
        SELECT p.product_id, p.supplier_id, c.category_name, p.sku, p.product_name, p.default_price, p.is_active,
               p.created_at, p.updated_at
        FROM product p JOIN product_category c ON c.category_id = p.category_id
        WHERE p.updated_at > {}""", "updated_at"),
    "stg_customer": ("""
        SELECT customer_id, document_number, full_name, date_of_birth, email, city, country_code,
               created_at, updated_at
        FROM customer WHERE updated_at > {}""", "updated_at"),
    "stg_platform_user": ("""
        SELECT user_id, company_id, username, is_active, created_at, updated_at
        FROM platform_user WHERE updated_at > {}""", "updated_at"),
    "stg_order_line": ("""
        SELECT oi.order_item_id, o.order_id, o.order_number, o.company_id, o.customer_id, o.order_date, o.status,
               o.shipping_country, oi.product_id, oi.quantity, oi.unit_price, oi.line_amount,
               c.price AS catalog_price, o.updated_at
        FROM orders o
        JOIN order_item oi ON oi.order_id = o.order_id
        LEFT JOIN catalog c ON c.company_id = o.company_id AND c.product_id = oi.product_id
        WHERE o.updated_at > {}""", "updated_at"),
}


def extract_b2b(ctx):
    """copies source tables into staging. Full load takes everything, incremental only rows changed after
    the watermark. Data is streamed with COPY OUT -> COPY IN, nothing is kept in memory."""
    cur = ctx.dwh.cursor()
    watermarks = dict(cur.execute("SELECT source_name, last_value FROM etl.etl_watermark").fetchall())
    total = 0
    with b2b_connection() as src:
        src_cur = src.cursor()
        for table, (query, wm_column) in EXTRACTS.items():
            since = datetime(1900, 1, 1)
            if ctx.load_type == "INCREMENTAL" and table in watermarks:
                since = watermarks[table] - WATERMARK_LOOKBACK
            query = sql.SQL(query).format(sql.Literal(since)) if wm_column else sql.SQL(query)
            cur.execute(sql.SQL("TRUNCATE staging.{}").format(sql.Identifier(table)))
            copy_out = sql.SQL("COPY ({}) TO STDOUT").format(query)
            copy_in = sql.SQL("COPY staging.{} FROM STDIN").format(sql.Identifier(table))
            with src_cur.copy(copy_out) as out, cur.copy(copy_in) as inp:
                for data in out:
                    inp.write(data)
            count = cur.execute(sql.SQL("SELECT count(*) FROM staging.{}").format(sql.Identifier(table))).fetchone()[0]
            log.info("    %-18s %10s rows (since %s)", table, f"{count:,}", since if wm_column else "-")
            total += count
    cur.execute("ANALYZE staging.stg_order_line")
    ctx.dwh.commit()
    return {"read": total, "inserted": total}


def load_dim_country(ctx):
    cur = ctx.dwh.cursor()
    # countries from the B2B db plus the ones only known from the IP ranges file
    with open(IP_RANGES_FILE) as f:
        extra = {(r["country_code"], r["country_name"]) for r in csv.DictReader(f)}
    cur.execute("CREATE TEMP TABLE tmp_country (country_code CHAR(2), country_name VARCHAR(100)) ON COMMIT DROP")
    cur.execute("INSERT INTO tmp_country SELECT country_code, country_name FROM staging.stg_country")
    cur.executemany("INSERT INTO tmp_country VALUES (%s, %s)", list(extra))
    inserted, updated = upsert(cur, """
        INSERT INTO dw.dim_country (country_code, country_name)
        SELECT DISTINCT ON (country_code) country_code, country_name FROM tmp_country
        ON CONFLICT (country_code) DO UPDATE SET country_name = EXCLUDED.country_name
        WHERE dw.dim_country.country_name IS DISTINCT FROM EXCLUDED.country_name
        RETURNING (xmax = 0) AS inserted""")
    ctx.dwh.commit()
    return {"inserted": inserted, "updated": updated}


def load_dim_company(ctx):
    cur = ctx.dwh.cursor()
    read = cur.execute("SELECT count(*) FROM staging.stg_company").fetchone()[0]
    inserted, updated = upsert(cur, """
        INSERT INTO dw.dim_company (company_id, cuit, cuit_is_valid, company_name, company_type, city,
                                    country_key, created_at)
        SELECT s.company_id, s.cuit, etl.is_valid_cuit(s.cuit), s.company_name, s.company_type, s.city,
               coalesce(c.country_key, -1), s.created_at
        FROM staging.stg_company s
        LEFT JOIN dw.dim_country c ON c.country_code = s.country_code
        ON CONFLICT (company_id) DO UPDATE SET
            cuit = EXCLUDED.cuit, cuit_is_valid = EXCLUDED.cuit_is_valid, company_name = EXCLUDED.company_name,
            company_type = EXCLUDED.company_type, city = EXCLUDED.city, country_key = EXCLUDED.country_key,
            created_at = EXCLUDED.created_at, dw_updated_at = now()
        WHERE (dw.dim_company.cuit, dw.dim_company.company_name, dw.dim_company.company_type,
               dw.dim_company.city, dw.dim_company.country_key)
              IS DISTINCT FROM
              (EXCLUDED.cuit, EXCLUDED.company_name, EXCLUDED.company_type, EXCLUDED.city, EXCLUDED.country_key)
        RETURNING (xmax = 0) AS inserted""")

    cur.execute("""
        INSERT INTO etl.data_issue (run_id, source, record_ref, raw_record, issue, action)
        SELECT %s, 'b2b.company', 'company_id=' || company_id, cuit, 'invalid CUIT check digit', 'FLAGGED'
        FROM staging.stg_company WHERE NOT etl.is_valid_cuit(cuit)""", (ctx.run_id,))
    flagged = cur.rowcount
    ctx.dwh.commit()
    return {"read": read, "inserted": inserted, "updated": updated, "rejected": 0, "flagged": flagged}


def load_dim_product(ctx):
    cur = ctx.dwh.cursor()
    read = cur.execute("SELECT count(*) FROM staging.stg_product").fetchone()[0]
    inserted, updated = upsert(cur, """
        INSERT INTO dw.dim_product (product_id, sku, product_name, category_name, supplier_id, supplier_name,
                                    supplier_cuit, supplier_country, default_price, is_active)
        SELECT s.product_id, s.sku, s.product_name, s.category_name, s.supplier_id,
               coalesce(co.company_name, 'Unknown'), co.cuit, cn.country_name, s.default_price, s.is_active
        FROM staging.stg_product s
        LEFT JOIN dw.dim_company co ON co.company_id = s.supplier_id
        LEFT JOIN dw.dim_country cn ON cn.country_key = co.country_key
        ON CONFLICT (product_id) DO UPDATE SET
            sku = EXCLUDED.sku, product_name = EXCLUDED.product_name, category_name = EXCLUDED.category_name,
            supplier_id = EXCLUDED.supplier_id, supplier_name = EXCLUDED.supplier_name,
            supplier_cuit = EXCLUDED.supplier_cuit, supplier_country = EXCLUDED.supplier_country,
            default_price = EXCLUDED.default_price, is_active = EXCLUDED.is_active, dw_updated_at = now()
        WHERE (dw.dim_product.sku, dw.dim_product.product_name, dw.dim_product.category_name,
               dw.dim_product.supplier_id, dw.dim_product.supplier_name, dw.dim_product.default_price,
               dw.dim_product.is_active)
              IS DISTINCT FROM
              (EXCLUDED.sku, EXCLUDED.product_name, EXCLUDED.category_name, EXCLUDED.supplier_id,
               EXCLUDED.supplier_name, EXCLUDED.default_price, EXCLUDED.is_active)
        RETURNING (xmax = 0) AS inserted""")

    # supplier changed but its products did not: refresh the flattened supplier columns
    cur.execute("""
        UPDATE dw.dim_product p
        SET supplier_name = co.company_name, supplier_cuit = co.cuit, supplier_country = cn.country_name,
            dw_updated_at = now()
        FROM dw.dim_company co
        JOIN dw.dim_country cn ON cn.country_key = co.country_key
        WHERE p.supplier_id = co.company_id
          AND co.company_id IN (SELECT company_id FROM staging.stg_company)
          AND (p.supplier_name, p.supplier_cuit, p.supplier_country)
              IS DISTINCT FROM (co.company_name, co.cuit, cn.country_name)""")
    updated += cur.rowcount
    ctx.dwh.commit()
    return {"read": read, "inserted": inserted, "updated": updated}


def load_dim_customer(ctx):
    cur = ctx.dwh.cursor()
    read = cur.execute("SELECT count(*) FROM staging.stg_customer").fetchone()[0]

    cur.execute("""
        INSERT INTO etl.data_issue (run_id, source, record_ref, raw_record, issue, action)
        SELECT %s, 'b2b.customer', 'customer_id=' || customer_id, date_of_birth::TEXT,
               CASE WHEN date_of_birth > current_date THEN 'date of birth in the future'
                    ELSE 'date of birth older than 110 years' END,
               'FIXED'
        FROM staging.stg_customer
        WHERE date_of_birth > current_date OR date_of_birth < current_date - INTERVAL '110 years'""",
        (ctx.run_id,))
    fixed = cur.rowcount

    inserted, updated = upsert(cur, """
        INSERT INTO dw.dim_customer (customer_id, document_number, full_name, date_of_birth, age_group, city,
                                     country_key)
        SELECT s.customer_id, s.document_number, s.full_name, s.dob,
               CASE WHEN s.dob IS NULL THEN 'Unknown'
                    WHEN age(s.dob) < INTERVAL '26 years' THEN '18-25'
                    WHEN age(s.dob) < INTERVAL '36 years' THEN '26-35'
                    WHEN age(s.dob) < INTERVAL '51 years' THEN '36-50'
                    WHEN age(s.dob) < INTERVAL '66 years' THEN '51-65'
                    ELSE '65+' END,
               s.city, coalesce(c.country_key, -1)
        FROM (
            SELECT *, CASE WHEN date_of_birth > current_date
                             OR date_of_birth < current_date - INTERVAL '110 years' THEN NULL
                           ELSE date_of_birth END AS dob
            FROM staging.stg_customer
        ) s
        LEFT JOIN dw.dim_country c ON c.country_code = s.country_code
        ON CONFLICT (customer_id) DO UPDATE SET
            document_number = EXCLUDED.document_number, full_name = EXCLUDED.full_name,
            date_of_birth = EXCLUDED.date_of_birth, age_group = EXCLUDED.age_group, city = EXCLUDED.city,
            country_key = EXCLUDED.country_key, dw_updated_at = now()
        WHERE (dw.dim_customer.document_number, dw.dim_customer.full_name, dw.dim_customer.date_of_birth,
               dw.dim_customer.age_group, dw.dim_customer.city, dw.dim_customer.country_key)
              IS DISTINCT FROM
              (EXCLUDED.document_number, EXCLUDED.full_name, EXCLUDED.date_of_birth, EXCLUDED.age_group,
               EXCLUDED.city, EXCLUDED.country_key)
        RETURNING (xmax = 0) AS inserted""")
    ctx.dwh.commit()
    return {"read": read, "inserted": inserted, "updated": updated, "fixed": fixed}


def load_dim_user(ctx):
    cur = ctx.dwh.cursor()
    read = cur.execute("SELECT count(*) FROM staging.stg_platform_user").fetchone()[0]
    # username is the key, an unknown user created from the weblog becomes known when it shows up here
    inserted, updated = upsert(cur, """
        INSERT INTO dw.dim_user (user_id, username, company_key, is_known_user, is_active)
        SELECT s.user_id, s.username, coalesce(c.company_key, -1), TRUE, s.is_active
        FROM staging.stg_platform_user s
        LEFT JOIN dw.dim_company c ON c.company_id = s.company_id
        ON CONFLICT (username) DO UPDATE SET
            user_id = EXCLUDED.user_id, company_key = EXCLUDED.company_key, is_known_user = TRUE,
            is_active = EXCLUDED.is_active, dw_updated_at = now()
        WHERE (dw.dim_user.user_id, dw.dim_user.company_key, dw.dim_user.is_known_user, dw.dim_user.is_active)
              IS DISTINCT FROM (EXCLUDED.user_id, EXCLUDED.company_key, TRUE, EXCLUDED.is_active)
        RETURNING (xmax = 0) AS inserted""")
    ctx.dwh.commit()
    return {"read": read, "inserted": inserted, "updated": updated}


def load_fact_sales(ctx):
    """loaded in batches of order_item_id, each batch is committed on its own"""
    cur = ctx.dwh.cursor()
    read, low, high = cur.execute(
        "SELECT count(*), min(order_item_id), max(order_item_id) FROM staging.stg_order_line").fetchone()
    if not read:
        return {"read": 0}

    inserted = updated = 0
    batch_no = 0
    for start in range(low, high + 1, FACT_BATCH_SIZE):
        ins, upd = upsert(cur, """
            INSERT INTO dw.fact_sales (order_item_id, order_id, order_number, date_key, company_key, customer_key,
                                       product_key, ship_country_key, order_status, quantity, unit_price,
                                       line_amount, catalog_price, order_datetime, run_id)
            SELECT s.order_item_id, s.order_id, s.order_number, coalesce(d.date_key, -1),
                   coalesce(co.company_key, -1), coalesce(cu.customer_key, -1), coalesce(p.product_key, -1),
                   coalesce(cn.country_key, -1), s.status, s.quantity, s.unit_price, s.line_amount,
                   s.catalog_price, s.order_date, %(run_id)s
            FROM staging.stg_order_line s
            LEFT JOIN dw.dim_date d ON d.full_date = s.order_date::DATE
            LEFT JOIN dw.dim_company co ON co.company_id = s.company_id
            LEFT JOIN dw.dim_customer cu ON cu.customer_id = s.customer_id
            LEFT JOIN dw.dim_product p ON p.product_id = s.product_id
            LEFT JOIN dw.dim_country cn ON cn.country_code = s.shipping_country
            WHERE s.order_item_id >= %(start)s AND s.order_item_id < %(end)s
            ON CONFLICT (order_item_id) DO UPDATE SET
                date_key = EXCLUDED.date_key, company_key = EXCLUDED.company_key,
                customer_key = EXCLUDED.customer_key, product_key = EXCLUDED.product_key,
                ship_country_key = EXCLUDED.ship_country_key, order_status = EXCLUDED.order_status,
                quantity = EXCLUDED.quantity, unit_price = EXCLUDED.unit_price, line_amount = EXCLUDED.line_amount,
                catalog_price = EXCLUDED.catalog_price, order_datetime = EXCLUDED.order_datetime,
                run_id = EXCLUDED.run_id, dw_updated_at = now()
            WHERE (dw.fact_sales.order_status, dw.fact_sales.quantity, dw.fact_sales.unit_price,
                   dw.fact_sales.line_amount, dw.fact_sales.catalog_price, dw.fact_sales.company_key,
                   dw.fact_sales.customer_key, dw.fact_sales.product_key, dw.fact_sales.ship_country_key)
                  IS DISTINCT FROM
                  (EXCLUDED.order_status, EXCLUDED.quantity, EXCLUDED.unit_price, EXCLUDED.line_amount,
                   EXCLUDED.catalog_price, EXCLUDED.company_key, EXCLUDED.customer_key, EXCLUDED.product_key,
                   EXCLUDED.ship_country_key)
            RETURNING (xmax = 0) AS inserted""",
            {"run_id": ctx.run_id, "start": start, "end": start + FACT_BATCH_SIZE})
        ctx.dwh.commit()
        inserted += ins
        updated += upd
        batch_no += 1
        log.info("    batch %d: order_item_id %s-%s, %s inserted, %s updated",
                 batch_no, start, start + FACT_BATCH_SIZE - 1, f"{ins:,}", f"{upd:,}")
        if ctx.fail_at == "load_fact_sales":
            raise RuntimeError("simulated failure in load_fact_sales after the first batch")

    # rows that could not be linked to a dimension
    cur.execute("""
        INSERT INTO etl.data_issue (run_id, source, record_ref, issue, action)
        SELECT %s, 'b2b.order_item', 'order_item_id=' || order_item_id, 'order line with unknown company, '
               'customer or product', 'FLAGGED'
        FROM dw.fact_sales
        WHERE run_id = %s AND (company_key = -1 OR customer_key = -1 OR product_key = -1)""",
        (ctx.run_id, ctx.run_id))
    ctx.dwh.commit()
    return {"read": read, "inserted": inserted, "updated": updated}


def update_watermarks(ctx):
    """saved at the end of the run, so a failed run never moves the watermark"""
    cur = ctx.dwh.cursor()
    count = 0
    for table, (_, wm_column) in EXTRACTS.items():
        if not wm_column:
            continue
        cur.execute(sql.SQL("""
            INSERT INTO etl.etl_watermark (source_name, last_value, run_id, updated_at)
            SELECT %s, max({col}), %s, now() FROM staging.{table} HAVING max({col}) IS NOT NULL
            ON CONFLICT (source_name) DO UPDATE SET last_value = EXCLUDED.last_value, run_id = EXCLUDED.run_id,
                updated_at = now()""").format(col=sql.Identifier(wm_column), table=sql.Identifier(table)),
            (table, ctx.run_id))
        count += cur.rowcount
    for table in ("dim_company", "dim_product", "dim_customer", "dim_user", "fact_sales", "fact_web_request",
                  "fact_marketing_lead"):
        cur.execute(sql.SQL("ANALYZE dw.{}").format(sql.Identifier(table)))
    ctx.dwh.commit()
    return {"updated": count}
