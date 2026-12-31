"""
Run and step tracking in the etl schema.
Uses its own autocommit connection so the status is saved even when the data transaction fails.
"""
import logging

from db import dwh_connection

log = logging.getLogger("etl")


class RunTracker:
    def __init__(self, job_name):
        self.job_name = job_name
        self.conn = dwh_connection(autocommit=True)
        self.run_id = None
        self.load_type = None
        self.done_steps = set()

    def start(self, full=False, resume=True):
        # runs left in RUNNING were killed (ctrl+c, crash), mark them as failed
        self.conn.execute("""
            UPDATE etl.etl_run SET status = 'FAILED', finished_at = now(),
                   error_message = coalesce(error_message, 'interrupted')
            WHERE status = 'RUNNING' AND job_name = %s""", (self.job_name,))
        self.conn.execute("""
            UPDATE etl.etl_step_run SET status = 'FAILED', finished_at = now(),
                   error_message = coalesce(error_message, 'interrupted')
            WHERE status = 'RUNNING'""")
        self.conn.execute("UPDATE etl.etl_file_log SET status = 'FAILED' WHERE status = 'RUNNING'")

        last = self.conn.execute("""
            SELECT run_id, status, load_type FROM etl.etl_run
            WHERE job_name = %s ORDER BY run_id DESC LIMIT 1""", (self.job_name,)).fetchone()
        has_success = self.conn.execute(
            "SELECT 1 FROM etl.etl_run WHERE job_name = %s AND status = 'SUCCESS'", (self.job_name,)).fetchone()

        resumed_run_id = None
        if last and last[1] == "FAILED" and resume and not full:
            # continue the failed run: same load type, skip the steps that already finished
            resumed_run_id, self.load_type = last[0], last[2]
            rows = self.conn.execute("""
                SELECT step_name FROM etl.etl_step_run
                WHERE run_id = %s AND status IN ('SUCCESS', 'SKIPPED')""", (resumed_run_id,)).fetchall()
            self.done_steps = {r[0] for r in rows}
        else:
            self.load_type = "FULL" if full or not has_success else "INCREMENTAL"

        self.run_id = self.conn.execute("""
            INSERT INTO etl.etl_run (job_name, load_type, status, resumed_run_id)
            VALUES (%s, %s, 'RUNNING', %s) RETURNING run_id""",
            (self.job_name, self.load_type, resumed_run_id)).fetchone()[0]

        if resumed_run_id:
            log.info("run %s started, resuming failed run %s (%s load), finished steps: %s",
                     self.run_id, resumed_run_id, self.load_type, ", ".join(sorted(self.done_steps)) or "none")
        else:
            log.info("run %s started (%s load)", self.run_id, self.load_type)

    def skip_step(self, step_name, reason):
        self.conn.execute("""
            INSERT INTO etl.etl_step_run (run_id, step_name, status, finished_at, error_message)
            VALUES (%s, %s, 'SKIPPED', now(), %s)""", (self.run_id, step_name, reason))
        log.info("  %-22s skipped (%s)", step_name, reason)

    def start_step(self, step_name):
        return self.conn.execute("""
            INSERT INTO etl.etl_step_run (run_id, step_name, status)
            VALUES (%s, %s, 'RUNNING') RETURNING step_run_id""", (self.run_id, step_name)).fetchone()[0]

    def finish_step(self, step_run_id, counts):
        self.conn.execute("""
            UPDATE etl.etl_step_run
            SET status = 'SUCCESS', finished_at = now(),
                rows_read = %s, rows_inserted = %s, rows_updated = %s, rows_rejected = %s
            WHERE step_run_id = %s""",
            (counts.get("read", 0), counts.get("inserted", 0), counts.get("updated", 0),
             counts.get("rejected", 0), step_run_id))

    def fail_step(self, step_run_id, error):
        self.conn.execute("""
            UPDATE etl.etl_step_run SET status = 'FAILED', finished_at = now(), error_message = %s
            WHERE step_run_id = %s""", (str(error)[:2000], step_run_id))

    def finish(self, error=None):
        status = "FAILED" if error else "SUCCESS"
        self.conn.execute("""
            UPDATE etl.etl_run SET status = %s, finished_at = now(), error_message = %s
            WHERE run_id = %s""", (status, str(error)[:2000] if error else None, self.run_id))
        self.conn.close()


def add_issues(cur, run_id, issues):
    """issues: list of (source, source_file, record_ref, raw_record, issue, action)"""
    if not issues:
        return
    with cur.copy("COPY etl.data_issue (run_id, source, source_file, record_ref, raw_record, issue, action) "
                  "FROM STDIN") as copy:
        for issue in issues:
            copy.write_row((run_id, *issue))


def upsert(cur, sql, params=None):
    """runs an INSERT .. ON CONFLICT .. RETURNING (xmax = 0) and returns (inserted, updated)"""
    row = cur.execute(f"""
        WITH up AS ({sql})
        SELECT count(*) FILTER (WHERE inserted), count(*) FILTER (WHERE NOT inserted) FROM up""",
        params).fetchone()
    return row[0], row[1]
