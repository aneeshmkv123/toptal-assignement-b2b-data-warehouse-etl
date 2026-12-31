"""
Prints the three reports from the data warehouse views, saves them as csv in data/reports/
and builds data/reports/report_dashboard.html with interactive charts.

    python reports/run_reports.py
"""
import csv
import os
import sys
from decimal import Decimal

sys.path.append(os.path.join(os.path.dirname(__file__), "..", "etl"))
from db import dwh_connection, PROJECT_DIR  # noqa: E402
from dashboard import build_dashboard  # noqa: E402

REPORTS = [
    ("Top 5 devices used by B2B clients", "report.top_devices"),
    ("Most popular products in the country most users log in from", "report.top_products_top_country"),
    ("Sales per month, last 12 months", "report.monthly_sales"),
]


def print_table(columns, rows):
    # numbers get thousand separators and are aligned right, except ids like year or rank
    texts = []
    for r in rows:
        line = []
        for col, value in zip(columns, r):
            if value is None:
                line.append(("", False))
            elif isinstance(value, int) and col not in ("year", "product_rank"):
                line.append((f"{value:,}", True))
            elif isinstance(value, (float, Decimal)):
                line.append((f"{value:,.2f}", True))
            else:
                line.append((str(value), isinstance(value, int)))
        texts.append(line)

    widths = [max([len(c)] + [len(t[i][0]) for t in texts]) for i, c in enumerate(columns)]
    print("  ".join(c.ljust(w) for c, w in zip(columns, widths)))
    print("  ".join("-" * w for w in widths))
    for line in texts:
        print("  ".join(text.rjust(w) if right else text.ljust(w) for (text, right), w in zip(line, widths)))


def main():
    out_dir = os.path.join(PROJECT_DIR, "data", "reports")
    os.makedirs(out_dir, exist_ok=True)
    results = {}
    with dwh_connection() as conn:
        for title, view in REPORTS:
            cur = conn.execute(f"SELECT * FROM {view}")
            columns = [d.name for d in cur.description]
            rows = cur.fetchall()
            print(f"\n{title} ({view})\n")
            print_table(columns, rows)

            with open(os.path.join(out_dir, view.split(".")[1] + ".csv"), "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(columns)
                writer.writerows(rows)
            results[view] = [dict(zip(columns, r)) for r in rows]

        dashboard = os.path.join(out_dir, "report_dashboard.html")
        build_dashboard(conn, results, dashboard)
    print(f"\ncsv files saved in {os.path.normpath(out_dir)}")
    print(f"dashboard saved as {os.path.normpath(dashboard)}")


if __name__ == "__main__":
    main()
