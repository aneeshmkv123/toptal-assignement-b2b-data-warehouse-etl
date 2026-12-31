"""
Generates the marketing leads spreadsheet (data/marketing/marketing_leads.xlsx).

Part of the leads are companies that later became clients (their CUIT exists in the B2B database),
the rest are prospects. The file is a bit messy on purpose, like a real spreadsheet filled by people.

Usage:
    python marketing_leads/generate_leads.py
    python marketing_leads/generate_leads.py --rows 1000
"""
import argparse
import os
import random
import sys
from datetime import date, timedelta

from faker import Faker
from openpyxl import Workbook

sys.path.append(os.path.join(os.path.dirname(__file__), "..", "b2b_database"))
from db import get_connection  # noqa: E402
from generate_data import cuit_check_digit, LOCALES  # noqa: E402

OUTPUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "marketing")
COLUMNS = ["lead_id", "company_name", "cuit", "contact_name", "contact_email", "contact_phone", "country",
           "lead_source", "campaign", "status", "estimated_value", "created_date"]

COUNTRY_NAMES = {"AR": "Argentina", "BR": "Brazil", "CL": "Chile", "UY": "Uruguay", "PY": "Paraguay",
                 "CO": "Colombia", "MX": "Mexico", "US": "United States", "ES": "Spain"}
COUNTRY_WEIGHTS = [40, 15, 10, 8, 5, 7, 8, 4, 3]
SOURCES = ["Web form", "LinkedIn", "Trade show", "Referral", "Google Ads", "Email campaign"]
SOURCE_WEIGHTS = [30, 20, 10, 15, 15, 10]
CAMPAIGNS = ["Summer Deals", "Back to Office", "Expo B2B", "Black Friday"]


def format_cuit(cuit):
    # people write the CUIT in different ways
    r = random.random()
    if r < 0.5:
        return f"{cuit[:2]}-{cuit[2:10]}-{cuit[10]}"
    if r < 0.9:
        return cuit
    return f"{cuit[:2]} {cuit[2:10]} {cuit[10]}"


def new_cuit():
    while True:
        base = random.choice(["30", "33"]) + str(random.randint(10_000_000, 99_999_999))
        dv = cuit_check_digit(base)
        if dv != 10:
            return base + str(dv)


def make_lead(fake_by_country, clients, today):
    country = random.choices(list(COUNTRY_NAMES), COUNTRY_WEIGHTS)[0]
    fake = fake_by_country[country]

    if clients and random.random() < 0.25:
        # lead that turned into a client company
        company = clients.pop()
        company_name, cuit, country = company[1], company[0], company[2]
        fake = fake_by_country[country]
        created = (company[3] - timedelta(days=random.randint(10, 180))).date()
        status = "CONVERTED"
    else:
        company_name = fake.company()
        cuit = new_cuit() if random.random() < 0.7 else None
        created = today - timedelta(days=random.randint(0, 730))
        age = (today - created).days
        if age < 30:
            status = random.choice(["NEW", "NEW", "CONTACTED"])
        else:
            status = random.choices(["CONTACTED", "QUALIFIED", "LOST", "NEW"], [30, 25, 40, 5])[0]

    first, last = fake.first_name(), fake.last_name()
    domain = "".join(c for c in company_name.lower() if c.isascii() and c.isalnum())[:15] or "mail"
    email = f"{first[0]}.{last}@{domain}.com".lower().replace(" ", "")
    value = random.choice([None, round(random.lognormvariate(9, 1), -2)])
    campaign = f"{random.choice(CAMPAIGNS)} {created.year}" if random.random() < 0.7 else None

    country_text = random.choices(
        [COUNTRY_NAMES[country], country, COUNTRY_NAMES[country].upper(), COUNTRY_NAMES[country].lower() + " "],
        [70, 15, 10, 5])[0]
    status_text = status if random.random() < 0.9 else status.capitalize()

    return [None, company_name, format_cuit(cuit) if cuit else None, f"{first} {last}", email,
            fake.phone_number(), country_text, random.choices(SOURCES, SOURCE_WEIGHTS)[0],
            campaign, status_text, value, created]


def add_errors(row, today):
    # typical problems found in spreadsheets filled by hand
    r = random.random()
    if r < 0.2:
        row[2] = row[2][:-1] + str((int(row[2][-1]) + 3) % 10) if row[2] else "30-1234567"  # wrong check digit
    elif r < 0.35:
        row[2] = random.choice(["N/A", "pending", "123", "30-ABC12345-1"])
    elif r < 0.5:
        row[4] = random.choice([row[4].replace("@", ""), row[4].replace(".com", ""), "-", "no email"])
    elif r < 0.6:
        row[1] = random.choice([None, "", "  "])
    elif r < 0.75:
        row[10] = random.choice(["15k", "N/A", "TBD", "-500", "approx 2000"])
    elif r < 0.85:
        row[11] = today + timedelta(days=random.randint(1, 400))
    elif r < 0.95:
        # date typed as text
        row[11] = row[11].strftime(random.choice(["%d/%m/%Y", "%m-%d-%Y", "%Y.%m.%d"]))
    else:
        row[9] = random.choice(["", "???", "Won"])
    return row


def main():
    parser = argparse.ArgumentParser(description="Generate the marketing leads spreadsheet")
    parser.add_argument("--rows", type=int, default=20_000)
    parser.add_argument("--error-rate", type=float, default=0.04)
    parser.add_argument("--duplicate-rate", type=float, default=0.02)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    random.seed(args.seed)
    Faker.seed(args.seed)
    fake_by_country = {country: Faker(locale) for country, locale in LOCALES.items()}
    today = date.today()

    with get_connection() as conn:
        clients = conn.execute(
            "SELECT cuit, company_name, country_code, created_at FROM company WHERE company_type = 'CLIENT'"
        ).fetchall()
    # about 70% of the client companies came from a marketing lead
    random.shuffle(clients)
    clients = clients[:int(len(clients) * 0.7)]

    rows = [make_lead(fake_by_country, clients, today) for _ in range(args.rows)]
    rows.sort(key=lambda r: r[11])
    for i, row in enumerate(rows, 1):
        row[0] = f"LD-{i:06d}"
    errors = 0
    for row in rows:
        if random.random() < args.error_rate:
            add_errors(row, today)
            errors += 1

    # duplicates: same lead entered twice, sometimes with a newer status
    duplicates = random.sample(rows, int(len(rows) * args.duplicate_rate))
    for dup in duplicates:
        copy = list(dup)
        if random.random() < 0.5 and copy[9] not in ("CONVERTED", "LOST"):
            copy[9] = random.choice(["CONTACTED", "QUALIFIED"])
        rows.insert(random.randint(0, len(rows)), copy)

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    path = os.path.join(OUTPUT_DIR, "marketing_leads.xlsx")
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("leads")
    ws.append(COLUMNS)
    for row in rows:
        ws.append(row)
    wb.save(path)

    converted = sum(1 for r in rows if str(r[9]).upper() == "CONVERTED")
    print(f"{len(rows):,} rows ({len(duplicates)} duplicates, {errors} with errors, {converted} converted) "
          f"-> {os.path.normpath(path)}")


if __name__ == "__main__":
    main()
