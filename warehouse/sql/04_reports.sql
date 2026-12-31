-- Report views on top of the star schema

CREATE SCHEMA IF NOT EXISTS report;

-- 1. top 5 devices used by B2B clients (logged in platform users, bots excluded)
CREATE OR REPLACE VIEW report.top_devices AS
SELECT d.device_name,
       d.device_type,
       count(DISTINCT f.user_key) AS users,
       count(*)                   AS requests,
       round(100.0 * count(DISTINCT f.user_key) /
             (SELECT count(DISTINCT user_key) FROM dw.fact_web_request w
              JOIN dw.dim_user u USING (user_key) WHERE u.is_known_user), 1) AS pct_of_users
FROM dw.fact_web_request f
JOIN dw.dim_user u ON u.user_key = f.user_key
JOIN dw.dim_device d ON d.device_key = f.device_key
WHERE u.is_known_user
  AND NOT d.is_bot
GROUP BY d.device_name, d.device_type
ORDER BY users DESC
LIMIT 5;

-- 2. most popular products in the country where most users log in from.
-- country of a login = country of the IP, country of a sale = country of the client company
CREATE OR REPLACE VIEW report.top_products_top_country AS
WITH top_country AS (
    SELECT f.country_key, count(DISTINCT f.user_key) AS users
    FROM dw.fact_web_request f
    JOIN dw.dim_user u ON u.user_key = f.user_key
    WHERE u.is_known_user
      AND f.country_key <> -1
    GROUP BY f.country_key
    ORDER BY users DESC
    LIMIT 1
)
SELECT c.country_name,
       tc.users                         AS users_logged_in,
       rank() OVER (ORDER BY sum(s.quantity) DESC) AS product_rank,
       p.product_name,
       p.category_name,
       p.supplier_name,
       sum(s.quantity)                  AS units_sold,
       sum(s.line_amount)               AS revenue,
       count(DISTINCT s.order_id)       AS orders
FROM top_country tc
JOIN dw.dim_country c ON c.country_key = tc.country_key
JOIN dw.dim_company co ON co.country_key = tc.country_key
JOIN dw.fact_sales s ON s.company_key = co.company_key
JOIN dw.dim_product p ON p.product_key = s.product_key
WHERE s.order_status <> 'CANCELLED'
GROUP BY c.country_name, tc.users, p.product_name, p.category_name, p.supplier_name
ORDER BY units_sold DESC
LIMIT 10;

-- 3. sales per month for the last 12 months (current month included, months without sales show 0)
CREATE OR REPLACE VIEW report.monthly_sales AS
WITH months AS (
    SELECT DISTINCT year_month, year, month, month_name
    FROM dw.dim_date
    WHERE full_date BETWEEN date_trunc('month', current_date) - INTERVAL '11 months' AND current_date
)
SELECT m.year_month,
       m.year,
       m.month_name,
       count(DISTINCT s.order_id)           AS orders,
       coalesce(sum(s.quantity), 0)         AS units_sold,
       coalesce(sum(s.line_amount), 0)      AS revenue,
       round(coalesce(sum(s.line_amount), 0) / nullif(count(DISTINCT s.order_id), 0), 2) AS avg_order_value
FROM months m
LEFT JOIN dw.dim_date d ON d.year_month = m.year_month
LEFT JOIN dw.fact_sales s ON s.date_key = d.date_key AND s.order_status <> 'CANCELLED'
GROUP BY m.year_month, m.year, m.month, m.month_name
ORDER BY m.year_month;
