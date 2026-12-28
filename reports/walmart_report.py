"""Walmart sales report: connects to Snowflake and writes an interactive Plotly HTML report.

Builds one chart for each of the 10 reports in the BI requirements document, using the
silver star schema built by dbt:
    SILVER.WALMART_FACT_TABLE   (SCD2 snapshot; only current versions are used)
    SILVER.WALMART_STORE_DIM    (store type and size)
    SILVER.WALMART_DATE_DIM     (date and holiday flag)

Connection settings come from your dbt profile (~/.dbt/profiles.yml), so there are no
credentials in this file.

Usage (from the walmart_dbt folder):
    py -3.14 -m pip install -r reports/requirements.txt
    py -3.14 reports/walmart_report.py
    py -3.14 reports/walmart_report.py --profile default --target dev --out reports/output/report.html
"""

import argparse
import html
import os
import warnings
from datetime import datetime
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
import snowflake.connector
import yaml

SCHEMA = "SILVER"

# Silence a connector notice about a future default that this script does not rely on.
warnings.filterwarnings("ignore", category=FutureWarning, module="snowflake")

# ---------------------------------------------------------------------------
# Look and feel: categorical colours in a fixed order (checked for colour-blind
# separation), recessive grid, and text in neutral inks rather than series colours.
# ---------------------------------------------------------------------------
BLUE, ORANGE, AQUA, YELLOW, MAGENTA = "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"
SERIES = [BLUE, ORANGE, AQUA, YELLOW, MAGENTA]
TYPE_COLORS = {"A": BLUE, "B": ORANGE, "C": AQUA}
TEXT, TEXT_2, GRID, AXIS, SURFACE = "#191919", "#666666", "#ececec", "#c8c8c8", "#ffffff"

pio.templates["walmart"] = go.layout.Template(
    layout=dict(
        font=dict(family="Segoe UI, system-ui, -apple-system, sans-serif", size=13, color=TEXT),
        paper_bgcolor=SURFACE,
        plot_bgcolor=SURFACE,
        colorway=SERIES,
        margin=dict(l=70, r=30, t=30, b=60),
        hoverlabel=dict(bgcolor=SURFACE, bordercolor=AXIS, font=dict(color=TEXT)),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0,
                    font=dict(color=TEXT_2)),
        xaxis=dict(showgrid=False, linecolor=AXIS, ticks="outside", tickcolor=AXIS,
                   tickfont=dict(color=TEXT_2), title=dict(font=dict(color=TEXT_2))),
        yaxis=dict(gridcolor=GRID, zeroline=False, linecolor=AXIS,
                   tickfont=dict(color=TEXT_2), title=dict(font=dict(color=TEXT_2))),
        bargap=0.25,
        bargroupgap=0.08,
    )
)
pio.templates.default = "walmart"
BAR = dict(marker_cornerradius=4, marker_line_width=0)


# ---------------------------------------------------------------------------
# Snowflake
# ---------------------------------------------------------------------------
def snowflake_connect(profile: str, target: str | None):
    """Open a Snowflake connection using the same settings as dbt."""
    profiles = yaml.safe_load(Path(os.path.expanduser("~/.dbt/profiles.yml")).read_text())
    prof = profiles[profile]
    out = prof["outputs"][target or prof["target"]]
    args = dict(
        account=out["account"],
        user=out["user"],
        role=out.get("role"),
        warehouse=out.get("warehouse"),
        database=out["database"],
        schema=SCHEMA,
    )
    if out.get("private_key_path"):
        args["private_key_file"] = out["private_key_path"]
        if out.get("private_key_passphrase"):
            args["private_key_file_pwd"] = out["private_key_passphrase"]
    else:
        args["password"] = out["password"]
    return snowflake.connector.connect(**args)


def query(conn, sql: str) -> pd.DataFrame:
    cur = conn.cursor()
    try:
        cur.execute(sql)
        cols = [c[0].lower() for c in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)
    finally:
        cur.close()


# One row per store per week. Fuel price, temperature, CPI, unemployment and markdowns
# are store-week values repeated on every department row, so take them once (MAX)
# instead of summing them across departments.
STORE_WEEK_SQL = f"""
with fact as (
    select * from {SCHEMA}.WALMART_FACT_TABLE where vrsn_end_date is null
),
store as (
    select store_id, any_value(store_type) as store_type, any_value(store_size) as store_size
    from {SCHEMA}.WALMART_STORE_DIM
    group by store_id
)
select
    f.store_id,
    d.date                    as sales_date,
    d.isholiday               as is_holiday,
    s.store_type,
    s.store_size,
    sum(f.store_weekly_sales) as weekly_sales,
    max(f.fuel_price)         as fuel_price,
    max(f.store_temperature)  as temperature,
    max(f.cpi)                as cpi,
    max(f.unemployment)       as unemployment,
    max(f.markdown1)          as markdown1,
    max(f.markdown2)          as markdown2,
    max(f.markdown3)          as markdown3,
    max(f.markdown4)          as markdown4,
    max(f.markdown5)          as markdown5
from fact f
join {SCHEMA}.WALMART_DATE_DIM d on f.date_id = d.date_id
left join store s on f.store_id = s.store_id
group by all
"""

DEPT_SQL = f"""
select dept_id, sum(store_weekly_sales) as weekly_sales
from {SCHEMA}.WALMART_FACT_TABLE
where vrsn_end_date is null
group by dept_id
"""


def load_data(conn):
    sw = query(conn, STORE_WEEK_SQL)
    num = ["store_size", "weekly_sales", "fuel_price", "temperature", "cpi", "unemployment"] + [
        f"markdown{i}" for i in range(1, 6)
    ]
    sw[num] = sw[num].astype(float)
    sw["store_id"] = sw["store_id"].astype(int)
    sw["sales_date"] = pd.to_datetime(sw["sales_date"])
    sw["year"] = sw["sales_date"].dt.year
    sw["month"] = sw["sales_date"].dt.month
    sw["is_holiday"] = sw["is_holiday"].astype(bool)

    dept = query(conn, DEPT_SQL)
    dept["dept_id"] = dept["dept_id"].astype(int)
    dept["weekly_sales"] = dept["weekly_sales"].astype(float)
    return sw, dept


# ---------------------------------------------------------------------------
# Charts: one per required report. Each returns (figure, table behind it).
# ---------------------------------------------------------------------------
MONEY = "$%{y:,.0f}"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def money_axis(fig, axis="y"):
    fig.update_layout(**{f"{axis}axis": dict(tickprefix="$", tickformat="~s")})


def r1_store_holiday(sw):
    t = (sw.groupby(["store_id", "is_holiday"])["weekly_sales"].mean()
         .unstack().rename(columns={False: "Non-holiday week", True: "Holiday week"}))
    fig = go.Figure()
    for col, color in [("Non-holiday week", BLUE), ("Holiday week", ORANGE)]:
        fig.add_bar(x=t.index, y=t[col], name=col, marker_color=color, **BAR,
                    hovertemplate=f"Store %{{x}}<br>{col}: {MONEY}<extra></extra>")
    fig.update_layout(barmode="group", xaxis=dict(title="Store", dtick=1),
                      yaxis_title="Average weekly sales")
    money_axis(fig)
    return fig, t.round(2).reset_index()


def r2_temperature_year(sw):
    bins = list(range(-10, 111, 10))
    labels = [f"{b} to {b + 10}" for b in bins[:-1]]
    d = sw.assign(temp_band=pd.cut(sw["temperature"], bins=bins, labels=labels, right=False))
    t = d.groupby(["temp_band", "year"], observed=True)["weekly_sales"].mean().unstack()
    fig = go.Figure()
    for year, color in zip(t.columns, SERIES):
        fig.add_scatter(x=t.index.astype(str), y=t[year], name=str(year), mode="lines+markers",
                        line=dict(color=color, width=2),
                        marker=dict(size=8, color=color, line=dict(color=SURFACE, width=2)),
                        hovertemplate=f"{year}, %{{x}} °F<br>Avg store sales: {MONEY}<extra></extra>")
    fig.update_layout(xaxis_title="Temperature band (°F)", yaxis_title="Average weekly sales per store")
    money_axis(fig)
    return fig, t.round(2).reset_index()


def r3_store_size(sw):
    t = (sw.groupby(["store_id", "store_type", "store_size"])["weekly_sales"]
         .agg(total_sales="sum", avg_weekly_sales="mean").reset_index())
    fig = go.Figure()
    for typ, g in t.groupby("store_type"):
        fig.add_scatter(x=g["store_size"], y=g["avg_weekly_sales"], name=f"Type {typ}",
                        mode="markers", customdata=g[["store_id", "total_sales"]],
                        marker=dict(size=11, color=TYPE_COLORS[typ], line=dict(color=SURFACE, width=2)),
                        hovertemplate=("Store %{customdata[0]} (type " + typ + ")<br>Size: %{x:,} sq ft"
                                       f"<br>Avg weekly sales: {MONEY}"
                                       "<br>Total sales: $%{customdata[1]:,.0f}<extra></extra>"))
    fig.update_layout(xaxis=dict(title="Store size (sq ft)", tickformat="~s"),
                      yaxis_title="Average weekly sales")
    money_axis(fig)
    return fig, t.sort_values("total_sales", ascending=False).round(2)


def r4_type_month(sw):
    t = sw.groupby(["month", "store_type"])["weekly_sales"].mean().unstack()
    fig = go.Figure()
    for typ in t.columns:
        fig.add_scatter(x=[MONTHS[m - 1] for m in t.index], y=t[typ], name=f"Type {typ}",
                        mode="lines+markers", line=dict(color=TYPE_COLORS[typ], width=2),
                        marker=dict(size=8, color=TYPE_COLORS[typ], line=dict(color=SURFACE, width=2)),
                        hovertemplate=f"Type {typ}, %{{x}}<br>Avg weekly sales per store: {MONEY}<extra></extra>")
    fig.update_layout(xaxis_title="Month", yaxis_title="Average weekly sales per store")
    money_axis(fig)
    out = t.round(2)
    out.index = [MONTHS[m - 1] for m in out.index]
    return fig, out.rename_axis("month").reset_index()


def r5_markdown_year_store(sw):
    md = [f"markdown{i}" for i in range(1, 6)]
    years = sorted(sw["year"].unique())
    x = [str(y) for y in years]
    by_store = sw.groupby(["store_id", "year"])[md].sum()
    total = sw.groupby("year")[md].sum().reindex(years, fill_value=0)

    fig = go.Figure()
    for i, (col, color) in enumerate(zip(md, SERIES), start=1):
        fig.add_bar(x=x, y=total[col], name=f"Markdown {i}", marker_color=color, **BAR,
                    hovertemplate=f"%{{x}}<br>Markdown {i}: {MONEY}<extra></extra>")

    def ys(df):
        df = df.reindex(years, fill_value=0)
        return [df[c].tolist() for c in md]

    buttons = [dict(label="All stores", method="restyle", args=[{"y": ys(total)}])]
    for store in sorted(sw["store_id"].unique()):
        buttons.append(dict(label=f"Store {store}", method="restyle",
                            args=[{"y": ys(by_store.loc[store])}]))
    fig.update_layout(
        barmode="group", xaxis_title="Year", yaxis_title="Markdown amount",
        margin=dict(t=70),
        updatemenus=[dict(buttons=buttons, direction="down", x=1, xanchor="right", y=1.18,
                          yanchor="top", bgcolor=SURFACE, bordercolor=AXIS,
                          font=dict(color=TEXT))],
    )
    money_axis(fig)
    t = by_store.round(2).reset_index()
    return fig, t[(t[md].sum(axis=1) != 0)]


def r6_store_type(sw):
    t = (sw.groupby(["store_id", "store_type"])["weekly_sales"].sum()
         .reset_index().sort_values("weekly_sales"))
    fig = go.Figure()
    for typ in sorted(t["store_type"].unique()):
        g = t[t["store_type"] == typ]
        fig.add_bar(y=[f"Store {s}" for s in g["store_id"]], x=g["weekly_sales"], orientation="h",
                    name=f"Type {typ}", marker_color=TYPE_COLORS[typ], **BAR,
                    hovertemplate="%{y} (type " + typ + ")<br>Total sales: $%{x:,.0f}<extra></extra>")
    fig.update_layout(height=900, bargap=0.2, yaxis=dict(categoryorder="array",
                      categoryarray=[f"Store {s}" for s in t["store_id"]], showgrid=False,
                      tickfont=dict(size=11)),
                      xaxis=dict(title="Total sales", showgrid=True, gridcolor=GRID))
    money_axis(fig, "x")
    totals = t.groupby("store_type")["weekly_sales"].agg(["sum", "count"])
    return fig, t.sort_values("weekly_sales", ascending=False).round(2), totals


def r7_fuel_year(sw):
    weekly = sw.groupby("sales_date")["fuel_price"].mean().reset_index()
    yearly = sw.groupby("year")["fuel_price"].agg(["mean", "min", "max"]).round(3)
    fig = go.Figure()
    fig.add_scatter(x=weekly["sales_date"], y=weekly["fuel_price"], name="Average fuel price",
                    mode="lines", line=dict(color=BLUE, width=2),
                    hovertemplate="Week of %{x|%d %b %Y}<br>Avg fuel price: $%{y:.3f}<extra></extra>")
    weekly_peak = weekly.groupby(weekly["sales_date"].dt.year)["fuel_price"].max()
    for year, row in yearly.iterrows():
        fig.add_annotation(x=f"{year}-07-01", y=weekly_peak[year], yshift=16, showarrow=False,
                           text=f"{year} avg ${row['mean']:.2f}", font=dict(color=TEXT_2, size=12))
    fig.update_layout(xaxis_title="Week", yaxis=dict(title="Fuel price (per gallon)", tickprefix="$",
                      tickformat=".2f"), showlegend=False)
    return fig, yearly.reset_index()


def r8_year_month_date(sw):
    weekly = sw.groupby(["sales_date", "is_holiday"])["weekly_sales"].sum().reset_index()
    hol = weekly[weekly["is_holiday"]]
    fig = go.Figure()
    fig.add_scatter(x=weekly["sales_date"], y=weekly["weekly_sales"], name="Total weekly sales",
                    mode="lines", line=dict(color=BLUE, width=2),
                    hovertemplate=f"Week of %{{x|%d %b %Y}}<br>Sales: {MONEY}<extra></extra>")
    fig.add_scatter(x=hol["sales_date"], y=hol["weekly_sales"], name="Holiday week", mode="markers",
                    marker=dict(size=10, color=ORANGE, line=dict(color=SURFACE, width=2)),
                    hovertemplate=f"Holiday week of %{{x|%d %b %Y}}<br>Sales: {MONEY}<extra></extra>")
    fig.update_layout(
        yaxis_title="Total weekly sales (all stores)",
        xaxis=dict(title="Week", rangeslider=dict(visible=True, thickness=0.08),
                   rangeselector=dict(buttons=[dict(count=3, label="3m", step="month", stepmode="backward"),
                                               dict(count=1, label="1y", step="year", stepmode="backward"),
                                               dict(step="all", label="All")],
                                      bgcolor="#f4f4f4", activecolor="#dcdcdc", x=0, y=1.08)),
        legend=dict(x=1, xanchor="right"),
        margin=dict(t=60),
    )
    money_axis(fig)
    by_year = sw.groupby("year")["weekly_sales"].sum()
    by_month = sw.groupby(["year", "month"])["weekly_sales"].sum().unstack().round(2)
    by_month.columns = [MONTHS[m - 1] for m in by_month.columns]
    return fig, by_month.reset_index(), by_year


def r9_cpi(sw):
    fig = go.Figure()
    for typ, g in sw.groupby("store_type"):
        fig.add_scattergl(x=g["cpi"], y=g["weekly_sales"], name=f"Type {typ}", mode="markers",
                          customdata=g[["store_id", "sales_date"]].astype(str),
                          marker=dict(size=6, color=TYPE_COLORS[typ], opacity=0.55),
                          hovertemplate=("Store %{customdata[0]}, week of %{customdata[1]}"
                                         f"<br>CPI: %{{x:.1f}}<br>Weekly sales: {MONEY}<extra></extra>"))
    fig.update_layout(xaxis_title="Consumer price index (CPI)", yaxis_title="Store weekly sales")
    money_axis(fig)
    bands = pd.cut(sw["cpi"], bins=range(120, 240, 10), right=False)
    t = (sw.assign(cpi_band=bands.astype(str)).groupby("cpi_band")["weekly_sales"]
         .agg(store_weeks="count", avg_weekly_sales="mean").round(2).reset_index())
    return fig, t[t["store_weeks"] > 0]


def r10_department(dept, top=20):
    t = dept.sort_values("weekly_sales", ascending=False).reset_index(drop=True)
    t["share_pct"] = (t["weekly_sales"] / t["weekly_sales"].sum() * 100).round(2)
    top_t = t.head(top).iloc[::-1]
    fig = go.Figure()
    fig.add_bar(y=[f"Dept {d}" for d in top_t["dept_id"]], x=top_t["weekly_sales"], orientation="h",
                marker_color=BLUE, customdata=top_t["share_pct"], **BAR,
                text=[f"${v / 1e6:,.0f}M" for v in top_t["weekly_sales"]], textposition="outside",
                textfont=dict(color=TEXT_2, size=11), cliponaxis=False,
                hovertemplate="%{y}<br>Total sales: $%{x:,.0f}<br>Share: %{customdata:.1f}%<extra></extra>")
    fig.update_layout(height=650, showlegend=False,
                      yaxis=dict(showgrid=False, tickfont=dict(size=11)),
                      xaxis=dict(title="Total sales", showgrid=True, gridcolor=GRID),
                      margin=dict(r=70))
    money_axis(fig, "x")
    return fig, t.round(2)


# ---------------------------------------------------------------------------
# HTML assembly
# ---------------------------------------------------------------------------
CSS = """
:root { color-scheme: light; }
body { margin: 0; background: #f6f6f6; color: #191919;
       font-family: "Segoe UI", system-ui, -apple-system, sans-serif; }
header { background: #fff; border-bottom: 1px solid #e2e2e2; padding: 28px 40px 20px; }
header h1 { margin: 0 0 4px; font-size: 26px; font-weight: 600; }
header p { margin: 0; color: #666; }
main { max-width: 1240px; margin: 0 auto; padding: 24px 40px 60px; }
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 16px;
        margin-bottom: 24px; }
.kpi { background: #fff; border: 1px solid #e2e2e2; border-radius: 8px; padding: 16px 20px; }
.kpi .v { font-size: 26px; font-weight: 600; }
.kpi .l { color: #666; font-size: 13px; margin-top: 2px; }
nav { background: #fff; border: 1px solid #e2e2e2; border-radius: 8px; padding: 12px 20px;
      margin-bottom: 24px; font-size: 14px; line-height: 1.9; }
nav a { color: #1b64be; margin-right: 14px; text-decoration: none; white-space: nowrap; }
nav a:hover { text-decoration: underline; }
section { background: #fff; border: 1px solid #e2e2e2; border-radius: 8px; padding: 20px 24px 12px;
          margin-bottom: 24px; }
section h2 { margin: 0 0 4px; font-size: 19px; font-weight: 600; }
section .sub { margin: 0 0 8px; color: #666; font-size: 14px; }
section .insight { margin: 4px 0 8px; font-size: 14px; }
details { margin: 8px 0 6px; font-size: 13px; }
summary { cursor: pointer; color: #1b64be; }
.tbl { max-height: 360px; overflow: auto; margin-top: 8px; border: 1px solid #ececec; }
table { border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }
th, td { padding: 4px 10px; text-align: right; border-bottom: 1px solid #f0f0f0; white-space: nowrap; }
th { position: sticky; top: 0; background: #fafafa; color: #444; font-weight: 600; }
th:first-child, td:first-child { text-align: left; }
footer { color: #888; font-size: 12px; text-align: center; padding: 0 0 30px; }
"""


def table_html(df: pd.DataFrame) -> str:
    fmt = df.copy()
    for c in fmt.columns:
        if pd.api.types.is_float_dtype(fmt[c]):
            fmt[c] = fmt[c].map(lambda v: "" if pd.isna(v) else f"{v:,.2f}")
    return '<div class="tbl">' + fmt.to_html(index=False, border=0, escape=True) + "</div>"


def section(i, title, sub, insight, fig, table, include_js):
    body = fig.to_html(full_html=False, include_plotlyjs="inline" if include_js else False,
                       config={"displaylogo": False, "responsive": True})
    return f"""
<section id="r{i}">
  <h2>{i}. {html.escape(title)}</h2>
  <p class="sub">{html.escape(sub)}</p>
  <p class="insight">{insight}</p>
  {body}
  <details><summary>Show data table</summary>{table_html(table)}</details>
</section>"""


def build_report(sw, dept, out_path: Path):
    m = lambda v: f"${v / 1e9:,.2f}bn" if v >= 1e9 else f"${v / 1e6:,.1f}M"

    f1, t1 = r1_store_holiday(sw)
    f2, t2 = r2_temperature_year(sw)
    f3, t3 = r3_store_size(sw)
    f4, t4 = r4_type_month(sw)
    f5, t5 = r5_markdown_year_store(sw)
    f6, t6, type_totals = r6_store_type(sw)
    f7, t7 = r7_fuel_year(sw)
    f8, t8, by_year = r8_year_month_date(sw)
    f9, t9 = r9_cpi(sw)
    f10, t10 = r10_department(dept)

    total = sw["weekly_sales"].sum()
    hol = sw.groupby("is_holiday")["weekly_sales"].mean()
    hol_lift = (hol[True] / hol[False] - 1) * 100
    corr_size = t3["store_size"].corr(t3["avg_weekly_sales"])
    corr_cpi = sw["cpi"].corr(sw["weekly_sales"])
    best_month = t4.set_index("month").mean(axis=1).idxmax()
    top_store = t6.iloc[0]
    top_dept = t10.iloc[0]
    top5_share = t10.head(5)["share_pct"].sum()
    type_share = (type_totals["sum"] / type_totals["sum"].sum() * 100).round(1)
    md_total = sw[[f"markdown{i}" for i in range(1, 6)]].sum().sum()
    first, last = sw["sales_date"].min(), sw["sales_date"].max()
    fuel = t7.set_index("year")["mean"]

    kpis = [
        (m(total), "Total sales"),
        (f"{sw['store_id'].nunique()}", "Stores"),
        (f"{dept['dept_id'].nunique()}", "Departments"),
        (f"{sw['sales_date'].nunique()}", "Weeks"),
        (f"{first:%d %b %Y} to {last:%d %b %Y}", "Date range"),
    ]
    kpi_html = "".join(f'<div class="kpi"><div class="v">{v}</div><div class="l">{l}</div></div>'
                       for v, l in kpis)

    sections = [
        (1, "Weekly sales by store and holiday",
         "Average weekly sales per store in holiday weeks compared with other weeks. Averages are used "
         "because there are only 10 holiday weeks against 133 normal weeks.",
         f"Holiday weeks average <b>{hol_lift:+.1f}%</b> more sales than normal weeks across all stores.",
         f1, t1),
        (2, "Weekly sales by temperature and year",
         "Average weekly sales per store, grouped into 10 °F temperature bands, with one line per year.",
         "Sales stay fairly flat across temperatures; the weak bands at the extremes have few store-weeks.",
         f2, t2),
        (3, "Weekly sales by store size",
         "Each point is a store: its size against its average weekly sales, coloured by store type.",
         f"Bigger stores sell more (correlation <b>{corr_size:.2f}</b>), and the store types split cleanly by size.",
         f3, t3),
        (4, "Weekly sales by store type and month",
         "Average weekly sales per store for each month, by store type (averages, so the partial years "
         "2010 and 2012 don't distort the months).",
         f"<b>{best_month}</b> is the strongest month overall, driven by the holiday season; "
         "type A stores lead in every month.",
         f4, t4),
        (5, "Markdown sales by year and store",
         "Total of each markdown type by year. Use the dropdown to switch to a single store. "
         "Markdown data only starts in November 2011, so 2010 is empty.",
         f"Markdowns total <b>{m(md_total)}</b> across all stores.",
         f5, t5),
        (6, "Weekly sales by store type",
         "Total sales for each store, sorted, and coloured by store type.",
         "Share of total sales: " + ", ".join(f"type {k} <b>{v}%</b> ({type_totals.loc[k, 'count']} stores)"
                                              for k, v in type_share.items())
         + f". Top store: <b>Store {int(top_store['store_id'])}</b> ({m(top_store['weekly_sales'])}).",
         f6, t6),
        (7, "Fuel price by year",
         "Average fuel price across all stores each week (fuel price is a per-store, per-week value, "
         "so it is averaged rather than summed).",
         "Average fuel price: " + ", ".join(f"{y} <b>${p:.2f}</b>" for y, p in fuel.items()) + ".",
         f7, t7),
        (8, "Weekly sales by year, month and date",
         "Total sales for all stores each week. Holiday weeks are marked; use the slider or buttons to zoom.",
         "Sales by year: " + ", ".join(f"{y} <b>{m(v)}</b>" for y, v in by_year.items())
         + " (2010 and 2012 are partial years).",
         f8, t8),
        (9, "Weekly sales by CPI",
         "Each point is one store in one week: CPI against that store's weekly sales.",
         f"CPI has almost no relationship with sales (correlation <b>{corr_cpi:.2f}</b>); the clusters "
         "are regions with different CPI levels.",
         f9, t9),
        (10, "Department-wise weekly sales",
         "The 20 departments with the highest total sales. The data table lists every department.",
         f"Top department: <b>Dept {int(top_dept['dept_id'])}</b> ({m(top_dept['weekly_sales'])}). "
         f"The top 5 departments make up <b>{top5_share:.1f}%</b> of all sales.",
         f10, t10),
    ]

    nav = "".join(f'<a href="#r{i}">{i}. {html.escape(t)}</a>' for i, t, *_ in sections)
    body = "".join(section(*s, include_js=(s[0] == 1)) for s in sections)
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Walmart sales report</title><style>{CSS}</style></head>
<body>
<header><h1>Walmart sales report</h1>
<p>Source: Snowflake {SCHEMA}.WALMART_FACT_TABLE (current versions), WALMART_STORE_DIM and WALMART_DATE_DIM.
Generated {datetime.now():%d %b %Y %H:%M}.</p></header>
<main>
<div class="kpis">{kpi_html}</div>
<nav>{nav}</nav>
{body}
</main>
<footer>Built with Python, pandas and Plotly. Hover any chart for exact values.</footer>
</body></html>"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(page, encoding="utf-8")


def main():
    here = Path(__file__).resolve().parent
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--profile", default="default", help="dbt profile name (default: default)")
    p.add_argument("--target", default=None, help="dbt target (default: the profile's target)")
    p.add_argument("--out", default=str(here / "output" / "walmart_sales_report.html"))
    a = p.parse_args()

    print("Connecting to Snowflake...")
    conn = snowflake_connect(a.profile, a.target)
    try:
        sw, dept = load_data(conn)
    finally:
        conn.close()
    print(f"Loaded {len(sw):,} store-weeks and {len(dept)} departments.")

    out = Path(a.out)
    build_report(sw, dept, out)
    print(f"Report written to {out.resolve()}")


if __name__ == "__main__":
    main()
