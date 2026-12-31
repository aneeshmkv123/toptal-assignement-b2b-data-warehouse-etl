"""
Runs the ETL into the data warehouse.

    python etl/run_etl.py                        first run = full load, after that incremental
    python etl/run_etl.py --full                 force a full load
    python etl/run_etl.py --fail-at load_weblog  stop with an error in a step (to test restart)
    python etl/run_etl.py --no-resume            do not continue the last failed run, start a new one
    python etl/run_etl.py --status               show the last runs

If the last run failed, the next run continues it: steps that already finished are skipped.
"""
import argparse
import logging
import os
import sys
import time

from db import dwh_connection, PROJECT_DIR
from metadata import RunTracker
from b2b import (extract_b2b, load_dim_country, load_dim_company, load_dim_product, load_dim_customer,
                 load_dim_user, load_fact_sales, update_watermarks)
from weblog import load_weblog
from leads import load_leads

JOB_NAME = "b2b_dwh"

STEPS = [
    ("reset_full_load", None),          # only for full loads, see run()
    ("extract_b2b", extract_b2b),
    ("load_dim_country", load_dim_country),
    ("load_dim_company", load_dim_company),
    ("load_dim_product", load_dim_product),
    ("load_dim_customer", load_dim_customer),
    ("load_dim_user", load_dim_user),
    ("load_fact_sales", load_fact_sales),
    ("load_weblog", load_weblog),
    ("load_leads", load_leads),
    ("update_watermarks", update_watermarks),
]

log = logging.getLogger("etl")


class Context:
    def __init__(self, tracker, dwh, fail_at):
        self.tracker = tracker
        self.dwh = dwh
        self.run_id = tracker.run_id
        self.load_type = tracker.load_type
        self.fail_at = fail_at


def reset_full_load(ctx):
    # a full load rebuilds the warehouse from the sources, so old rows (e.g. from regenerated
    # source data) can't clash with the new ones. dim_date, dim_country and the -1 rows are kept.
    cur = ctx.dwh.cursor()
    cur.execute("TRUNCATE dw.fact_sales, dw.fact_web_request, dw.fact_marketing_lead")
    for table, key in [("dim_user", "user_key"), ("dim_product", "product_key"), ("dim_customer", "customer_key"),
                       ("dim_device", "device_key"), ("dim_company", "company_key")]:
        cur.execute(f"DELETE FROM dw.{table} WHERE {key} <> -1")
    cur.execute("DELETE FROM etl.etl_watermark")
    cur.execute("DELETE FROM etl.etl_file_log")
    ctx.dwh.commit()
    return {}


def run(full, resume, fail_at):
    tracker = RunTracker(JOB_NAME)
    tracker.start(full=full, resume=resume)
    started = time.time()
    dwh = dwh_connection()
    ctx = Context(tracker, dwh, fail_at)

    try:
        for step_name, func in STEPS:
            if step_name in tracker.done_steps:
                tracker.skip_step(step_name, "finished in the failed run")
                continue
            if step_name == "reset_full_load":
                if tracker.load_type != "FULL":
                    tracker.skip_step(step_name, "incremental load")
                    continue
                func = reset_full_load

            step_id = tracker.start_step(step_name)
            step_started = time.time()
            log.info("  %-22s started", step_name)
            try:
                if fail_at == step_name and step_name not in ("load_weblog", "load_fact_sales"):
                    raise RuntimeError(f"simulated failure in {step_name}")
                counts = func(ctx) or {}
            except Exception as e:
                dwh.rollback()
                tracker.fail_step(step_id, e)
                raise
            tracker.finish_step(step_id, counts)
            log.info("  %-22s done in %.0fs %s", step_name, time.time() - step_started,
                     {k: v for k, v in counts.items() if v})
    except Exception as e:
        log.error("run %s FAILED: %s", tracker.run_id, e)
        log.error("run the ETL again to continue from the failed step")
        tracker.finish(error=e)
        dwh.close()
        return 1
    except KeyboardInterrupt:
        tracker.finish(error="interrupted by user")
        dwh.close()
        return 1

    tracker.finish()
    dwh.close()
    log.info("run %s finished in %.0fs", tracker.run_id, time.time() - started)
    return 0


def show_status():
    with dwh_connection() as conn:
        runs = conn.execute("""
            SELECT run_id, load_type, status, started_at::TIMESTAMP(0), finished_at::TIMESTAMP(0),
                   resumed_run_id, left(error_message, 60)
            FROM etl.etl_run ORDER BY run_id DESC LIMIT 5""").fetchall()
        print(f"{'run':>4} {'type':12} {'status':8} {'started (UTC)':20} {'finished (UTC)':20} {'resumes':>7}  error")
        for r in runs:
            print(f"{r[0]:>4} {r[1]:12} {r[2]:8} {str(r[3]):20} {str(r[4] or ''):20} {str(r[5] or ''):>7}  {r[6] or ''}")
        if not runs:
            return
        print(f"\nsteps of run {runs[0][0]}:")
        steps = conn.execute("""
            SELECT step_name, status, round(extract(EPOCH FROM finished_at - started_at)), rows_read, rows_inserted,
                   rows_updated, rows_rejected
            FROM etl.etl_step_run WHERE run_id = %s ORDER BY step_run_id""", (runs[0][0],)).fetchall()
        print(f"{'step':22} {'status':8} {'secs':>5} {'read':>10} {'inserted':>10} {'updated':>9} {'rejected':>9}")
        for s in steps:
            print(f"{s[0]:22} {s[1]:8} {str(s[2] if s[2] is not None else ''):>5} {s[3] or 0:>10,} {s[4] or 0:>10,} "
                  f"{s[5] or 0:>9,} {s[6] or 0:>9,}")


def main():
    parser = argparse.ArgumentParser(description="B2B data warehouse ETL")
    parser.add_argument("--full", action="store_true", help="full load instead of incremental")
    parser.add_argument("--no-resume", action="store_true", help="do not continue the last failed run")
    parser.add_argument("--fail-at", choices=[s[0] for s in STEPS], help="simulate a failure in this step")
    parser.add_argument("--status", action="store_true", help="show the last runs and exit")
    args = parser.parse_args()

    if args.status:
        show_status()
        return 0

    os.makedirs(os.path.join(PROJECT_DIR, "logs"), exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-5s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[logging.StreamHandler(), logging.FileHandler(os.path.join(PROJECT_DIR, "logs", "etl.log"))],
    )
    return run(args.full, not args.no_resume, args.fail_at)


if __name__ == "__main__":
    sys.exit(main())
