"""
Marketing leads spreadsheet: raw rows to staging, clean them, remove duplicates and load fact_marketing_lead.
Converted leads are matched to client companies by CUIT and the lead info is written to dim_company.
"""
import logging
import os
import re
from datetime import date, datetime

from openpyxl import load_workbook

from db import LEADS_FILE
from metadata import add_issues, upsert

log = logging.getLogger("etl")

COLUMNS = ["lead_id", "company_name", "cuit", "contact_name", "contact_email", "contact_phone", "country",
           "lead_source", "campaign", "status", "estimated_value", "created_date"]
# when the same lead appears twice we keep the one with the most advanced status
STATUS_RANK = {"UNKNOWN": 0, "NEW": 1, "CONTACTED": 2, "QUALIFIED": 3, "LOST": 4, "CONVERTED": 5}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
LEAD_ID_RE = re.compile(r"^LD-\d+$")
DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%m-%d-%Y", "%Y.%m.%d"]


def valid_cuit(digits):
    if len(digits) != 11 or not digits.isdigit():
        return False
    total = sum(int(d) * w for d, w in zip(digits, [5, 4, 3, 2, 7, 6, 5, 4, 3, 2]))
    check = 11 - total % 11
    check = 0 if check == 11 else check
    return check == int(digits[10])


def to_text(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def clean_lead(raw, countries, today):
    """returns (lead or None, issues). Bad values are fixed (set to NULL) when possible, otherwise the row is rejected"""
    lead_id = (raw["lead_id"] or "").strip()
    issues = []

    def issue(text, action):
        issues.append((text, action))

    if not LEAD_ID_RE.match(lead_id):
        issue("invalid lead_id", "REJECTED")
        return None, issues
    company_name = (raw["company_name"] or "").strip()
    if not company_name:
        issue("empty company name", "REJECTED")
        return None, issues

    created = None
    value = raw["created_date"]
    if isinstance(value, (datetime, date)):
        created = value.date() if isinstance(value, datetime) else value
    elif value:
        for fmt in DATE_FORMATS:
            try:
                created = datetime.strptime(str(value).strip(), fmt).date()
                issue("created_date typed as text", "FIXED")
                break
            except ValueError:
                pass
    if created is None:
        issue("invalid created_date", "REJECTED")
        return None, issues
    if created > today:
        issue("created_date in the future", "REJECTED")
        return None, issues

    cuit = None
    if raw["cuit"]:
        digits = re.sub(r"[\s-]", "", str(raw["cuit"]))
        if valid_cuit(digits):
            cuit = digits
        else:
            issue("invalid CUIT", "FIXED")

    email = (raw["contact_email"] or "").strip() or None
    if email and not EMAIL_RE.match(email):
        issue("invalid email", "FIXED")
        email = None

    country_text = (raw["country"] or "").strip().upper()
    country = countries.get(country_text)
    if country_text and not country:
        issue("unknown country", "FLAGGED")

    status = (raw["status"] or "").strip().upper()
    if status not in STATUS_RANK or status == "UNKNOWN":
        issue("unknown or empty status", "FIXED")
        status = "UNKNOWN"

    amount = raw["estimated_value"]
    if amount is not None and not isinstance(amount, (int, float)):
        try:
            amount = float(str(amount).strip())
        except ValueError:
            issue("estimated_value is not a number", "FIXED")
            amount = None
    if amount is not None and amount < 0:
        issue("negative estimated_value", "FIXED")
        amount = None

    lead = {
        "lead_id": lead_id, "company_name": company_name[:150], "cuit": cuit,
        "contact_name": (raw["contact_name"] or "").strip()[:150] or None, "contact_email": email,
        "country_code": country, "lead_source": (raw["lead_source"] or "").strip()[:50] or None,
        "campaign": (raw["campaign"] or "").strip()[:100] or None, "status": status,
        "estimated_value": amount, "created_date": created,
    }
    return lead, issues


def load_leads(ctx):
    cur = ctx.dwh.cursor()
    name = os.path.basename(LEADS_FILE)
    if not os.path.exists(LEADS_FILE):
        log.warning("    %s not found, nothing to load", LEADS_FILE)
        return {}
    size = os.path.getsize(LEADS_FILE)
    loaded = cur.execute("SELECT file_size FROM etl.etl_file_log WHERE file_name = %s AND status = 'SUCCESS'",
                         (name,)).fetchone()
    if loaded and loaded[0] == size:
        log.info("    %s did not change since last load", name)
        return {}

    ctx.tracker.conn.execute("""
        INSERT INTO etl.etl_file_log (file_name, file_type, file_size, status, run_id)
        VALUES (%s, 'leads', %s, 'RUNNING', %s)
        ON CONFLICT (file_name) DO UPDATE SET status = 'RUNNING', file_size = EXCLUDED.file_size,
            run_id = EXCLUDED.run_id, started_at = now(), finished_at = NULL""", (name, size, ctx.run_id))

    countries = {}
    for code, country_name in cur.execute("SELECT country_code, country_name FROM dw.dim_country WHERE country_key <> -1"):
        countries[code.upper()] = code
        countries[country_name.upper()] = code
    today = date.today()

    sheet = load_workbook(LEADS_FILE, read_only=True)["leads"]
    rows = sheet.iter_rows(values_only=True)
    header = [str(h).strip().lower() for h in next(rows)]
    missing = set(COLUMNS) - set(header)
    if missing:
        raise ValueError(f"leads file is missing columns: {missing}")

    cur.execute("TRUNCATE staging.stg_marketing_lead")
    cur.execute("DELETE FROM etl.data_issue WHERE source = 'leads' AND source_file = %s", (name,))
    best, issues = {}, []
    read = rejected = 0
    with cur.copy("COPY staging.stg_marketing_lead (file_name, row_no, " + ", ".join(COLUMNS) + ") FROM STDIN") as copy:
        for row_no, values in enumerate(rows, 2):
            if all(v is None for v in values):
                continue
            read += 1
            raw = dict(zip(header, values))
            copy.write_row([name, row_no] + [to_text(raw.get(c)) for c in COLUMNS])

            lead, lead_issues = clean_lead(raw, countries, today)
            raw_text = " | ".join(to_text(raw.get(c)) or "" for c in COLUMNS)
            for text, action in lead_issues:
                issues.append(("leads", name, f"row {row_no} {raw.get('lead_id')}", raw_text, text, action))
            if lead is None:
                rejected += 1
                continue

            old = best.get(lead["lead_id"])
            if old:
                # duplicate lead: keep the more advanced status (or the later row)
                keep_new = STATUS_RANK[lead["status"]] >= STATUS_RANK[old[0]["status"]]
                dropped = old if keep_new else (lead, row_no)
                issues.append(("leads", name, f"row {dropped[1]} {lead['lead_id']}", None,
                               "duplicate lead_id", "REJECTED"))
                rejected += 1
                if not keep_new:
                    continue
            best[lead["lead_id"]] = (lead, row_no)

    cur.execute("""
        CREATE TEMP TABLE tmp_lead (
            lead_id VARCHAR(20), company_name VARCHAR(150), cuit VARCHAR(11), contact_name VARCHAR(150),
            contact_email VARCHAR(150), country_code CHAR(2), lead_source VARCHAR(50), campaign VARCHAR(100),
            status VARCHAR(15), estimated_value NUMERIC(14, 2), created_date DATE
        ) ON COMMIT DROP""")
    fields = ["lead_id", "company_name", "cuit", "contact_name", "contact_email", "country_code", "lead_source",
              "campaign", "status", "estimated_value", "created_date"]
    with cur.copy("COPY tmp_lead (" + ", ".join(fields) + ") FROM STDIN") as copy:
        for lead, _ in best.values():
            copy.write_row([lead[f] for f in fields])

    inserted, updated = upsert(cur, """
        INSERT INTO dw.fact_marketing_lead (lead_id, date_key, country_key, company_key, company_name, cuit,
                                            contact_name, contact_email, lead_source, campaign, status,
                                            estimated_value, is_converted, run_id)
        SELECT t.lead_id, coalesce(d.date_key, -1), coalesce(c.country_key, -1), coalesce(co.company_key, -1),
               t.company_name, t.cuit, t.contact_name, t.contact_email, t.lead_source, t.campaign, t.status,
               t.estimated_value, t.status = 'CONVERTED' OR co.company_key IS NOT NULL, %(run_id)s
        FROM tmp_lead t
        LEFT JOIN dw.dim_date d ON d.full_date = t.created_date
        LEFT JOIN dw.dim_country c ON c.country_code = t.country_code
        LEFT JOIN dw.dim_company co ON co.cuit = t.cuit AND co.company_type = 'CLIENT'
        ON CONFLICT (lead_id) DO UPDATE SET
            date_key = EXCLUDED.date_key, country_key = EXCLUDED.country_key, company_key = EXCLUDED.company_key,
            company_name = EXCLUDED.company_name, cuit = EXCLUDED.cuit, contact_name = EXCLUDED.contact_name,
            contact_email = EXCLUDED.contact_email, lead_source = EXCLUDED.lead_source,
            campaign = EXCLUDED.campaign, status = EXCLUDED.status, estimated_value = EXCLUDED.estimated_value,
            is_converted = EXCLUDED.is_converted, run_id = EXCLUDED.run_id, dw_updated_at = now()
        WHERE (dw.fact_marketing_lead.status, dw.fact_marketing_lead.company_key, dw.fact_marketing_lead.cuit,
               dw.fact_marketing_lead.contact_email, dw.fact_marketing_lead.estimated_value,
               dw.fact_marketing_lead.country_key, dw.fact_marketing_lead.date_key)
              IS DISTINCT FROM
              (EXCLUDED.status, EXCLUDED.company_key, EXCLUDED.cuit, EXCLUDED.contact_email,
               EXCLUDED.estimated_value, EXCLUDED.country_key, EXCLUDED.date_key)
        RETURNING (xmax = 0) AS inserted""", {"run_id": ctx.run_id})

    # first lead of each client company goes to dim_company
    cur.execute("""
        UPDATE dw.dim_company c SET lead_id = l.lead_id, lead_source = l.lead_source, dw_updated_at = now()
        FROM (
            SELECT DISTINCT ON (company_key) company_key, lead_id, lead_source
            FROM dw.fact_marketing_lead WHERE company_key <> -1
            ORDER BY company_key, date_key, lead_id
        ) l
        WHERE c.company_key = l.company_key
          AND (c.lead_id, c.lead_source) IS DISTINCT FROM (l.lead_id, l.lead_source)""")
    matched = cur.rowcount

    add_issues(cur, ctx.run_id, issues)
    cur.execute("""
        UPDATE etl.etl_file_log SET status = 'SUCCESS', rows_read = %s, rows_loaded = %s, rows_rejected = %s,
               run_id = %s, finished_at = clock_timestamp()
        WHERE file_name = %s""", (read, len(best), rejected, ctx.run_id, name))
    ctx.dwh.commit()
    log.info("    %s rows, %s leads after cleaning, %s rejected, %s companies newly linked to a lead",
             f"{read:,}", f"{len(best):,}", rejected, matched)
    return {"read": read, "inserted": inserted, "updated": updated, "rejected": rejected}
