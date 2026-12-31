# Run steps (from scratch)

Run all commands from the project folder. Docker Desktop must be running.

- **Create the virtual env** – Python env for the project
  ```
  python -m venv .venv
  ```

- **Activate it** – Windows (on Linux/Mac: `source .venv/bin/activate`)
  ```
  .venv\Scripts\activate
  ```

- **Install packages** – psycopg, Faker, openpyxl etc.
  ```
  pip install -r requirements.txt
  ```

- **Create the .env file** – DB connection settings (skip if it already exists)
  ```
  copy .env.example .env
  ```

- **Start the databases** – builds the Postgres image and starts the B2B DB (port 5432) and the DWH (port 5433). Tables are created automatically on first start
  ```
  docker compose up -d --build
  ```
  (- ** docker compose down -v will remove the volume too  **)

- **Check the containers are up** – both should show "running"
  ```
  docker compose ps
  ```

- **Fill the B2B database** – generates companies, products, customers, orders (~4 min, add `--scale 0.05` for a quick run)
  ```
  python b2b_database/generate_data.py
  ```

- **Generate the weblog files** – Apache log files in data/weblog/ (control the size with  --days (default 180) & --sessions(default 1500))
  ```
  python weblog/generate_weblog.py
  ```

- **Generate the marketing leads** – Excel file in data/marketing/ (control volume using --rows (Default: 20000))
  ```
  python marketing_leads/generate_leads.py
  ```

- **Run the ETL** – full load of all 3 sources into the warehouse (later runs are incremental) (to clear warehouse as a fresh one use --full)
  ```
  python etl/run_etl.py
  ```

- **Check the ETL run** – status of the last runs and their steps
  ```
  python etl/run_etl.py --status
  ```

- **Run the reports** – prints the 3 reports, saves CSVs and an interactive dashboard (report_dashboard.html, open it in a browser) to data/reports/
  ```
  python reports/run_reports.py
  ```

## Optional

- **Test the restart** – fails on purpose in the weblog step, then run `python etl/run_etl.py` again and it continues from there
  ```
  python etl/run_etl.py --fail-at load_weblog
  ```

- **Force a full reload**
  ```
  python etl/run_etl.py --full
  ```

- **Wipe everything and start again** – removes containers and data volumes
  ```
  docker compose down -v
  ```
