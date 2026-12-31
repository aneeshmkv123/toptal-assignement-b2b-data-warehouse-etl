"""
Builds one html file with interactive charts (plotly) from the data warehouse.
The plotly library is embedded in the file, so it opens in any browser without internet.
"""
import html
from datetime import datetime
from decimal import Decimal

import plotly.graph_objects as go
from plotly.offline import get_plotlyjs
from plotly.subplots import make_subplots

# plotly maps need ISO-3 country codes
ISO3 = {"AR": "ARG", "BR": "BRA", "CL": "CHL", "UY": "URY", "PY": "PRY", "CO": "COL", "MX": "MEX",
        "US": "USA", "ES": "ESP", "DE": "DEU", "IN": "IND", "CN": "CHN"}

COLORS = ["#2a6fdb", "#f28e2b", "#59a14f", "#e15759", "#76b7b2", "#edc948", "#b07aa1", "#ff9da7",
          "#9c755f", "#bab0ac"]

LAST_12_MONTHS = "(SELECT to_char(date_trunc('month', current_date) - INTERVAL '11 months', 'YYYYMMDD')::INT)"


def query(conn, sql):
    cur = conn.execute(sql)
    cols = [d.name for d in cur.description]
    # Decimal -> float, plotly works with plain numbers
    return [{c: float(v) if isinstance(v, Decimal) else v for c, v in zip(cols, row)} for row in cur.fetchall()]


def build_dashboard(conn, reports, path):
    """reports = {view name: list of row dicts} for the three main reports"""
    charts = []  # (title, note, figure, wide)

    # ---- KPIs, last 12 months
    kpi = query(conn, f"""
        SELECT sum(line_amount) AS revenue, count(DISTINCT order_id) AS orders,
               count(DISTINCT company_key) AS clients
        FROM dw.fact_sales WHERE order_status <> 'CANCELLED' AND date_key >= {LAST_12_MONTHS}""")[0]
    web = query(conn, """
        SELECT count(*) AS requests, count(DISTINCT f.user_key) FILTER (WHERE u.is_known_user) AS users
        FROM dw.fact_web_request f JOIN dw.dim_user u USING (user_key)""")[0]
    leads = query(conn, """
        SELECT count(*) AS leads, round(100.0 * avg(is_converted::INT), 1) AS conversion
        FROM dw.fact_marketing_lead""")[0]
    kpis = [
        ("Revenue, last 12 months", f"{kpi['revenue'] or 0:,.0f}"),
        ("Orders, last 12 months", f"{kpi['orders']:,}"),
        ("Active B2B clients", f"{kpi['clients']:,}"),
        ("Web requests loaded", f"{web['requests']:,}"),
        ("Logged in users", f"{web['users']:,}"),
        ("Leads / converted", f"{leads['leads']:,} / {leads['conversion'] or 0}%"),
    ]

    # ---- 1. monthly sales: revenue bars + orders line
    rows = reports["report.monthly_sales"]
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_bar(x=[r["year_month"] for r in rows], y=[float(r["revenue"]) for r in rows], name="Revenue",
                marker_color=COLORS[0], hovertemplate="%{x}<br>Revenue %{y:,.0f}<extra></extra>")
    fig.add_scatter(x=[r["year_month"] for r in rows], y=[r["orders"] for r in rows], name="Orders",
                    mode="lines+markers", line_color=COLORS[1], secondary_y=True,
                    hovertemplate="%{x}<br>%{y:,} orders<extra></extra>")
    fig.update_yaxes(title_text="Revenue", secondary_y=False)
    fig.update_yaxes(title_text="Orders", secondary_y=True, showgrid=False, rangemode="tozero")
    charts.append(("Monthly sales, last 12 months", "Cancelled orders excluded. The current month is not complete.",
                   fig, True))

    # ---- 2. top 5 devices
    rows = list(reversed(reports["report.top_devices"]))
    fig = go.Figure(go.Bar(
        x=[r["users"] for r in rows], y=[r["device_name"] for r in rows], orientation="h",
        text=[f"{r['pct_of_users']}%" for r in rows], textposition="outside", cliponaxis=False,
        marker_color=COLORS[0],
        customdata=[[r["device_type"], r["requests"]] for r in rows],
        hovertemplate="%{y} (%{customdata[0]})<br>%{x:,} users<br>%{customdata[1]:,} requests<extra></extra>"))
    fig.update_xaxes(title_text="Distinct users", range=[0, max([r["users"] for r in rows] or [1]) * 1.15])
    charts.append(("Top 5 devices of B2B clients", "Logged in users only, bots excluded. "
                   "A user can use more than one device.", fig, False))

    # ---- 3. top products in the top country
    rows = reports["report.top_products_top_country"]
    country = f"{rows[0]['country_name']} ({rows[0]['users_logged_in']:,} users)" if rows else "-"
    rows = list(reversed(rows))
    fig = go.Figure(go.Bar(
        x=[r["units_sold"] for r in rows], y=[r["product_name"] for r in rows], orientation="h",
        marker_color=COLORS[2],
        customdata=[[r["category_name"], r["supplier_name"], float(r["revenue"]), r["orders"]] for r in rows],
        hovertemplate="%{y}<br>%{x:,} units, %{customdata[3]:,} orders<br>Revenue %{customdata[2]:,.0f}"
                      "<br>%{customdata[0]} - %{customdata[1]}<extra></extra>"))
    fig.update_xaxes(title_text="Units sold")
    charts.append((f"Most popular products in {country}",
                   "Country with the most logged in users (by IP). Sales of the client companies in that country.",
                   fig, False))

    # ---- 4. revenue by client country (map)
    rows = query(conn, f"""
        SELECT c.country_code, c.country_name, sum(s.line_amount) AS revenue, count(DISTINCT s.order_id) AS orders
        FROM dw.fact_sales s
        JOIN dw.dim_company co ON co.company_key = s.company_key
        JOIN dw.dim_country c ON c.country_key = co.country_key
        WHERE s.order_status <> 'CANCELLED' AND s.date_key >= {LAST_12_MONTHS}
        GROUP BY 1, 2""")
    rows = [r for r in rows if r["country_code"] in ISO3]
    fig = go.Figure(go.Choropleth(
        locations=[ISO3[r["country_code"]] for r in rows], z=[r["revenue"] for r in rows],
        text=[r["country_name"] for r in rows], customdata=[r["orders"] for r in rows], colorscale="Blues",
        hovertemplate="%{text}<br>Revenue %{z:,.0f}<br>%{customdata:,} orders<extra></extra>",
        colorbar_title="Revenue"))
    fig.update_geos(projection_type="natural earth", showcountries=True, countrycolor="#ccc",
                    lataxis_range=[-60, 60], lonaxis_range=[-130, 30])
    charts.append(("Revenue by client country", "Last 12 months, country of the client company.", fig, False))

    # ---- 5. revenue per category per month
    rows = query(conn, f"""
        SELECT d.year_month, coalesce(p.category_name, 'Unknown') AS category, sum(s.line_amount) AS revenue
        FROM dw.fact_sales s
        JOIN dw.dim_date d ON d.date_key = s.date_key
        JOIN dw.dim_product p ON p.product_key = s.product_key
        WHERE s.order_status <> 'CANCELLED' AND s.date_key >= {LAST_12_MONTHS}
        GROUP BY 1, 2 ORDER BY 1""")
    fig = go.Figure()
    for i, cat in enumerate(sorted({r["category"] for r in rows})):
        part = [r for r in rows if r["category"] == cat]
        fig.add_bar(x=[r["year_month"] for r in part], y=[r["revenue"] for r in part], name=cat,
                    marker_color=COLORS[i % len(COLORS)],
                    hovertemplate=cat + "<br>%{x}<br>%{y:,.0f}<extra></extra>")
    fig.update_layout(barmode="stack")
    charts.append(("Revenue by product category", "Click a category in the legend to hide it.", fig, False))

    # ---- 6. top suppliers
    rows = query(conn, f"""
        SELECT p.supplier_name, sum(s.line_amount) AS revenue, sum(s.quantity) AS units,
               count(DISTINCT p.product_key) AS products
        FROM dw.fact_sales s JOIN dw.dim_product p ON p.product_key = s.product_key
        WHERE s.order_status <> 'CANCELLED' AND s.date_key >= {LAST_12_MONTHS} AND p.supplier_name IS NOT NULL
        GROUP BY 1 ORDER BY revenue DESC LIMIT 10""")
    rows.reverse()
    fig = go.Figure(go.Bar(
        x=[r["revenue"] for r in rows], y=[r["supplier_name"] for r in rows], orientation="h",
        marker_color=COLORS[4], customdata=[[r["units"], r["products"]] for r in rows],
        hovertemplate="%{y}<br>Revenue %{x:,.0f}<br>%{customdata[0]:,} units, "
                      "%{customdata[1]} products sold<extra></extra>"))
    charts.append(("Top 10 suppliers by revenue", "Last 12 months.", fig, False))

    # ---- 7. when do users log in (weekday x hour, Buenos Aires time)
    rows = query(conn, """
        SELECT extract(ISODOW FROM f.request_time AT TIME ZONE 'America/Argentina/Buenos_Aires')::INT AS dow,
               extract(HOUR FROM f.request_time AT TIME ZONE 'America/Argentina/Buenos_Aires')::INT AS hour,
               count(*) AS requests
        FROM dw.fact_web_request f JOIN dw.dim_user u ON u.user_key = f.user_key
        WHERE u.is_known_user
        GROUP BY 1, 2""")
    grid = [[0] * 24 for _ in range(7)]
    for r in rows:
        grid[r["dow"] - 1][r["hour"]] = r["requests"]
    fig = go.Figure(go.Heatmap(
        z=grid, x=[f"{h:02d}h" for h in range(24)], y=["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
        colorscale="YlOrRd", hovertemplate="%{y} %{x}<br>%{z:,} requests<extra></extra>"))
    fig.update_yaxes(autorange="reversed")
    charts.append(("When do B2B users use the site", "Requests of logged in users by weekday and hour "
                   "(Buenos Aires time).", fig, False))

    # ---- 8. traffic by device type
    rows = query(conn, """
        SELECT d.device_type, count(*) AS requests
        FROM dw.fact_web_request f JOIN dw.dim_device d ON d.device_key = f.device_key
        GROUP BY 1 ORDER BY 2 DESC""")
    fig = go.Figure(go.Pie(
        labels=[r["device_type"] for r in rows], values=[r["requests"] for r in rows], hole=0.5,
        marker_colors=COLORS, hovertemplate="%{label}<br>%{value:,} requests (%{percent})<extra></extra>"))
    charts.append(("Web traffic by device type", "All requests, including anonymous visitors and bots.",
                   fig, False))

    # ---- 9. leads by source and status
    rows = query(conn, """
        SELECT coalesce(lead_source, 'Unknown') AS source, status, count(*) AS leads
        FROM dw.fact_marketing_lead GROUP BY 1, 2""")
    sources = sorted({r["source"] for r in rows})
    fig = go.Figure()
    for i, status in enumerate(["NEW", "CONTACTED", "QUALIFIED", "CONVERTED", "LOST", "UNKNOWN"]):
        counts = {r["source"]: r["leads"] for r in rows if r["status"] == status}
        if counts:
            fig.add_bar(x=sources, y=[counts.get(s, 0) for s in sources], name=status,
                        marker_color=COLORS[i], hovertemplate=status + "<br>%{x}: %{y:,} leads<extra></extra>")
    fig.update_layout(barmode="stack")
    charts.append(("Marketing leads by source and status", "From the marketing spreadsheet, after cleaning "
                   "and removing duplicates.", fig, False))

    # ---- 10. data quality of the last full load and the runs after it
    rows = query(conn, """
        SELECT source, action, count(*) AS issues
        FROM etl.data_issue
        WHERE run_id >= (SELECT max(run_id) FROM etl.etl_run WHERE load_type = 'FULL' AND resumed_run_id IS NULL)
        GROUP BY 1, 2""")
    sources = sorted({r["source"] for r in rows})
    fig = go.Figure()
    for action, color in (("REJECTED", COLORS[3]), ("FIXED", COLORS[2]), ("FLAGGED", COLORS[5])):
        counts = {r["source"]: r["issues"] for r in rows if r["action"] == action}
        fig.add_bar(y=sources, x=[counts.get(s, 0) for s in sources], name=action, orientation="h",
                    marker_color=color, hovertemplate=action + "<br>%{y}: %{x:,}<extra></extra>")
    # grouped, not stacked: stacking does not work on a log scale
    fig.update_layout(barmode="group")
    fig.update_xaxes(type="log", title_text="Issues (log scale)")
    charts.append(("Data quality issues found by the ETL", "Since the last full load. REJECTED = not loaded, "
                   "FIXED = loaded with a corrected value, FLAGGED = loaded as is.", fig, False))

    # ---- write the page
    sections = []
    for title, note, fig, wide in charts:
        fig.update_layout(template="plotly_white", height=420, margin=dict(l=10, r=10, t=10, b=10),
                          legend=dict(orientation="h", y=-0.15))
        body = fig.to_html(full_html=False, include_plotlyjs=False,
                           config={"displaylogo": False, "responsive": True})
        sections.append(f'<div class="card{" wide" if wide else ""}"><h2>{html.escape(title)}</h2>'
                        f'<p>{html.escape(note)}</p>{body}</div>')
    kpi_html = "".join(f'<div class="kpi"><span>{html.escape(k)}</span><b>{v}</b></div>' for k, v in kpis)

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>B2B e-commerce report</title>
<script>{get_plotlyjs()}</script>
<style>
  body {{ font-family: Segoe UI, Arial, sans-serif; background: #f4f6f9; margin: 0; padding: 24px; color: #222; }}
  h1 {{ margin: 0 0 4px; }}
  .sub {{ color: #666; margin-bottom: 20px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px;
           margin-bottom: 16px; }}
  .kpi {{ background: #fff; border-radius: 8px; padding: 14px 16px; box-shadow: 0 1px 3px rgba(0,0,0,.08); }}
  .kpi span {{ display: block; color: #666; font-size: 13px; }}
  .kpi b {{ font-size: 22px; }}
  .grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }}
  .card {{ background: #fff; border-radius: 8px; padding: 16px; box-shadow: 0 1px 3px rgba(0,0,0,.08); }}
  .card.wide {{ grid-column: 1 / -1; }}
  .card h2 {{ font-size: 17px; margin: 0 0 4px; }}
  .card p {{ color: #666; font-size: 13px; margin: 0 0 8px; }}
  @media (max-width: 1000px) {{ .grid {{ grid-template-columns: 1fr; }} }}
</style>
</head>
<body>
<h1>B2B e-commerce report</h1>
<div class="sub">Data warehouse report, created {datetime.now():%Y-%m-%d %H:%M}. Hover the charts for details,
drag to zoom, double click to reset, camera icon to save a chart as png.</div>
<div class="kpis">{kpi_html}</div>
<div class="grid">
{"".join(sections)}
</div>
</body>
</html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
