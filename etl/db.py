import os

import psycopg
from dotenv import load_dotenv

load_dotenv()

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEBLOG_DIR = os.path.join(PROJECT_DIR, "data", "weblog")
LEADS_FILE = os.path.join(PROJECT_DIR, "data", "marketing", "marketing_leads.xlsx")
IP_RANGES_FILE = os.path.join(PROJECT_DIR, "weblog", "ip_country_ranges.csv")


def b2b_connection():
    return psycopg.connect(
        host=os.getenv("B2B_DB_HOST", "localhost"),
        port=os.getenv("B2B_DB_PORT", "5432"),
        dbname=os.getenv("B2B_DB_NAME", "b2b_platform"),
        user=os.getenv("B2B_DB_USER", "b2b_user"),
        password=os.getenv("B2B_DB_PASSWORD", "b2b_pass"),
    )


def dwh_connection(autocommit=False):
    return psycopg.connect(
        host=os.getenv("DWH_DB_HOST", "localhost"),
        port=os.getenv("DWH_DB_PORT", "5433"),
        dbname=os.getenv("DWH_DB_NAME", "dwh"),
        user=os.getenv("DWH_DB_USER", "dwh_user"),
        password=os.getenv("DWH_DB_PASSWORD", "dwh_pass"),
        autocommit=autocommit,
    )
