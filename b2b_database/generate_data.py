"""
Fills the B2B platform database with generated data.

Usage:
    python b2b_database/generate_data.py              # default volume
    python b2b_database/generate_data.py --scale 0.1  # small run for testing

Existing data is deleted first (country and product_category are kept).
"""
import argparse
import random
import time
from itertools import accumulate
from datetime import date, datetime, timedelta, timezone

from faker import Faker

from db import get_connection

# rows for --scale 1
CLIENT_COMPANIES = 250
SUPPLIERS = 50
PRODUCTS = 3000
CUSTOMERS = 100_000
ORDERS = 500_000
ORDER_MONTHS = 18

COUNTRY_WEIGHTS = {"AR": 40, "BR": 15, "CL": 10, "UY": 8, "MX": 8, "CO": 7, "PY": 5, "US": 4, "ES": 3}
LOCALES = {"AR": "es_AR", "BR": "pt_BR", "CL": "es_CL", "UY": "es_AR", "PY": "es_AR",
           "CO": "es_CO", "MX": "es_MX", "US": "en_US", "ES": "es_ES"}

PRODUCT_WORDS = {
    "Electronics": ["Smartphone", "Tablet", "Headphones", "Bluetooth Speaker", "Smartwatch", "TV 50in", "Camera", "Charger"],
    "Computers": ["Laptop", "Monitor 24in", "Keyboard", "Mouse", "SSD 1TB", "Router", "Printer", "Webcam"],
    "Home Appliances": ["Microwave", "Blender", "Air Fryer", "Coffee Maker", "Vacuum Cleaner", "Toaster", "Fan", "Heater"],
    "Furniture": ["Office Chair", "Desk", "Bookshelf", "Sofa", "Dining Table", "Wardrobe", "Bed Frame", "Lamp"],
    "Office Supplies": ["Paper A4 Box", "Stapler", "Notebook Pack", "Pen Set", "Folder Pack", "Whiteboard", "Label Maker", "Calculator"],
    "Tools": ["Drill", "Screwdriver Set", "Hammer", "Toolbox", "Angle Grinder", "Measuring Tape", "Saw", "Wrench Set"],
    "Sports": ["Running Shoes", "Yoga Mat", "Dumbbell Set", "Bicycle", "Football", "Tennis Racket", "Backpack", "Water Bottle"],
    "Toys": ["Puzzle", "Building Blocks", "Doll", "RC Car", "Board Game", "Plush Bear", "Drone", "Action Figure"],
    "Beauty": ["Shampoo", "Perfume", "Face Cream", "Hair Dryer", "Lipstick", "Sunscreen", "Electric Shaver", "Makeup Kit"],
    "Food & Beverages": ["Coffee Beans 1kg", "Yerba Mate 1kg", "Olive Oil", "Red Wine", "Chocolate Box", "Green Tea", "Pasta Pack", "Honey Jar"],
}
BRANDS = ["Nova", "Prime", "Atlas", "Zenith", "Orion", "Vertex", "Luma", "Delta", "Andes", "Pampa", "Sol", "Kronos"]
PRICE_RANGE = {
    "Electronics": (30, 1500), "Computers": (15, 2500), "Home Appliances": (40, 800), "Furniture": (50, 1200),
    "Office Supplies": (2, 150), "Tools": (10, 600), "Sports": (8, 900), "Toys": (5, 300),
    "Beauty": (4, 200), "Food & Beverages": (3, 80),
}


def cuit_check_digit(base):
    weights = [5, 4, 3, 2, 7, 6, 5, 4, 3, 2]
    rest = sum(int(d) * w for d, w in zip(base, weights)) % 11
    return 0 if rest == 0 else 11 - rest


def make_cuit(used):
    # companies start with 30 or 33; about 1% get a wrong check digit on purpose
    while True:
        base = random.choice(["30", "33"]) + str(random.randint(10_000_000, 99_999_999))
        dv = cuit_check_digit(base)
        if dv == 10:
            continue
        if random.random() < 0.01:
            dv = (dv + random.randint(1, 9)) % 10
        cuit = base + str(dv)
        if cuit not in used:
            used.add(cuit)
            return cuit


def random_datetime(start, end):
    return start + timedelta(seconds=random.randint(0, int((end - start).total_seconds())))


def copy_rows(cur, table, columns, rows):
    with cur.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as copy:
        for row in rows:
            copy.write_row(row)
    # ids are given explicitly, so move the sequence past them
    id_col = columns[0]
    if id_col.endswith("_id") and table != "company_customer":
        cur.execute(f"SELECT setval(pg_get_serial_sequence('{table}', '{id_col}'), (SELECT max({id_col}) FROM {table}))")
    print(f"  {table}: {len(rows):,} rows")


def generate_companies(fakers, now):
    used_cuits = set()
    clients, suppliers, rows = [], [], []
    countries = list(COUNTRY_WEIGHTS)
    weights = list(COUNTRY_WEIGHTS.values())
    total = CLIENT_COMPANIES + SUPPLIERS

    for company_id in range(1, total + 1):
        company_type = "SUPPLIER" if company_id <= SUPPLIERS else "CLIENT"
        # suppliers are mostly local
        country = "AR" if company_type == "SUPPLIER" and random.random() < 0.6 else random.choices(countries, weights)[0]
        fake = fakers[country]
        name = fake.company()
        domain = "".join(c for c in name.lower() if c.isalnum())[:15] + ".com"
        created = random_datetime(now - timedelta(days=4 * 365), now - timedelta(days=ORDER_MONTHS * 31 + 180))
        rows.append((company_id, make_cuit(used_cuits), name, company_type, f"info@{domain}",
                     fake.phone_number()[:30], fake.street_address()[:200], fake.city()[:100], country,
                     created, created + timedelta(days=random.randint(0, 300))))

        company = {"id": company_id, "country": country, "created": created}
        if company_type == "SUPPLIER":
            suppliers.append(company)
        else:
            # some clients sell a lot more than others
            company["weight"] = min(random.paretovariate(1.3), 30)
            clients.append(company)

    return rows, clients, suppliers


def generate_products(suppliers, categories, now):
    rows, products = [], []
    category_names = list(categories)
    # every supplier focuses on 1-3 categories
    supplier_categories = {s["id"]: random.sample(category_names, random.randint(1, 3)) for s in suppliers}

    for product_id in range(1, PRODUCTS + 1):
        supplier = random.choice(suppliers)
        category = random.choice(supplier_categories[supplier["id"]])
        name = f"{random.choice(BRANDS)} {random.choice(PRODUCT_WORDS[category])} {random.choice(['', 'Pro', 'Plus', 'Max', 'Lite', 'X'])}".strip()
        low, high = PRICE_RANGE[category]
        price = round(random.uniform(low, high), 2)
        created = random_datetime(supplier["created"], now - timedelta(days=ORDER_MONTHS * 31 + 90))
        is_active = random.random() > 0.05
        rows.append((product_id, supplier["id"], categories[category], f"SKU-{product_id:06d}", name, price,
                     is_active, created, created + timedelta(days=random.randint(0, 200))))
        # popularity is used later to make some products sell much more
        products.append({"id": product_id, "price": price, "created": created, "popularity": random.paretovariate(1.5)})

    return rows, products


def generate_catalogs(clients, products):
    rows = []
    catalog_id = 0
    for company in clients:
        size = min(random.randint(80, 400), len(products))
        chosen = random.sample(products, size)
        company["catalog"] = []
        for p in chosen:
            catalog_id += 1
            price = round(p["price"] * random.uniform(1.05, 1.6), 2)
            created = max(company["created"], p["created"]) + timedelta(days=random.randint(1, 60))
            rows.append((catalog_id, company["id"], p["id"], price, True, created,
                         created + timedelta(days=random.randint(0, 400))))
            company["catalog"].append((p["id"], price, p["price"]))
        company["catalog_weights"] = [p["popularity"] for p in chosen]
    return rows


def generate_customers(fakers, clients, now, order_start):
    customer_rows, link_rows = [], []
    client_cum = list(accumulate(c["weight"] for c in clients))
    by_country = {}
    for c in clients:
        c["customers"] = []
        by_country.setdefault(c["country"], []).append(c)

    documents = random.sample(range(10_000_000, 46_000_000), CUSTOMERS)
    today = now.date()

    for customer_id in range(1, CUSTOMERS + 1):
        company = random.choices(clients, cum_weights=client_cum)[0]
        country = company["country"] if random.random() < 0.9 else random.choice(list(COUNTRY_WEIGHTS))
        fake = fakers[country]
        full_name = f"{fake.first_name()} {fake.last_name()}"
        dob = fake.date_of_birth(minimum_age=18, maximum_age=80)
        # a few broken birth dates for the ETL to catch
        r = random.random()
        if r < 0.003:
            dob = today + timedelta(days=random.randint(1, 2000))
        elif r < 0.005:
            dob = date(random.randint(1880, 1905), random.randint(1, 12), random.randint(1, 28))
        email = None if random.random() < 0.1 else fake.email()
        # all customers exist before the first order
        created = random_datetime(company["created"], order_start)
        customer_rows.append((customer_id, str(documents[customer_id - 1]), full_name[:150], dob, email,
                              fake.phone_number()[:30], fake.city()[:100], country, created, created))

        company["customers"].append(customer_id)
        link_rows.append((company["id"], customer_id, created))
        # some customers also buy through a second company of the same country
        if random.random() < 0.2:
            other = random.choice(by_country.get(company["country"], clients))
            if other["id"] != company["id"]:
                other["customers"].append(customer_id)
                link_rows.append((other["id"], customer_id, created))

    return customer_rows, link_rows


def generate_users(fakers, clients, now):
    rows, used = [], set()
    user_id = 0
    for company in clients:
        fake = fakers[company["country"]]
        # bigger companies have more users
        for _ in range(min(2 + int(company["weight"] * 2), 25)):
            user_id += 1
            first, last = fake.first_name(), fake.last_name()
            base = "".join(c for c in (first[0] + last).lower() if c.isascii() and c.isalnum())
            username, n = base, 1
            while username in used:
                n += 1
                username = f"{base}{n}"
            used.add(username)
            created = company["created"] + timedelta(days=random.randint(0, 200))
            rows.append((user_id, company["id"], username, f"{username}@example.com", random.random() > 0.05,
                         created, created + timedelta(days=random.randint(0, 300))))
    return rows


def generate_orders(fakers, clients, customer_rows, now, order_start):
    # orders grow slowly month by month, with a peak in november / december.
    # weight is per day so the current (unfinished) month gets fewer orders
    days, day_weights = [], []
    day = order_start.date()
    i = 0
    while day <= now.date():
        days.append(day)
        day_weights.append((1 + i / 30 * 0.03) * (1.4 if day.month in (11, 12) else 1.0))
        day += timedelta(days=1)
        i += 1
    day_cum = list(accumulate(day_weights))
    hour_cum = list(accumulate([1, 1, 1, 1, 1, 2, 3, 5, 8, 10, 10, 10, 9, 9, 10, 10, 9, 8, 7, 6, 5, 4, 3, 2]))
    qty_values = [1, 2, 3, 4, 5, 10, 20, 50]
    qty_cum = list(accumulate([40, 20, 12, 8, 8, 6, 4, 2]))

    # one shipping address per customer, reused for all their orders
    addresses = {}
    for row in customer_rows:
        addresses[row[0]] = (fakers[row[7]].street_address()[:200], row[6], row[7])

    clients = [c for c in clients if c["customers"]]
    client_cum = list(accumulate(c["weight"] for c in clients))
    for c in clients:
        c["catalog_cum"] = list(accumulate(c["catalog_weights"]))

    order_rows, item_rows = [], []
    item_id = 0
    for order_id in range(1, ORDERS + 1):
        company = random.choices(clients, cum_weights=client_cum)[0]
        customer_id = random.choice(company["customers"])

        day = random.choices(days, cum_weights=day_cum)[0]
        hour = random.choices(range(24), cum_weights=hour_cum)[0]
        order_date = datetime(day.year, day.month, day.day, hour, random.randint(0, 59), random.randint(0, 59))
        if order_date > now:
            order_date = now - timedelta(minutes=random.randint(1, 600))

        age_days = (now - order_date).days
        if random.random() < 0.05:
            status = "CANCELLED"
        elif age_days > 10:
            status = "DELIVERED"
        elif age_days > 3:
            status = random.choice(["SHIPPED", "DELIVERED"])
        else:
            status = random.choice(["PLACED", "SHIPPED"])
        updated = order_date + timedelta(days=min(age_days, random.randint(0, 10)))

        picked = random.choices(company["catalog"], cum_weights=company["catalog_cum"], k=random.randint(1, 5))
        total = 0
        seen = set()
        for product_id, price, default_price in picked:
            if product_id in seen:
                continue
            seen.add(product_id)
            item_id += 1
            qty = random.choices(qty_values, cum_weights=qty_cum)[0]
            # sometimes the price at order time was different from the current catalog price
            unit_price = price if random.random() > 0.03 else round(default_price * random.uniform(1.0, 1.7), 2)
            line_amount = round(qty * unit_price, 2)
            total += line_amount
            item_rows.append((item_id, order_id, product_id, qty, unit_price, line_amount, order_date))

        address, city, country = addresses[customer_id]
        order_rows.append((order_id, f"ORD-{order_id:08d}", company["id"], customer_id, order_date, status,
                           address, city, country, round(total, 2), order_date, updated))

    return order_rows, item_rows


def main():
    global CLIENT_COMPANIES, SUPPLIERS, PRODUCTS, CUSTOMERS, ORDERS

    parser = argparse.ArgumentParser(description="Generate data for the B2B platform database")
    parser.add_argument("--scale", type=float, default=1.0, help="multiplier for row counts")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    CLIENT_COMPANIES = max(10, int(CLIENT_COMPANIES * args.scale))
    SUPPLIERS = max(5, int(SUPPLIERS * args.scale))
    PRODUCTS = max(200, int(PRODUCTS * args.scale))
    CUSTOMERS = max(500, int(CUSTOMERS * args.scale))
    ORDERS = max(1000, int(ORDERS * args.scale))

    random.seed(args.seed)
    Faker.seed(args.seed)
    fakers = {country: Faker(locale) for country, locale in LOCALES.items()}
    # UTC, same clock as now() in the database (used for updated_at by the platform)
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    # orders start on the first day of the month, ORDER_MONTHS months back (current month included)
    order_start = datetime(now.year, now.month, 1)
    for _ in range(ORDER_MONTHS - 1):
        order_start = (order_start - timedelta(days=1)).replace(day=1)
    started = time.time()

    with get_connection() as conn, conn.cursor() as cur:
        categories = dict(cur.execute("SELECT category_name, category_id FROM product_category").fetchall())

        print("generating data...")
        company_rows, clients, suppliers = generate_companies(fakers, now)
        product_rows, products = generate_products(suppliers, categories, now)
        catalog_rows = generate_catalogs(clients, products)
        customer_rows, link_rows = generate_customers(fakers, clients, now, order_start)
        user_rows = generate_users(fakers, clients, now)
        order_rows, item_rows = generate_orders(fakers, clients, customer_rows, now, order_start)
        print(f"generated in {time.time() - started:.0f}s, loading...")

        cur.execute("TRUNCATE order_item, orders, platform_user, company_customer, customer, catalog, product, company "
                    "RESTART IDENTITY CASCADE")
        copy_rows(cur, "company", ["company_id", "cuit", "company_name", "company_type", "email", "phone", "address",
                                   "city", "country_code", "created_at", "updated_at"], company_rows)
        copy_rows(cur, "product", ["product_id", "supplier_id", "category_id", "sku", "product_name", "default_price",
                                   "is_active", "created_at", "updated_at"], product_rows)
        copy_rows(cur, "catalog", ["catalog_id", "company_id", "product_id", "price", "is_active", "created_at",
                                   "updated_at"], catalog_rows)
        copy_rows(cur, "customer", ["customer_id", "document_number", "full_name", "date_of_birth", "email", "phone",
                                    "city", "country_code", "created_at", "updated_at"], customer_rows)
        copy_rows(cur, "company_customer", ["company_id", "customer_id", "created_at"], link_rows)
        copy_rows(cur, "platform_user", ["user_id", "company_id", "username", "email", "is_active", "created_at",
                                         "updated_at"], user_rows)
        copy_rows(cur, "orders", ["order_id", "order_number", "company_id", "customer_id", "order_date", "status",
                                  "shipping_address", "shipping_city", "shipping_country", "total_amount",
                                  "created_at", "updated_at"], order_rows)
        copy_rows(cur, "order_item", ["order_item_id", "order_id", "product_id", "quantity", "unit_price",
                                      "line_amount", "created_at"], item_rows)
        cur.execute("ANALYZE")

    print(f"done in {time.time() - started:.0f}s")


if __name__ == "__main__":
    main()
