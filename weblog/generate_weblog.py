"""
Generates web server access logs in Apache combined log format.

One file per day in data/weblog/access_YYYYMMDD.log.
Usernames come from platform_user in the B2B database, IPs come from ip_country_ranges.csv.

Usage:
    python weblog/generate_weblog.py                 # last 180 days
    python weblog/generate_weblog.py --days 7 --sessions 200
"""
import argparse
import csv
import ipaddress
import os
import random
import sys
import time
from datetime import datetime, timedelta, timezone
from itertools import accumulate

sys.path.append(os.path.join(os.path.dirname(__file__), "..", "b2b_database"))
from db import get_connection  # noqa: E402

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "..", "data", "weblog")
SITE = "https://b2b.example.com"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# user agent, weight
DEVICES = [
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36", 30),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0", 10),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0", 5),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15", 8),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36", 6),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1", 14),
    ("Mozilla/5.0 (iPad; CPU OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1", 3),
    ("Mozilla/5.0 (Linux; Android 14; SM-S911B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36", 9),
    ("Mozilla/5.0 (Linux; Android 14; SM-A546B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36", 6),
    ("Mozilla/5.0 (Linux; Android 14; moto g84 5G) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36", 4),
    ("Mozilla/5.0 (Linux; Android 13; Redmi Note 12) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36", 4),
    ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36", 2),
    ("Mozilla/5.0 (Linux; Android 13; SM-X200) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36", 2),
    ("Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:132.0) Gecko/20100101 Firefox/132.0", 2),
]
BOTS = [
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
    "curl/8.5.0",
    "python-requests/2.32.3",
]
HOUR_WEIGHTS = [1, 1, 1, 1, 1, 2, 3, 5, 8, 10, 10, 10, 9, 9, 10, 10, 9, 8, 7, 6, 5, 4, 3, 2]


def load_ip_ranges():
    ranges = {}
    with open(os.path.join(BASE_DIR, "ip_country_ranges.csv")) as f:
        for row in csv.DictReader(f):
            ranges.setdefault(row["country_code"], []).append(ipaddress.ip_network(row["network"]))
    return ranges


def random_ip(ranges, country):
    net = random.choice(ranges[country])
    return str(net[random.randint(1, net.num_addresses - 2)])


def load_users(ranges):
    with get_connection() as conn:
        users = conn.execute("""
            SELECT u.username, u.created_at, c.country_code
            FROM platform_user u
            JOIN company c ON c.company_id = u.company_id
            WHERE u.is_active
        """).fetchall()
        max_product = conn.execute("SELECT max(product_id) FROM product").fetchone()[0]
        max_order = conn.execute("SELECT max(order_id) FROM orders").fetchone()[0]

    ua_list = [d[0] for d in DEVICES]
    ua_cum = list(accumulate(d[1] for d in DEVICES))
    countries = list(ranges)
    profiles = []
    for username, created_at, company_country in users:
        # most users work from the company country, some work remotely from another one
        country = company_country if random.random() < 0.85 else random.choice(countries)
        profiles.append({
            "username": username,
            "created_at": created_at,
            "country": country,
            "ips": [random_ip(ranges, country) for _ in range(random.randint(1, 4))],
            "devices": list(dict.fromkeys(random.choices(ua_list, cum_weights=ua_cum, k=random.randint(1, 3)))),
            "weight": min(random.paretovariate(1.5), 20),
        })
    return profiles, max_product or 1000, max_order or 1000


def session_pages(logged_in, max_product, max_order):
    pages = ["/"]
    if logged_in:
        pages += ["/login", "/dashboard"]
    for _ in range(random.randint(1, 15)):
        r = random.random()
        if r < 0.45:
            pages.append(f"/products/{random.randint(1, max_product)}")
        elif r < 0.6:
            pages.append(f"/catalog?page={random.randint(1, 20)}")
        elif r < 0.7:
            pages.append(f"/search?q={random.choice(['laptop', 'chair', 'coffee', 'drill', 'phone', 'paper', 'shoes'])}")
        elif r < 0.8 and logged_in:
            pages.append("/cart")
        elif r < 0.9 and logged_in:
            pages.append(f"/orders/{random.randint(1, max_order)}")
        else:
            pages.append(f"/static/{random.choice(['app.js', 'style.css', 'logo.png'])}")
    if logged_in and random.random() < 0.3:
        pages += ["/checkout", "/orders"]
    return pages


def format_line(ip, username, ts, method, path, status, size, referer, agent):
    t = f"{ts.day:02d}/{MONTHS[ts.month - 1]}/{ts.year}:{ts.hour:02d}:{ts.minute:02d}:{ts.second:02d} -0300"
    return f'{ip} - {username} [{t}] "{method} {path} HTTP/1.1" {status} {size} "{referer}" "{agent}"'


def break_line(line):
    # damaged lines for the ETL to reject
    r = random.random()
    if r < 0.35:
        return line[:random.randint(5, len(line) - 20)]
    if r < 0.55:
        return f"{random.randint(256, 999)}.{random.randint(0, 255)}.{random.randint(0, 255)}.{random.randint(0, 255)}" + line[line.index(" "):]
    if r < 0.75:
        start, end = line.index("["), line.index("]")
        return line[:start + 1] + random.choice(["32/Foo/2026:25:61:00 -0300", "not-a-date", ""]) + line[end:]
    if r < 0.9:
        return random.choice(["GET / HTTP/1.1", "-", "\\x16\\x03\\x01\\x02\\x00\\x01", "connection reset by peer"])
    return ""


def generate_day(day, end, users, ranges, args, max_product, max_order):
    entries = []
    hour_cum = list(accumulate(HOUR_WEIGHTS))
    weekend = day.weekday() >= 5
    factor = 0.5 if weekend else 1.0

    active = [u for u in users if u["created_at"] < day]
    user_cum = list(accumulate(u["weight"] for u in active)) if active else []
    countries = list(ranges)

    n_user = int(args.sessions * factor * random.uniform(0.85, 1.15))
    n_anon = int(n_user * 0.4)
    n_bot = int(n_user * 0.05)

    for kind, count in (("user", n_user), ("anon", n_anon), ("bot", n_bot)):
        for _ in range(count):
            if kind == "user" and active:
                if random.random() < 0.01:
                    # username that does not exist in the platform
                    username = random.choice(["admin", "test", "guest", "jdoe"]) + str(random.randint(1, 99))
                    user = random.choice(active)
                else:
                    user = random.choices(active, cum_weights=user_cum)[0]
                    username = user["username"]
                # travelling user, ip from another country
                ip = random_ip(ranges, random.choice(countries)) if random.random() < 0.03 else random.choice(user["ips"])
                agent = user["devices"][0] if random.random() < 0.7 else random.choice(user["devices"])
                pages = session_pages(True, max_product, max_order)
            elif kind == "bot":
                username, ip, agent = "-", random_ip(ranges, "US"), random.choice(BOTS)
                pages = [f"/products/{random.randint(1, max_product)}" for _ in range(random.randint(5, 30))]
            else:
                username = "-"
                ip = random_ip(ranges, random.choice(countries))
                agent = random.choices(DEVICES, weights=[d[1] for d in DEVICES])[0][0]
                pages = session_pages(False, max_product, max_order)

            ts = day + timedelta(hours=random.choices(range(24), cum_weights=hour_cum)[0],
                                 minutes=random.randint(0, 59), seconds=random.randint(0, 59))
            referer = random.choice(["-", "https://www.google.com/", "https://www.linkedin.com/"])
            for path in pages:
                if ts > end:
                    break
                method = "POST" if path in ("/login", "/checkout") else "GET"
                status = 302 if path == "/login" else random.choices([200, 304, 404, 500], [90, 6, 3, 1])[0]
                size = 0 if status == 304 else random.randint(300, 60000)
                line = format_line(ip, username, ts, method, path, status, size, referer, agent)
                if random.random() < args.error_rate:
                    line = break_line(line)
                entries.append((ts, line))
                referer = SITE + path
                ts += timedelta(seconds=random.randint(1, 90))

    entries.sort(key=lambda e: e[0])
    path = os.path.join(OUTPUT_DIR, f"access_{day:%Y%m%d}.log")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for _, line in entries:
            f.write(line + "\n")
    return len(entries)


def main():
    parser = argparse.ArgumentParser(description="Generate Apache combined weblog files")
    parser.add_argument("--days", type=int, default=180, help="how many days back from today")
    parser.add_argument("--sessions", type=int, default=1500, help="logged in sessions on a normal weekday")
    parser.add_argument("--error-rate", type=float, default=0.005, help="share of damaged lines")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    random.seed(args.seed)
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    started = time.time()

    ranges = load_ip_ranges()
    users, max_product, max_order = load_users(ranges)
    print(f"{len(users)} active users loaded")

    # the server writes the log in its own time zone (-03:00)
    end = datetime.now(timezone(timedelta(hours=-3))).replace(tzinfo=None, microsecond=0)
    first_day = datetime(end.year, end.month, end.day) - timedelta(days=args.days - 1)
    total = 0
    for i in range(args.days):
        day = first_day + timedelta(days=i)
        total += generate_day(day, end, users, ranges, args, max_product, max_order)
        if (i + 1) % 30 == 0:
            print(f"  {i + 1} days, {total:,} lines")

    print(f"done: {args.days} files, {total:,} lines in {time.time() - started:.0f}s -> {os.path.normpath(OUTPUT_DIR)}")


if __name__ == "__main__":
    main()
