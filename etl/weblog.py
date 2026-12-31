"""
Weblog: parse the access log files and load dim_device, dim_user (unknown usernames) and fact_web_request.

Every file is loaded in its own transaction and written to etl.etl_file_log, so after a failure the
next run continues with the first file that is not loaded yet. A file that changed size since it was
loaded (the log of the current day) is loaded again, lines already in the fact table are skipped.
"""
import csv
import glob
import hashlib
import ipaddress
import logging
import os
import re
from bisect import bisect_right
from datetime import datetime

from user_agents import parse as parse_ua

from db import WEBLOG_DIR, IP_RANGES_FILE
from metadata import add_issues

log = logging.getLogger("etl")

LINE_RE = re.compile(r'^(\S+) (\S+) (\S+) \[([^\]]*)\] "([^"]*)" (\d{3}) (\S+) "([^"]*)" "([^"]*)"$')
MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}
TZ_RE = re.compile(r"^[+-]\d{4}$")
PC_NAMES = {"Windows": "Windows PC", "Mac OS X": "Mac", "Ubuntu": "Linux PC", "Linux": "Linux PC"}


def load_ip_ranges():
    ranges = []
    with open(IP_RANGES_FILE) as f:
        for row in csv.DictReader(f):
            net = ipaddress.ip_network(row["network"])
            ranges.append((int(net.network_address), int(net.broadcast_address), row["country_code"]))
    ranges.sort()
    return [r[0] for r in ranges], ranges


def parse_time(value):
    # 15/Dec/2026:00:31:35 -0300 -> ('2026-12-15 00:31:35-03:00', 20261215)
    # done by hand because strptime is too slow for millions of lines
    stamp, tz = value.split(" ")
    if len(stamp) != 20 or not TZ_RE.match(tz):
        raise ValueError("bad timestamp")
    dt = datetime(int(stamp[7:11]), MONTHS[stamp[3:6]], int(stamp[0:2]),
                  int(stamp[12:14]), int(stamp[15:17]), int(stamp[18:20]))
    # date_key is the date of the server (log) time, same as the order dates
    return f"{dt:%Y-%m-%d %H:%M:%S}{tz[:3]}:{tz[3:]}", dt.year * 10000 + dt.month * 100 + dt.day


def describe_device(user_agent):
    ua = parse_ua(user_agent)
    if ua.is_bot or user_agent.startswith(("curl/", "python-requests", "Wget")):
        return "Bot", ua.browser.family, None, ua.os.family, ua.browser.family, True
    if ua.is_tablet:
        device_type = "Tablet"
    elif ua.is_mobile:
        device_type = "Mobile"
    elif ua.is_pc:
        device_type = "Desktop"
    else:
        device_type = "Other"
    name = ua.device.family
    if name == "Other":
        name = PC_NAMES.get(ua.os.family, f"{ua.os.family} device")
    return device_type, name[:100], ua.device.brand, ua.os.family, ua.browser.family, False


def load_weblog(ctx):
    cur = ctx.dwh.cursor()
    starts, ranges = load_ip_ranges()
    known_devices = {r[0] for r in cur.execute("SELECT user_agent_hash FROM dw.dim_device")}
    known_users = {r[0] for r in cur.execute("SELECT username FROM dw.dim_user")}
    loaded_files = dict(cur.execute(
        "SELECT file_name, file_size FROM etl.etl_file_log WHERE file_type = 'weblog' AND status = 'SUCCESS'"
    ).fetchall())

    files = sorted(glob.glob(os.path.join(WEBLOG_DIR, "access_*.log")))
    totals = {"read": 0, "inserted": 0, "rejected": 0}
    done = 0
    for path in files:
        name = os.path.basename(path)
        size = os.path.getsize(path)
        if loaded_files.get(name) == size:
            continue

        ctx.tracker.conn.execute("""
            INSERT INTO etl.etl_file_log (file_name, file_type, file_size, status, run_id)
            VALUES (%s, 'weblog', %s, 'RUNNING', %s)
            ON CONFLICT (file_name) DO UPDATE SET status = 'RUNNING', file_size = EXCLUDED.file_size,
                run_id = EXCLUDED.run_id, started_at = now(), finished_at = NULL""", (name, size, ctx.run_id))
        try:
            counts = load_file(ctx, cur, path, name, size, starts, ranges, known_devices, known_users)
        except Exception:
            ctx.dwh.rollback()
            ctx.tracker.conn.execute("UPDATE etl.etl_file_log SET status = 'FAILED' WHERE file_name = %s", (name,))
            raise
        for k in totals:
            totals[k] += counts[k]
        done += 1
        if done % 30 == 0:
            log.info("    %d files, %s lines read, %s loaded, %s rejected", done, f"{totals['read']:,}",
                     f"{totals['inserted']:,}", f"{totals['rejected']:,}")
        if ctx.fail_at == "load_weblog" and done == 5:
            raise RuntimeError("simulated failure in load_weblog after 5 files")

    log.info("    %d files loaded, %d already loaded before", done, len(files) - done)
    return totals


def load_file(ctx, cur, path, name, size, starts, ranges, known_devices, known_users):
    rows, issues = [], []
    new_agents, new_users = {}, set()
    ua_hash = {}
    read = 0

    with open(path, encoding="utf-8", errors="replace") as f:
        for line_no, line in enumerate(f, 1):
            read += 1
            line = line.rstrip("\n")
            m = LINE_RE.match(line)
            if not m:
                issues.append(("weblog", name, f"line {line_no}", line[:1000],
                               "empty line" if not line.strip() else "line does not match combined log format",
                               "REJECTED"))
                continue
            ip, _, username, time_value, _, _, _, _, agent = m.groups()
            try:
                ip_int = int(ipaddress.IPv4Address(ip))
            except ValueError:
                issues.append(("weblog", name, f"line {line_no}", line[:1000], "invalid IP address", "REJECTED"))
                continue
            try:
                request_time, date_key = parse_time(time_value)
            except (ValueError, KeyError):
                issues.append(("weblog", name, f"line {line_no}", line[:1000], "invalid timestamp", "REJECTED"))
                continue

            i = bisect_right(starts, ip_int) - 1
            country = ranges[i][2] if i >= 0 and ip_int <= ranges[i][1] else None
            if country is None:
                issues.append(("weblog", name, f"line {line_no}", ip, "IP not in any known country range", "FLAGGED"))

            if agent not in ua_hash:
                ua_hash[agent] = hashlib.md5(agent.encode("utf-8")).hexdigest()
                if ua_hash[agent] not in known_devices:
                    new_agents[ua_hash[agent]] = agent
            if username not in known_users:
                new_users.add(username)

            rows.append((name, line_no, ip, country, username[:50], request_time, date_key, agent, ua_hash[agent]))

    for h, agent in new_agents.items():
        cur.execute("""
            INSERT INTO dw.dim_device (user_agent_hash, user_agent, device_type, device_name, device_brand,
                                       os_name, browser_name, is_bot)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (user_agent_hash) DO NOTHING""",
            (h, agent, *describe_device(agent)))

    for username in new_users:
        cur.execute("""
            INSERT INTO dw.dim_user (user_id, username, company_key, is_known_user)
            VALUES (NULL, %s, -1, FALSE) ON CONFLICT (username) DO NOTHING""", (username[:50],))
        issues.append(("weblog", name, f"username={username}", username,
                       "username not found in platform_user", "FLAGGED"))

    # clean leftovers of an earlier failed attempt on this file
    cur.execute("DELETE FROM staging.stg_weblog WHERE file_name = %s", (name,))
    cur.execute("DELETE FROM etl.data_issue WHERE source = 'weblog' AND source_file = %s", (name,))

    with cur.copy("COPY staging.stg_weblog (file_name, line_no, client_ip, country_code, username, request_time, "
                  "date_key, user_agent, user_agent_hash) FROM STDIN") as copy:
        for row in rows:
            copy.write_row(row)
    add_issues(cur, ctx.run_id, issues)

    cur.execute("""
        INSERT INTO dw.fact_web_request (file_name, line_no, date_key, request_time, user_key, device_key,
                                         country_key, client_ip, run_id)
        SELECT s.file_name, s.line_no, s.date_key, s.request_time, coalesce(u.user_key, -1),
               coalesce(d.device_key, -1), coalesce(c.country_key, -1), s.client_ip::INET, %s
        FROM staging.stg_weblog s
        LEFT JOIN dw.dim_user u ON u.username = s.username
        LEFT JOIN dw.dim_device d ON d.user_agent_hash = s.user_agent_hash
        LEFT JOIN dw.dim_country c ON c.country_code = s.country_code
        WHERE s.file_name = %s
        ON CONFLICT (file_name, line_no) DO NOTHING""", (ctx.run_id, name))
    inserted = cur.rowcount
    cur.execute("DELETE FROM staging.stg_weblog WHERE file_name = %s", (name,))

    rejected = sum(1 for i in issues if i[5] == "REJECTED")
    cur.execute("""
        UPDATE etl.etl_file_log SET status = 'SUCCESS', rows_read = %s, rows_loaded = %s, rows_rejected = %s,
               file_size = %s, run_id = %s, finished_at = clock_timestamp()
        WHERE file_name = %s""", (read, len(rows), rejected, size, ctx.run_id, name))
    ctx.dwh.commit()

    known_devices.update(new_agents)
    known_users.update(new_users)
    return {"read": read, "inserted": inserted, "rejected": rejected}
