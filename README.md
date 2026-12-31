# B2B E-commerce Data Warehouse

ETL / data warehouse project for a B2B e-commerce site with three sources:

1. B2B platform database (PostgreSQL)
2. Web server log (Apache combined format)
3. Marketing leads spreadsheet (xlsx)

## Project structure

```
b2b_database/      source database: schema design (xlsx), DDL, data generation
weblog/            weblog generator
marketing_leads/   marketing leads spreadsheet generator
warehouse/         data warehouse design (xlsx) and DDL
docker/            postgres image used by both databases
etl/               ETL (python + SQL)
reports/           prints the reports, saves csv
docs/              diagrams and notes
```

## Setup

Requirements: Docker Desktop, Python 3.11+

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt

copy .env.example .env          # Windows (cp on Linux/Mac)
docker compose up -d
```

This starts two PostgreSQL 16 containers:

| container | port | database | user / password | created from |
|---|---|---|---|---|
| b2b_db | 5432 | b2b_platform | b2b_user / b2b_pass | `b2b_database/sql` |
| dwh_db | 5433 | dwh | dwh_user / dwh_pass | `warehouse/sql` |

The SQL files run automatically the first time a container starts. To recreate both databases from scratch:

```bash
docker compose down -v
docker compose up -d
```

Check the connection:

```bash
python b2b_database/db.py
```

## Source data

### B2B database

Fill the B2B database with generated data (takes ~4 min, use `--scale 0.05` for a quick run):

```bash
python b2b_database/generate_data.py
```

It deletes old data first, so it can be run again any time. Same `--seed` gives the same data.
Order dates cover the last 18 months up to today.

| table | rows |
|---|---|
| company | 300 (250 clients, 50 suppliers) |
| product | 3,000 |
| catalog | ~60,000 |
| customer | 100,000 |
| company_customer | ~120,000 |
| platform_user | ~1,800 |
| orders | 500,000 |
| order_item | ~1,400,000 |

Some bad data is added on purpose for the ETL to handle: ~1% of company CUITs have a wrong check digit,
~0.5% of customers have an impossible birth date, ~3% of order lines have a price different from the catalog.

### Weblog

Needs the B2B database to be filled first (usernames are taken from `platform_user`).

```bash
python weblog/generate_weblog.py                         # 180 days, ~3.7M lines, ~850 MB
python weblog/generate_weblog.py --days 7 --sessions 200 # small run
```

Files are written to `data/weblog/access_YYYYMMDD.log`, one per day, in Apache combined format:

```
190.26.11.11 - acardona [15/Dec/2026:00:31:35 -0300] "POST /login HTTP/1.1" 302 18387 "https://b2b.example.com/" "Mozilla/5.0 (...)"
```

- logged in users (username from the B2B db), anonymous visitors (`-`) and bots
- each user has 1-3 devices and a few IPs from their country; some log in from other countries
- IPs are taken from `weblog/ip_country_ranges.csv`, a simplified IP to country table (not real GeoIP data);
  the ETL uses the same file to find the country of an IP
- ~0.5% damaged lines (cut lines, invalid IPs, bad dates, garbage) and ~1% unknown usernames

### Marketing leads

Needs the B2B database to be filled first (converted leads use real company CUITs).

```bash
python marketing_leads/generate_leads.py               # 20,000 leads
```

Writes `data/marketing/marketing_leads.xlsx`, sheet `leads`, columns:
`lead_id, company_name, cuit, contact_name, contact_email, contact_phone, country, lead_source, campaign, status,
estimated_value, created_date`

- ~70% of the client companies in the B2B db appear as a `CONVERTED` lead (same CUIT, lead date before the company was created)
- the rest are prospects (NEW, CONTACTED, QUALIFIED, LOST) from the last 2 years
- messy like a real spreadsheet: CUIT with or without dashes, country as name or code in different case,
  status in different case
- ~2% duplicated leads (sometimes with a newer status) and ~4% rows with errors: wrong CUIT check digit, invalid CUIT,
  bad email, empty company name, text in `estimated_value`, future or text dates, unknown status

## Data warehouse

Design: `warehouse/dwh_design.xlsx`. Schemas in the `dwh` database:

- `staging` - copy of the source data for the current run
- `dw` - star schema
  - dimensions: `dim_date`, `dim_country`, `dim_company`, `dim_product` (with supplier and category),
    `dim_customer`, `dim_user`, `dim_device`
  - facts: `fact_sales` (order line), `fact_web_request` (weblog line), `fact_marketing_lead` (lead)
  - every dimension has an unknown row with key `-1`
- `report` - views for the reports: `top_devices`, `top_products_top_country`, `monthly_sales`
- `etl` - `etl_run`, `etl_step_run`, `etl_watermark`, `etl_file_log`, `data_issue`

Assumptions:

- B2B clients in the weblog = logged in users that exist in `platform_user`; bots are excluded
- country of a login = country of the client IP; country of a sale = country of the client company
- "last year" = last 12 months including the current month; cancelled orders are not counted as sales

## ETL

Hand coded in Python + SQL (`etl/`). Python reads the files and moves data with `COPY`, the transformations
are set based SQL inside the warehouse.

```bash
python etl/run_etl.py                        # first run = full load, after that incremental
python etl/run_etl.py --full                 # force a full reload
python etl/run_etl.py --status               # last runs and their steps
python etl/run_etl.py --fail-at load_weblog  # simulate a failure to test the restart
```

Steps, in order:

| step | what it does |
|---|---|
| reset_full_load | full load only: empties the facts and dimensions (dim_date, dim_country and the -1 rows stay), clears watermarks and the processed files list |
| extract_b2b | B2B tables -> staging (`COPY TO STDOUT` streamed into `COPY FROM STDIN`); incremental = rows with `updated_at` after the watermark |
| load_dim_country | countries from the B2B db and the IP ranges file |
| load_dim_company | upsert, CUIT check digit validation |
| load_dim_product | upsert, supplier and category flattened in |
| load_dim_customer | upsert, impossible birth dates set to NULL, age group |
| load_dim_user | upsert of platform users |
| load_fact_sales | upsert of order lines in batches of 250k, each batch committed |
| load_weblog | parse log files line by line, one transaction per file; new devices and unknown usernames added to the dimensions |
| load_leads | read the xlsx, clean, remove duplicates, upsert, link converted leads to companies by CUIT |
| update_watermarks | save the new watermarks (only at the end, so a failed run never moves them) |

**Restart.** Every run and step is saved in `etl.etl_run` / `etl.etl_step_run` (start, finish, status, row counts,
error). When a run fails, the next run continues it: steps that finished are skipped (status `SKIPPED`), the
failed step runs again. Inside `load_weblog` every file is committed on its own and recorded in `etl.etl_file_log`,
so the restart continues from the first file that was not loaded. All loads are upserts on the natural key, so
running a step twice does not create duplicates. A run killed with ctrl+c or a crash is marked `FAILED` /
`interrupted` by the next run.

**Incremental loads.** B2B tables are extracted from `watermark - 1 day`. The small overlap catches rows committed
late or written with a different clock; rows read twice are not changed because the loads are upserts that only
update when a value is different. Weblog and leads files are skipped when they were already loaded with the same size.

**Bad data.** Every problem is written to `etl.data_issue` with the source, the record, the reason and what was done:
`REJECTED` (not loaded), `FIXED` (loaded with a corrected value) or `FLAGGED` (loaded as is). Rules are in
`warehouse/dwh_design.xlsx`, sheet `ETL_Rules`.

```sql
SELECT source, issue, action, count(*) FROM etl.data_issue GROUP BY 1, 2, 3 ORDER BY 4 DESC;
```

## Reports

```bash
python reports/run_reports.py      # prints the 3 reports and saves them as csv in data/reports/
```

Or query the views directly: `report.top_devices`, `report.top_products_top_country`, `report.monthly_sales`.

The same run also writes `data/reports/report_dashboard.html` (built by `reports/dashboard.py` with plotly).
It is a single file with the plotly library inside, so it opens offline in any browser. It has KPI cards and
10 interactive charts: the 3 reports, revenue by client country (map), revenue by category per month,
top suppliers, a weekday x hour heatmap of user activity, traffic by device type, leads by source and
status, and the data quality issues of the last full load.

## Run everything from scratch

```bash
docker compose down -v && docker compose up -d
python b2b_database/generate_data.py
python weblog/generate_weblog.py
python marketing_leads/generate_leads.py
python etl/run_etl.py
python reports/run_reports.py
```
