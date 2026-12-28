"""The CAN Europe report page: one HTML page with the indicators asked for by Climact
("Report outputs_structure"), from one run.

Charts of the pypsa2html report are read from its built pages (same data, same colours,
same chart functions); the indicators it does not have come from
``can_report_data.json`` (``can_report_data.py``). Every number of the text is computed.

    PYTHONPATH=../pypsa2html/src python ../PATEX2PYPSA/PATEX_PyPSA/scripts/build_can_report.py \\
        . <run> --scenario "Reference, with green imports" [--full-report URL]

Writes ``results/<run>/can_report/index.html``. Needs the run's built report
(``results/<run>/html``); opens no network.
"""

import argparse
import base64
import html
import io
import json
import re
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from pypsa2html.charts import phaseout
from pypsa2html.charts.keyfigures import _KF_POWER_PANELS, _capacity_panels, info_icon, trend_lines
from pypsa2html.report.render import PLOTLY_CDN, figure_to_html

REF = 2025
#: top layer of the supplier charts where demand exceeds every supplier at its REF level
EXTRA_IMPORTS = f"Imports above the {REF} level"
#: 1 bcm of natural gas = 36 PJ (lower heating value; 40 MJ/m3 gross x 0.9)
TWH_PER_BCM = 10.0
TWH_PER_MTOE = 11.63
#: Directive (EU) 2023/1791, Art. 4: EU27 final energy consumption in 2030 [Mtoe]
EED_2030 = 763.0
#: Commission, Nuclear Illustrative Programme 2025: EU capacity [GWe]
PINC = {2025: 98.0, 2050: 109.0}

#: name of the spreadsheet with every table of the page
ODS_NAME = "can_report_tables.ods"

INK, MUTED, GRID = "#1d2b2a", "#5d6b69", "#e3e3e3"
GAS_SECTORS = {
    "Industry: energy": "#7b4fa3", "Industry: feedstock": "#c9a0dc",
    "Buildings": "#2b7bba", "Power and heat plants": "#e05b09",
    "Hydrogen production": "#bf13a0", "Transport and shipping": "#2a9d6f",
    "Agriculture": "#b8a100", "Energy sector and other transformation": "#a0a0a0",
}
#: origins of the EU's fossil gas in ``can_report_data.json``
ORIGINS = ("domestic", "neighbours", "world")
NUCLEAR = {"FR": ("France", "#ff8c00"), "ES": ("Spain", "#2b7bba"), "SE": ("Sweden", "#7b4fa3"),
           "CZ": ("Czechia", "#2a9d6f"), "FI": ("Finland", "#bf13a0"),
           "SK": ("Slovakia", "#8c510a"), "": ("Other countries", "#a0a0a0")}


# -- data of the built report -------------------------------------------------

def decode(o):
    """Plotly's base64 arrays -> lists."""
    if isinstance(o, dict):
        if "bdata" in o and "dtype" in o:
            return np.frombuffer(base64.b64decode(o["bdata"]), dtype=o["dtype"]).tolist()
        return {k: decode(v) for k, v in o.items()}
    return [decode(v) for v in o] if isinstance(o, list) else o


class BuiltReport:
    """Figures embedded in the EU pages of a pypsa2html report."""

    def __init__(self, folder, run):
        self.folder, self.run, self.pages = folder, run, {}

    def figures(self, page, section):
        if page not in self.pages:
            self.pages[page] = (self.folder / f"EU_{page}_{self.run}.html").read_text()
        text = self.pages[page]
        start = text.index(f'class="p2h-section" id="{section}"')
        end = text.find('<section class="p2h-section"', start)
        text, out, dec = text[start:end if end > 0 else None], [], json.JSONDecoder()
        for m in re.finditer(r'Plotly\.newPlot\(\s*"[^"]+",\s*', text):
            data, pos = dec.raw_decode(text, m.end())
            layout, _ = dec.raw_decode(text, re.compile(r"[\s,]*").match(text, pos).end())
            layout.pop("template", None)
            out.append(go.Figure(decode(data), decode(layout), skip_invalid=True))
        return out

    def table(self, page, section, variant=None):
        """Series x year of one figure (of one entry of its dropdown)."""
        fig = self.figures(page, section)[0]
        if variant is None:
            shown = [t.visible is not False for t in fig.data]
        else:
            button = next(b for m in fig.layout.updatemenus for b in m.buttons if b.label == variant)
            shown = button.args[0]["visible"]
        rows = {}
        for t, on in zip(fig.data, shown):
            if on and t.name:
                for x, y in zip(t.x, t.y):
                    rows.setdefault(re.sub(r"\s+", " ", t.name), {})[int(x)] = float(y)
        return pd.DataFrame(rows).T.sort_index(axis=1)


# -- charts -------------------------------------------------------------------

def finish(fig, unit, height=420, legend=True):
    fig.update_layout(
        height=height, font={"size": 13, "color": INK, "family": "system-ui, sans-serif"},
        margin={"l": 60, "r": 24, "t": 36, "b": 40}, paper_bgcolor="white", title=None,
        showlegend=legend, hoverlabel={"font": {"size": 13}},
        legend={"orientation": "h", "yanchor": "top", "y": -0.12, "x": 0, "title": None})
    if unit:
        fig.update_yaxes(title_text=unit, row=1, col=1) if fig._grid_ref else \
            fig.update_yaxes(title_text=unit)
    return fig


def shade(fig, n=1):
    """Grey band on the statistics year of categorical axes."""
    for i in range(1, n + 1):
        ax = "" if i == 1 else str(i)
        fig.add_shape(type="rect", xref=f"x{ax}", yref=f"y{ax} domain", x0=-.5, x1=.5, y0=0, y1=1,
                      fillcolor="rgba(128,128,128,0.12)", line_width=0, layer="below")
    return fig


def largest_first(fig, whole=False):
    """Stacked bars from the largest share (bottom) to the smallest (top) of the first bar
    (``whole``: of all the bars of the first panel); ties by the next bars. A series has the
    same place in every panel and every year."""
    bars = [t for t in fig.data if t.type == "bar"]
    key = {}
    for t in bars:  # first panel where the series appears
        y = np.nan_to_num(np.array(t.y, dtype=float))
        key.setdefault(t.name, (float(y.sum()),) if whole else tuple(y))
    bars = sorted(bars, key=lambda t: key[t.name], reverse=True)
    bars.sort(key=lambda t: int((t.xaxis or "x")[1:] or 1))  # legend: panel by panel
    fig.data = [*bars, *(t for t in fig.data if t.type != "bar")]
    return fig


def stacked(table, colours, unit, *, factor=1.0, twh=False, totals=True, height=420,
            band=True):
    """Stacked bars of a series x year table; ``factor`` converts it to ``unit``."""
    fig = go.Figure()
    years = [str(c) for c in table.columns]
    for name in table.index:
        if table.loc[name].abs().sum() < 1e-9:
            continue
        raw = table.loc[name].astype(float)
        extra = " (%{customdata:,.0f} TWh)" if twh else ""
        fig.add_bar(x=years, y=(raw * factor).round(2), name=name, marker_color=colours[name],
                    marker_line={"color": "white", "width": 1.5}, customdata=raw.to_numpy(), width=.62,
                    hovertemplate=f"{html.escape(name)}: %{{y:,.1f}} {unit}{extra}<extra></extra>")
    if totals:
        total = table.clip(lower=0).sum() * factor
        fig.add_scatter(x=years, y=total, mode="text", text=[f"<b>{v:,.0f}</b>" for v in total],
                        textposition="top center", showlegend=False, hoverinfo="skip")
        fig.update_yaxes(range=[min(0, float((table.clip(upper=0).sum() * factor).min()) * 1.1),
                                float(total.max()) * 1.12])
    fig.update_layout(barmode="relative", hovermode="x unified")
    finish(largest_first(fig), unit, height)
    return shade(fig) if band else fig


def lines(table, colours, unit, *, height=380):
    fig = go.Figure()
    for name in table.index:
        s = table.loc[name].dropna()
        fig.add_scatter(x=list(s.index), y=s.round(2), name=name, mode="lines+markers",
                        line={"color": colours[name], "width": 2.5}, marker={"size": 8},
                        hovertemplate=f"{html.escape(name)}: %{{y:,.1f}} {unit}<extra></extra>")
    fig.update_layout(hovermode="x unified")
    fig.update_xaxes(tickvals=list(table.columns))
    fig.update_yaxes(rangemode="tozero")
    return finish(fig, unit, height)


def panels(items, *, height=320, names=None):
    """Small multiples: ``[(title, unit, series x year table, colours)]``."""
    fig = make_subplots(rows=1, cols=len(items), subplot_titles=[i[0] for i in items],
                        horizontal_spacing=.09)
    seen = set()
    for c, (_title, unit, table, colours) in enumerate(items, 1):
        for name in table.index:
            s = table.loc[name].dropna()
            fig.add_bar(x=[str(y) for y in s.index], y=s.round(2), name=name, legendgroup=name,
                        showlegend=name not in seen, marker_color=colours[name],
                        hovertemplate=f"%{{x}}: %{{y:,.1f}} {unit}<extra>{html.escape(name)}</extra>",
                        row=1, col=c)
            seen.add(name)
        fig.update_xaxes(type="category", categoryorder="array",
                         categoryarray=[str(y) for y in table.columns], row=1, col=c)
        fig.update_yaxes(title_text=unit, rangemode="tozero", row=1, col=c)
    fig.update_layout(barmode="group", bargap=.3)
    return finish(fig, None, height, legend=len(seen) > 1)


class DataTable(str):
    """HTML of a data table that keeps its numbers for the spreadsheet (``blocks``:
    ``[(unit, table)]``)."""


def data_table(table, unit, decimals=0, extra=None):
    """The numbers of a chart, folded under it; ``extra`` = (unit, factor)."""
    blocks = [(unit, 1.0)] + ([extra] if extra else [])
    head = "".join(f"<th>{c}</th>" for c in table.columns)
    body = ""
    for u, f in blocks:
        for name, row in table.iterrows():
            cells = "".join("<td>–</td>" if pd.isna(v) else f"<td>{num(v * f, decimals)}</td>"
                            for v in row)
            body += f"<tr><th>{html.escape(str(name))}</th><td class='u'>{u}</td>{cells}</tr>"
    out = DataTable(f"<details><summary>Data table</summary><div class='scroll'><table><thead><tr><th></th>"
            f"<th>Unit</th>{head}</tr></thead><tbody>{body}</tbody></table></div></details>")
    out.blocks = [(u, table * f) for u, f in blocks]
    return out


#: tables of the page, in page order: (title of the chart, blocks of :class:`DataTable`)
SHEETS: list[tuple[str, list]] = []

ODS_XMLNS = " ".join(f'xmlns:{k}="urn:oasis:names:tc:opendocument:xmlns:{v}:1.0"' for k, v in (
    ("office", "office"), ("table", "table"), ("text", "text"), ("style", "style"),
    ("fo", "xsl-fo-compatible")))
ODS_STYLES = (
    '<office:automatic-styles>'
    '<style:style style:name="wide" style:family="table-column"><style:table-column-properties '
    'style:column-width="11cm"/></style:style>'
    '<style:style style:name="col" style:family="table-column"><style:table-column-properties '
    'style:column-width="2.8cm"/></style:style>'
    '<style:style style:name="bold" style:family="table-cell"><style:text-properties '
    'fo:font-weight="bold"/></style:style></office:automatic-styles>')


def spreadsheet(sheets, about):
    """OpenDocument spreadsheet (LibreOffice) of the page's tables as bytes: a contents
    sheet, then one sheet per table, full precision. Written by hand: the format is a zip
    of XML, and no library for it is in the environment."""
    def cell(v, style=""):
        s = f' table:style-name="{style}"' if style else ""
        if isinstance(v, (int, float, np.number)) and not isinstance(v, bool):
            if not np.isfinite(v):
                return "<table:table-cell/>"
            v = repr(round(float(v), 6)).removesuffix(".0")
            return (f'<table:table-cell{s} office:value-type="float" office:value="{v}"><text:p>{v}</text:p>'
                    "</table:table-cell>")
        return (f'<table:table-cell{s} office:value-type="string"><text:p>{html.escape(str(v))}</text:p>'
                "</table:table-cell>")

    def row(values, style=""):
        return f"<table:table-row>{''.join(cell(v, style) for v in values)}</table:table-row>"

    def sheet(name, rows, columns):
        return (f'<table:table table:name="{html.escape(name)}"><table:table-column table:style-name="wide"/>'
                f'<table:table-column table:style-name="col" table:number-columns-repeated="{columns}"/>'
                f"{''.join(rows)}</table:table>")

    names = [f"{k:02d} " + re.sub(r"[^\w ,()-]", "", title)[:27].strip() for k, (title, _b) in enumerate(sheets, 1)]
    body = [sheet("Contents", [row([about[0]], "bold"), *(row([a]) for a in about[1:]), row([""]),
                               row(["Table", "Sheet"], "bold"),
                               *(row([title, k]) for k, (title, _b) in enumerate(sheets, 1))], 1)]
    for name, (title, blocks) in zip(names, sheets):
        columns = [int(c) if str(c).isdigit() else str(c) for c in blocks[0][1].columns]
        rows = [row([title], "bold"), row([""]), row(["", "Unit", *columns], "bold")]
        for unit, table in blocks:
            rows += [row([str(i).strip(), unit, *v]) for i, v in zip(table.index, table.astype(float).to_numpy())]
        body.append(sheet(name, rows, len(columns) + 1))
    head = '<?xml version="1.0" encoding="UTF-8"?>'
    mime = "application/vnd.oasis.opendocument.spreadsheet"
    content = (f'{head}<office:document-content {ODS_XMLNS} office:version="1.2">{ODS_STYLES}<office:body>'
               f"<office:spreadsheet>{''.join(body)}</office:spreadsheet></office:body></office:document-content>")
    manifest = (f'{head}<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
                f'manifest:version="1.2"><manifest:file-entry manifest:full-path="/" manifest:media-type="{mime}"/>'
                '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
                "</manifest:manifest>")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", mime, zipfile.ZIP_STORED)  # first and uncompressed
        z.writestr("content.xml", content)
        z.writestr("META-INF/manifest.xml", manifest)
    return out.getvalue()


def num(v, decimals=0):
    text = f"{v:,.{decimals}f}".replace(",", " ").replace("-", "−")
    return text[1:] if text.startswith("−") and not re.search("[1-9]", text) else text


def figure(title, fig, note="", table="", info=""):
    if isinstance(table, DataTable):
        SHEETS.append((title, table.blocks))
    body = figure_to_html(fig).replace('"displaylogo": false', '"displayModeBar": false')
    slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:60].strip("_")
    return (f"<figure><figcaption>{html.escape(title)}{info_icon(info) if info else ''}</figcaption>"
            f"{body}<p class=save data-name=\"{slug}\" data-title=\"{html.escape(title)}\">Download chart: "
            "<button type=button data-as=png>PNG</button><button type=button data-as=pdf>PDF</button></p>"
            f"{f'<p class=note>{note}</p>' if note else ''}{table}</figure>")


# -- the page -----------------------------------------------------------------

def phaseout_chart(source, fuel, unit, factor):
    """The report's supplier chart in ``unit`` (oil: not the security view)."""
    fig = source.figures("supply", "supply_phaseout")[{"gas": 0, "oil": 1}[fuel]]
    for t in fig.data:
        twh = np.array(t.y, dtype=float)
        t.customdata, t.y = twh, (twh * factor).round(2)
        t.hovertemplate = (f"{html.escape(t.name)}: %{{y:,.0f}} {unit} "
                           "(%{customdata:,.0f} TWh)<extra></extra>")
    # demand above every supplier (e.g. a cold weather year): the missing volume can only come
    # from imports beyond their 2025 level, drawn as a top layer where it is needed
    filled = [t for t in fig.data if t.fillcolor]
    lines = [t for t in fig.data if not t.fillcolor]
    extra = np.clip(np.asarray(lines[0].customdata) - np.sum([t.customdata for t in filled], axis=0), 0.0, None)
    if extra.max() > 1.0:
        fig.add_scatter(x=filled[-1].x, y=(extra * factor).round(2), customdata=extra.round(3),
                         name=EXTRA_IMPORTS, stackgroup=filled[-1].stackgroup, mode="lines",
                         fillcolor="#bdbdbd", fillpattern={"shape": "/", "fgcolor": "#525252"},
                         line={"color": "#525252", "width": 0.5},
                         hovertemplate=(f"{EXTRA_IMPORTS}: %{{y:,.1f}} {unit} "
                                        "(%{customdata:,.0f} TWh)<extra></extra>"))
        fig.data = tuple(filled) + (fig.data[-1],) + tuple(lines)  # on top of the stack, under the lines
    fig.layout.shapes, fig.layout.annotations = [], []
    fig.add_vrect(x0=REF, x1=REF + 2.5, fillcolor="rgba(128,128,128,0.12)", line_width=0,
                  layer="below")
    fig.update_layout(hovermode="x unified")
    finish(fig, unit, 500)
    fig.update_layout(legend={"traceorder": "reversed"})
    return fig


def extra_imports_note(available, unit, factor):
    """Sentence for the chart note when the top layer of extra imports is drawn, else ''."""
    if EXTRA_IMPORTS not in available.index:
        return ""
    extra = available.loc[EXTRA_IMPORTS]
    extra = extra[extra > 1.0]
    years = ", ".join(f"{num(v * factor, 1)} {unit} in {y}" for y, v in extra.items())
    return (f" In this run demand is above all these suppliers: the hatched top layer is what would have to be "
            f"imported beyond the {REF} level ({years}).")


def used_by_supplier(fig, years):
    """Supply under the demand line of a supplier chart [TWh, group x year]: the stack
    filled from the bottom up to the demand. Returns (available, used, demand)."""
    table = pd.DataFrame({t.name: dict(zip(map(int, t.x), t.customdata)) for t in fig.data}).T[years]
    available = table.loc[[t.name for t in fig.data if t.fillcolor]]  # bottom of the stack first
    demand = table.drop(index=available.index).iloc[0]
    below = available.cumsum().shift(fill_value=0.0)
    used = (demand - below).clip(lower=0.0).where(lambda left: left < available, available)
    if (short := (demand - used.sum()).abs().max()) > 1.0:
        raise ValueError(f"supplier chart: {short:.1f} TWh of demand without a supplier")
    return available, used, demand


def supplier_table(available, used, demand):
    return pd.concat([available[::-1].rename(index=lambda g: f"Available: {g}"),
                      demand.to_frame("EU demand").T, used[::-1].rename(index=lambda g: f"Used: {g}")])


def mix_or_pie(fig, mix, unit="TWh", factor=1.0):
    """Buttons on the stacked chart: all years (as it is), or the pie of one year.
    ``mix`` in TWh, shown in ``unit``."""
    colours = {t.name: t.fillcolor for t in fig.data if t.fillcolor}
    stack, years = len(fig.data), list(mix.columns)
    if missing := set(mix.index) - set(colours):
        raise ValueError(f"pie: no colour for {missing}")
    for y in years:
        s = mix[y].clip(lower=0.0)
        s = s[s > 0.0005 * s.sum()].sort_values(ascending=False)  # largest first, clockwise from noon
        share = 100 * s / s.sum()
        fig.add_pie(labels=list(s.index), values=(s * factor).round(2), customdata=s.round(0), sort=False, direction="clockwise", hole=.45,
                    marker={"colors": [colours[g] for g in s.index], "line": {"color": "white", "width": 1.5}},
                    text=[f"{g} {v:.0f} %" if v >= 1.5 else "" for g, v in share.items()], textinfo="text",
                    textposition="outside", visible=False, showlegend=False,
                    title={"text": f"<b>{y}</b><br>{num(s.sum() * factor)} {unit}", "font": {"size": 16}},
                    domain={"x": [.15, .85], "y": [.06, .94]},
                    hovertemplate=f"%{{label}}: %{{value:,.0f}} {unit} (%{{percent}})"
                                  + ("" if unit == "TWh" else "<br>%{customdata:,.0f} TWh") + "<extra></extra>")
    shapes = [s.to_plotly_json() for s in fig.layout.shapes]
    notes = [a.to_plotly_json() for a in fig.layout.annotations]
    buttons = [{"label": "All years", "method": "update", "args": [
        {"visible": [True] * stack + [False] * len(years)},
        {"xaxis.visible": True, "yaxis.visible": True, "shapes": shapes, "annotations": notes}]}]
    for i, y in enumerate(years):
        buttons.append({"label": str(y), "method": "update", "args": [
            {"visible": [False] * stack + [j == i for j in range(len(years))]},
            {"xaxis.visible": False, "yaxis.visible": False, "shapes": [], "annotations": []}]})
    fig.update_layout(height=540, margin={"t": 70}, updatemenus=[{
        "type": "buttons", "direction": "right", "buttons": buttons, "active": 0, "showactive": True,
        "x": 0, "xanchor": "left", "y": 1.14, "yanchor": "top", "pad": {"t": 0, "r": 6},
        "bgcolor": "white", "bordercolor": "#b9c6c2"}])


def build(root, run, scenario, full_report):
    results = root / "results" / run
    data = json.loads((results / "can_report_data.json").read_text())
    if data["run"] != run:
        raise SystemExit("can_report_data.json belongs to another run")
    src = BuiltReport(results / "html", run)
    model, stat = {int(k): v for k, v in data["horizons"].items()}, data["statistics"]
    horizons = sorted(model)
    years, last = [REF, *horizons], horizons[-1]
    bcm, mtoe = 1 / TWH_PER_BCM, 1 / TWH_PER_MTOE

    def over(get, ref=None):
        """Series over the years; the statistics year is ``ref`` (or missing)."""
        return pd.Series({REF: np.nan if ref is None else ref, **{h: get(model[h]) for h in horizons}})

    # -- indicators
    res = src.table("key_figures", "key_figures_res_share")
    res_final, res_elec = res.loc["Gross final energy consumption"], res.loc["Electricity (RES-E)"]
    electrified = src.table("key_figures", "key_figures_electrification")
    all_sectors = electrified.loc["All sectors, incl. international aviation"]
    by_sector = src.table("fec", "fec_by_sector", "All energies").drop(index="Total")
    by_carrier = src.table("fec", "fec_by_carrier", "All sectors")
    ambient = by_carrier.loc["Ambient heat"]
    # EU methodology (final energy consumption, Europe 2020-2030): no non-energy use, no
    # maritime bunkers, no ambient heat; international aviation included
    sectors = pd.DataFrame({
        "Industry": by_sector.loc["Industry"],
        "Buildings": by_sector.loc[["Residential and Tertiary", "Tertiary"]].sum(),
        "Transport": by_sector.loc[["Domestic transport", "Rail Network"]].sum(),
        "Aviation": by_sector.loc["Aviation bunkers"],
        "Agriculture": by_sector.loc["Agriculture"]}).T[years]
    for name, code in (("Buildings", "Residential and Tertiary"), ("Industry", "Industry"),
                       ("Agriculture", "Agriculture")):
        own = src.table("fec", "fec_by_carrier", code)
        if "Ambient heat" in own.index:
            sectors.loc[name] -= own.loc["Ambient heat"].reindex(years).fillna(0.0)
    final = sectors.sum()
    others = by_sector.loc[["Non-energy", "Maritime bunkers", "Energy"]].sum()[years]
    if (by_sector.sum()[years] - ambient[years] - others - final).abs().max() > 1.0:
        raise ValueError("final energy by sector and by carrier do not match")
    mix = src.table("key_figures", "key_figures_elec_mix").drop(index="Total")
    generation = mix.drop(index="Net imports", errors="ignore").sum()[years]

    origin = pd.DataFrame({o: over(lambda m: m["gas_supply"]["EU"][o], stat["gas_supply"]["EU"][o])
                           for o in ORIGINS}).T
    fossil_gas = origin.sum()
    net = pd.DataFrame({
        "Fossil gas": over(lambda m: m["net_imports"]["gas"], stat["net_imports"]["gas"]),
        "Oil": over(lambda m: m["net_imports"]["oil"], stat["net_imports"]["oil"]),
        "Coal": over(lambda m: 0.0, stat["net_imports"]["coal"]),
        "Green hydrogen and derived fuels": over(lambda m: sum(m["green_imports"].values()), 0.0),
    }).T
    if imports_coal(src):
        raise ValueError("the run imports coal: add it to the import chart")
    fossil = net.loc[["Fossil gas", "Oil", "Coal"]].sum()
    gas = pd.DataFrame({y: (stat if y == REF else model[y])["gas_by_sector"] for y in years})
    gas = gas.reindex(list(GAS_SECTORS)).fillna(0.0)
    green_gas = gas.sum() - fossil_gas

    nuc_gw = pd.DataFrame({y: (stat if y == REF else model[y])["nuclear"]["gw"] for y in years}
                          ).fillna(0.0)
    nuc = {k: over(lambda m: m["nuclear"][k], stat["nuclear"][k]) for k in ("twh", "heat_twh")}
    primary = over(lambda m: m["primary"], stat["primary"])
    nuc_share = pd.DataFrame({"Electricity generation": 100 * nuc["twh"] / generation,
                              "Primary energy (reactor heat)": 100 * nuc["heat_twh"] / primary,
                              "Final energy (nuclear electricity)": 100 * nuc["twh"] / final}).T
    store = lambda t, k, ref=None: over(lambda m: m["storage"][t][k], ref)  # noqa: E731
    ev = lambda k: pd.Series({h: model[h]["ev"][k] for h in horizons})  # noqa: E731
    change = lambda s: 100 * (s[last] / s[REF] - 1)  # noqa: E731

    # -- renewables
    cap = src.table("key_figures", "key_figures_capacity_overview")
    power_panels = [p for p in _KF_POWER_PANELS if p[0] in ("Solar PV", "Wind")]
    names = {t[:1].upper() + t[1:]: t for _p, ts in power_panels for t in ts}
    fleet = cap.loc[[n for n in names if n in cap.index]].rename(index=names)[years] * 1e3
    fleet.columns = [str(c) for c in fleet.columns]
    trends = trend_lines(fleet, power_panels, REF, pd.Series(stat["pace_mw"]), target=last)
    pace_years = "–".join(map(str, stat["pace_years"]))
    fig_cap = _capacity_panels(fleet, power_panels, unit="GW", lines=trends, ref_year=REF,
                               pace_years=pace_years)
    finish(largest_first(fig_cap), None, 480)
    shade(fig_cap, 2)
    rate = {p: {k: r / 1e3 for k, _v, r in ls} for p, ls in trends.items()}
    pv = fleet.loc[[i for i in fleet.index if i.startswith("solar")]].sum() / 1e3
    wind = fleet.loc[["onshore wind", "offshore wind"]].sum() / 1e3

    # clean energy = renewables + nuclear: same method, nuclear counted (can_report_data.py)
    shares = {}
    for key, ren in (("final", res_final), ("electricity", res_elec)):
        for h in horizons:
            if abs(model[h]["shares"]["renewable"][key] - ren[h]) > 0.1:
                raise ValueError("renewable share differs from the report's: rerun can_report_data.py")
        added = over(lambda m: m["shares"]["clean"][key] - m["shares"]["renewable"][key],  # noqa: B023
                     stat["nuclear_points"][key])
        shares[key] = pd.DataFrame({"Renewable": ren[years], "Nuclear (added for clean energy)": added}).T
    share_colours = {"Renewable": "#2a9d8f", "Nuclear (added for clean energy)": "#ff8c00"}
    fig_res = panels([("Final energy", "%", shares["final"], share_colours),
                      ("Electricity", "%", shares["electricity"], share_colours)], height=400)
    fig_res.update_traces(texttemplate="%{y:.0f} %", textposition="inside", insidetextanchor="middle",
                          textangle=0, textfont={"color": "white"}, selector={"name": "Renewable"})
    for c, s in enumerate(shares.values(), 1):
        fig_res.add_scatter(x=[str(y) for y in years], y=s.sum(), mode="text", textposition="top center",
                            text=[f"<b>{v:.0f} %</b>" for v in s.sum()], showlegend=False,
                            hovertemplate="%{x}: %{y:,.1f} %<extra>Clean energy (total)</extra>", row=1, col=c)
    largest_first(fig_res).update_layout(barmode="stack")
    fig_res.update_yaxes(range=[0, 115])
    clean_table = pd.DataFrame({f"{n}: {k}": v for n, s in (("Final energy", shares["final"]),
                                                          ("Electricity", shares["electricity"]))
                                for k, v in (("renewable", s.iloc[0]), ("clean (renewable + nuclear)", s.sum()))}).T
    shade(fig_res, 2)

    fig_mix = src.figures("key_figures", "key_figures_elec_mix")[0]
    fig_mix.update_layout(hovermode="x unified")
    finish(fig_mix, "TWh/year", 480)
    fig_mix.update_layout(legend={"traceorder": "reversed"})
    mix_or_pie(fig_mix, mix[years])
    keep = {"Buildings (residential and tertiary)": ("Buildings", "#2b7bba"),
            "Industry (energy uses)": ("Industry", "#7b4fa3"),
            "Transport (road and rail)": ("Transport (road and rail)", "#2a9d6f"),
            "All sectors, incl. international aviation": ("All sectors, incl. international aviation", "#1d2b2a")}
    el = electrified.loc[list(keep), years].rename(index={k: v[0] for k, v in keep.items()})
    fig_el = lines(el, dict(keep.values()), "%")

    # -- efficiency
    sector_colours = {"Industry": "#7b4fa3", "Buildings": "#2b7bba", "Transport": "#2a9d6f",
                      "Aviation": "#e08214", "Agriculture": "#b8a100"}
    fig_fec = stacked(sectors, sector_colours, "Mtoe", factor=mtoe, twh=True, height=460)
    fig_fec.add_scatter(x=["2030"], y=[EED_2030], mode="markers", name="EU target for 2030 (763 Mtoe)",
                        marker={"symbol": "line-ew", "size": 70, "line": {"width": 3, "color": "#c0392b"}},
                        hovertemplate="EU target: 763 Mtoe<extra></extra>")
    gap = final[2030] * mtoe - EED_2030 if 2030 in final else np.nan

    # -- gas
    fig_gas = stacked(gas, GAS_SECTORS, "bcm", factor=bcm, twh=True, height=500)
    fig_gas.add_scatter(x=[str(h) for h in horizons], y=fossil_gas[horizons] * bcm, name="of which fossil gas",
                        mode="markers", marker={"symbol": "diamond", "size": 12, "color": INK,
                                                "line": {"color": "white", "width": 2}},
                        hovertemplate="of which fossil: %{y:,.1f} bcm<extra></extra>")

    setter = pd.DataFrame({h: model[h]["gas_price_setting"] for h in horizons})
    price_set = pd.DataFrame({"Gas power plants (CCGT, OCGT)": setter.loc["share_plants"],
                              "Gas CHP plants": setter.loc["share_chp"]}).T.astype(float)
    fig_setter = stacked(price_set, {"Gas power plants (CCGT, OCGT)": "#e05b09", "Gas CHP plants": "#f2b48c"},
                         "%", height=420, band=False)
    fig_setter.update_traces(hovertemplate="%{fullData.name}: %{y:,.1f} %<extra></extra>", selector={"type": "bar"})
    fig_setter.data[-1].text = [f"<b>{v:,.1f} %</b>" for v in price_set.sum()]
    setter_table = pd.DataFrame({
        "Electricity priced by gas plants (% of EU generation)": price_set.sum(),
        "of which gas power plants (CCGT, OCGT) (%)": price_set.iloc[0],
        "of which gas CHP plants (%)": price_set.iloc[1],
        "Hours and zones priced by gas plants (% of zone-hours)": setter.loc["hours"].astype(float),
        "Average price when gas sets it (EUR/MWh)": setter.loc["price_gas_set"].astype(float),
        "Average price otherwise (EUR/MWh)": setter.loc["price_other"].astype(float),
        "EU electricity generation (TWh/year)": setter.loc["generation_twh"].astype(float)}).T
    # gas-fired power plants: capacity, peak output, full-load hours (optional key of
    # can_report_data.json: ``can_report_data.py --only gas_plants``)
    plants_part = []
    if "gas_plants" in stat and all("gas_plants" in model[h] for h in horizons):
        gp, gs = {h: model[h]["gas_plants"] for h in horizons}, stat["gas_plants"]
        kinds = {"CCGT": "#a85522", "Gas CHP": "#8d5e56", "OCGT": "#e0986c"}
        xs = [str(y) for y in years]
        plant_gw = pd.DataFrame({REF: pd.Series(gs["gw"], dtype=float),
                                 **{h: pd.Series(gp[h]["gw"], dtype=float) for h in horizons}}
                                ).reindex(list(kinds)).fillna(0.0)[years]
        plant_flh = pd.DataFrame({h: pd.Series(gp[h]["full_load_hours"], dtype=float) for h in horizons}
                                 ).reindex(list(kinds)).reindex(columns=years)
        flh_all = pd.Series({REF: gs["full_load_hours_total"], **{h: gp[h]["full_load_hours_total"] for h in horizons}})
        peak = pd.Series({h: gp[h]["peak_gw"] for h in horizons}).reindex(years)
        plant_twh = pd.Series({REF: gs["twh_total"], **{h: sum(gp[h]["twh"].values()) for h in horizons}})
        plant_total = plant_gw.sum()
        shown = [k for k in kinds if plant_gw.loc[k].abs().sum() > 1e-6]
        fig_plants = make_subplots(rows=1, cols=2, horizontal_spacing=.1, subplot_titles=[
            "Installed capacity and peak output", "Full-load hours"])
        for name in shown:
            fig_plants.add_bar(x=xs, y=plant_gw.loc[name].round(2), name=name, legendgroup=name,
                               marker_color=kinds[name], marker_line={"color": "white", "width": 1.5}, width=.62,
                               hovertemplate=f"{name}: %{{y:,.1f}} GW<extra></extra>", row=1, col=1)
        fig_plants.add_scatter(x=xs, y=plant_total, mode="text", text=[f"<b>{v:,.0f}</b>" for v in plant_total],
                               textposition="top center", showlegend=False, hoverinfo="skip", row=1, col=1)
        fig_plants.add_scatter(x=[str(h) for h in horizons], y=peak[horizons].round(1),
                               name="Peak output of all gas plants together", mode="markers",
                               marker={"symbol": "diamond", "size": 13, "color": INK, "line": {"color": "white", "width": 2}},
                               hovertemplate="Peak output: %{y:,.1f} GW<extra></extra>", row=1, col=1)
        for name in shown:
            s = plant_flh.loc[name].dropna()
            fig_plants.add_scatter(x=[str(y) for y in s.index], y=s.round(0), name=name, legendgroup=name,
                                   showlegend=False, mode="lines+markers", line={"color": kinds[name], "width": 4},
                                   marker={"size": 8}, hovertemplate=f"{name}: %{{y:,.0f}} h<extra></extra>", row=1, col=2)
        fig_plants.add_scatter(x=xs, y=flh_all.round(0), name="All gas plants (full-load hours)", mode="lines+markers",
                               line={"color": INK, "width": 1.8, "dash": "dot"}, marker={"size": 8, "symbol": "square"},
                               hovertemplate="All gas plants: %{y:,.0f} h<extra></extra>", row=1, col=2)
        for c in (1, 2):
            fig_plants.update_xaxes(type="category", categoryorder="array", categoryarray=xs, row=1, col=c)
        fig_plants.update_yaxes(title_text="GW", range=[0, float(plant_total.max()) * 1.12], row=1, col=1)
        fig_plants.update_yaxes(title_text="hours/year", rangemode="tozero", row=1, col=2)
        fig_plants.update_layout(barmode="relative", hovermode="x unified")
        finish(largest_first(fig_plants), None, 440)
        shade(fig_plants, 2)
        plants_table = pd.DataFrame({
            **{f"Installed capacity: {k} (GW)": plant_gw.loc[k] for k in shown},
            "Installed capacity: all gas plants (GW)": plant_total,
            "Peak output of all gas plants together (GW)": peak,
            "Peak output / installed capacity (%)": 100 * peak / plant_total,
            "Electricity generated (TWh/year)": plant_twh,
            **{f"Full-load hours: {k}": plant_flh.loc[k] for k in shown},
            "Full-load hours: all gas plants": flh_all}).T.astype(float)
        step = gp[last]["step_hours"]
        when = pd.Timestamp(gp[last]["peak_time"])
        plants_part = [figure(
            "Gas power plants: capacity, peak output and hours of use", fig_plants,
            f"Electric capacity of the EU's gas-fired plants: combined-cycle (CCGT), open-cycle (OCGT) and gas CHP. "
            f"Diamonds: the highest output of all gas plants together in one {step:g}-hour step of the model, the "
            f"capacity really called on at once ({num(peak[last])} GW in {last}, {num(100 * peak[last] / plant_total[last])} % "
            f"of the fleet, on {when.day} {when:%B} at {when:%H:%M} of the weather year). Full-load hours = "
            f"electricity generated in the year / installed capacity: {num(flh_all[horizons[0]])} hours in "
            f"{horizons[0]}, {num(flh_all[last])} in {last}.",
            data_table(plants_table, "", 0),
            f"{REF}: the model's base-year fleet (powerplantmatching; gas units without a reported closure year retired "
            "after 37 years; it counts gas CHP units as CCGT) and Ember's gross gas-fired generation (2026 release), "
            "which also covers industrial and other plants outside that fleet, so the full-load hours are an upper "
            "estimate. No statistic of the peak output, nor of the hours per plant type. In the model years, existing "
            "plants stay until the end of their technical life and new ones are built only where the cost optimisation "
            "finds them worth their cost (no capacity market or reserve margin). Gas plants include those burning "
            "biomethane or synthetic gas blended in the grid.")]
    fig_suppliers = phaseout_chart(src, "gas", "bcm", bcm)
    available, used, demand = used_by_supplier(fig_suppliers, years)
    suppliers = supplier_table(available, used, demand)
    mix_or_pie(fig_suppliers, used, "bcm", bcm)
    neighbours = ["Norway", "United Kingdom"]
    split = pd.DataFrame({"domestic": used.loc[phaseout.DOMESTIC], "neighbours": used.loc[neighbours].sum(),
                          "world": used.drop(index=[phaseout.DOMESTIC, *neighbours]).sum()}).T
    # 2025 differs: can_report_data.json books the EU's net sales to Switzerland elsewhere
    if (off := (split - origin)[horizons].abs().max().max()) > 1.0:
        raise ValueError(f"gas by supplier and gas by origin differ by {off:.1f} TWh")
    fig_oil = phaseout_chart(src, "oil", "Mtoe", mtoe)
    oil_available, oil_used, oil_demand = used_by_supplier(fig_oil, years)
    mix_or_pie(fig_oil, oil_used, "Mtoe", mtoe)
    gap_gas = (demand - fossil_gas[years]).abs().max()
    if gap_gas > 1.0:
        raise ValueError(f"gas demand of the report and of can_report_data.json differ by {gap_gas:.1f} TWh")

    fig_level = go.Figure()
    greys = {REF: "#8a8a8a", **dict(zip(horizons, ["#f2b48c", "#e05b09", "#7f3305"]))}
    for y in years:
        s = stat["gas_level"] if y == REF else model[y]["storage"]["Gas storage"]["level"]
        fig_level.add_scatter(
            x=[f"2023-{pd.Timestamp(2023, 1, 1) + pd.Timedelta(days=d - 1):%m-%d}" for d in s["day"]],
            y=np.array(s["twh"]) * bcm, name=f"{y} (statistics)" if y == REF else str(y), mode="lines",
            line={"color": greys[y], "width": 2.5, "dash": "dash" if y == REF else "solid"},
            hovertemplate=f"{y}: %{{y:,.1f}} bcm<extra></extra>")
    fig_level.update_xaxes(tickformat="%b", hoverformat="%d %b")
    fig_level.update_layout(hovermode="x unified")
    finish(fig_level, "bcm above the yearly minimum", 400)
    swing = over(lambda m: m["storage"]["Gas storage"]["swing"], max(stat["gas_level"]["twh"]))
    storage_table = pd.DataFrame({
        "Seasonal volume used (bcm)": swing * bcm,
        "Gas withdrawn over the year, net of all sites (bcm)": store("Gas storage", "discharge") * bcm,
        "Highest withdrawal rate (GW)": store("Gas storage", "power"),
        "Seasonal volume as % of yearly gas demand": 100 * swing / gas.sum()}).T

    # -- flexibility
    tech = {"Batteries": "#2b7bba", "Pumped hydro": "#298c81"}
    pumped = stat["pumped_hydro_twh"]
    b25 = float(cap.loc["Battery power", REF])
    phs_gw = store("Pumped hydro", "power", model[horizons[0]]["storage"]["Pumped hydro"]["power"])
    use = {"power": pd.DataFrame({"Batteries": store("Batteries", "power", b25),
                                  "Pumped hydro": phs_gw}).T,
           "twh": pd.DataFrame({"Batteries": store("Batteries", "discharge"),
                                "Pumped hydro": store("Pumped hydro", "discharge", pumped)}).T,
           "hours": pd.DataFrame({"Batteries": store("Batteries", "full_load_hours"),
                                  "Pumped hydro": store("Pumped hydro", "full_load_hours",
                                                        1e3 * pumped / phs_gw[REF])}).T}
    fig_use = panels([("Installed discharge power", "GW", use["power"], tech),
                      ("Electricity returned to the grid", "TWh/year", use["twh"], tech),
                      ("Hours of use at full power", "hours/year", use["hours"], tech)], height=380)
    shade(fig_use, 3)
    use_table = pd.concat([use["power"].rename(index=lambda i: f"{i}: power (GW)"),
                           use["twh"].rename(index=lambda i: f"{i}: discharge (TWh/year)"),
                           use["hours"].rename(index=lambda i: f"{i}: full-load hours")])
    energy = pd.DataFrame({
        "Batteries": store("Batteries", "energy", float(
            src.table("key_figures", "key_figures_storage_overview").loc["Grid-scale battery", REF])),
        "Hydrogen storage": store("Hydrogen storage", "energy", 0.0)}).T / 1e3
    fig_energy = panels([(n, "TWh", energy.loc[[n]], {n: c}) for n, c in (
        ("Batteries", "#2b7bba"), ("Hydrogen storage", "#bf13a0"))])
    fig_energy.update_layout(showlegend=False)
    shade(fig_energy, 2)

    smart, other, free = "Flexible charging", "Other charging", "Same energy, no car flexible"
    evc = {smart: "#2a9d6f", other: "#9fc4e8"}
    cars = pd.DataFrame({other: ev("fleet_million") - ev("steered_million"), smart: ev("steered_million")}).T
    share = 100 * ev("market_share")
    fig_fleet = stacked(cars, evc, "million", totals=False, height=400, band=False)
    fleet_ev = ev("fleet_million")
    fig_fleet.add_scatter(x=[str(h) for h in horizons], y=fleet_ev, mode="text", textposition="top center",
                          text=[f"<b>{fleet_ev[h]:.0f} million, {share[h]:.0f} % flexible</b>" for h in horizons],
                          showlegend=False, hoverinfo="skip")
    fig_fleet.update_yaxes(range=[0, 1.12 * fleet_ev.max()])
    fig_fleet.update_layout(hovermode="x unified")
    without, with_ = "If no car were flexible", "With flexible charging"
    gain = {without: "#9aa5a3", with_: "#2a9d6f"}
    price_names = {"Other charging": "#9fc4e8", "Flexible charging": "#2a9d6f"}
    fig_gain = panels([
        ("Charging power in the 5 % most expensive hours", "GW",
         pd.DataFrame({without: ev("scarce_unsteered_gw"), with_: ev("scarce_gw")}).T, gain),
        ("Average price of the electricity used", "EUR/MWh",
         pd.DataFrame({"Other charging": ev("price_other"), "Flexible charging": ev("price_smart")}).T,
         price_names)], height=380)
    fig_gain.update_traces(texttemplate="%{y:.0f}", textposition="outside", cliponaxis=False)
    for c, k in enumerate(("scarce_unsteered_gw", "price_other"), 1):
        fig_gain.update_yaxes(range=[0, 1.15 * ev(k).max()], row=1, col=c)
    fig_day = make_subplots(rows=1, cols=len(horizons), subplot_titles=[str(h) for h in horizons],
                            shared_yaxes=True, horizontal_spacing=.04)
    for c, h in enumerate(horizons, 1):
        d = model[h]["ev"]["day"]
        x = [f"{i:02d}:00" for i in d["hour"]]
        for name, key in ((other, "other"), (smart, "smart")):
            fig_day.add_bar(x=x, y=d[key], name=name, legendgroup=name, showlegend=c == 1,
                            marker_color=evc[name], marker_line={"color": "white", "width": 1},
                            hovertemplate=f"{name}: %{{y:,.0f}} GW<extra></extra>", row=1, col=c)
        fig_day.add_scatter(x=x, y=d["unsteered"], name=free, legendgroup=free, showlegend=c == 1,
                            mode="lines", line={"color": INK, "width": 2, "dash": "dash"},
                            hovertemplate=f"{free}: %{{y:,.0f}} GW<extra></extra>", row=1, col=c)
    day_table = pd.DataFrame({f"{h}, {n.lower()}": dict(zip(x, model[h]["ev"]["day"][k])) for h in horizons
                              for n, k in ((smart, "smart"), (other, "other"), (free, "unsteered"))}).T
    largest_first(fig_day, whole=True).update_layout(barmode="stack", hovermode="x unified", bargap=.08)
    finish(fig_day, "GW", 380)
    ev_table = pd.DataFrame({
        "Charging in the 5 % most expensive hours (GW)": ev("scarce_gw"),
        "Same, if no car were flexible (GW)": ev("scarce_unsteered_gw"),
        "Average price, flexible charging (EUR/MWh)": ev("price_smart"),
        "Average price, other charging (EUR/MWh)": ev("price_other"),
        "Highest charging power of the year (GW)": ev("peak_gw"),
        "Same, if no car were flexible (GW) ": ev("peak_unsteered_gw")}).T

    flex = lambda t, k: pd.Series({h: model[h]["flexible_industry"][t][k] for h in horizons})  # noqa: E731
    flex_colours = {"Electrolysis": "#bf13a0", "Ammonia synthesis": "#46caf0"}
    fig_flex = panels([
        ("Electricity used", "TWh/year", pd.DataFrame({t: flex(t, "twh") for t in flex_colours}).T,
         flex_colours),
        ("of which moved in time", "TWh/year",
         pd.DataFrame({t: flex(t, "shifted_twh") for t in flex_colours}).T, flex_colours)])
    flat = flex("Electrolysis", "mean_gw")[last], flex("Electrolysis", "scarce_gw")[last]
    ind = model[last]["flexible_industry"]["industry_electricity"]
    if not ind["flat"]:
        raise ValueError("industry electricity is no longer a flat load: revise the text")
    flex_table = pd.concat([pd.DataFrame({
        f"{t}: electricity used (TWh/year)": flex(t, "twh"),
        f"{t}: moved in time (TWh/year)": flex(t, "shifted_twh"),
        f"{t}: installed (GW of electricity)": flex(t, "power_gw")}).T for t in flex_colours])

    # -- nuclear
    main = [c for c in NUCLEAR if c]
    fleet_n = pd.DataFrame({NUCLEAR[c][0]: nuc_gw.loc[c] for c in main if c in nuc_gw.index}).T
    fleet_n.loc["Other countries"] = nuc_gw.drop(index=main, errors="ignore").sum()
    total_n = fleet_n.sum()
    fig_nuc = go.Figure()
    for name, colour in NUCLEAR.values():
        if name in fleet_n.index:
            fig_nuc.add_bar(x=years, y=fleet_n.loc[name].round(2), name=name, marker_color=colour,
                            width=2.8, marker_line={"color": "white", "width": 1.5},
                            hovertemplate=f"{name}: %{{y:,.1f}} GW<extra></extra>")
    fig_nuc.add_scatter(x=list(PINC), y=list(PINC.values()), mode="markers",
                        name="European Commission outlook (2025 and 2050)",
                        marker={"size": 13, "symbol": "diamond", "color": "#c0392b",
                                "line": {"color": "white", "width": 1.5}},
                        hovertemplate="Commission outlook: %{y:,.0f} GW<extra></extra>")
    largest_first(fig_nuc).update_layout(barmode="stack")
    fig_nuc.update_xaxes(tickvals=[*years, 2050], ticktext=[
        *(f"{y}<br><b>{total_n[y]:.0f} GW</b>" for y in years), "2050"])
    fig_nuc.update_yaxes(range=[0, 125])
    finish(fig_nuc, "GW", 480)
    fig_nuc.update_layout(legend={"y": -0.17})
    fig_nshare = lines(nuc_share, dict(zip(nuc_share.index, ("#ff8c00", "#7b4fa3", "#2b7bba"))), "%")

    import_colours = {"Fossil gas": "#e05b09", "Oil": "#808080", "Coal": "#3c3c3c",
                      "Green hydrogen and derived fuels": "#2a9d6f"}
    fig_imports = stacked(net, import_colours, "TWh/year", height=440)

    # -- text
    ru = stacked_suppliers(src, horizons)
    phs = use["twh"].loc["Pumped hydro"]
    top = int(phs.idxmax())
    phs_text = (f"Pumped hydro goes from {num(phs[REF])} TWh in {REF} to {num(phs[top])} TWh in {top}"
                + ("." if top == last else f", then {num(phs[last])} TWh in {last}: the new batteries lose less energy per "
                   "cycle and serve the same evening and night hours."))
    b30 = use["power"].loc["Batteries", horizons[0]]
    no_new = (f"; the model finds no need for more by {horizons[0]}, although the market is growing"
              if b30 < 1.02 * b25 else "")
    r_need, p_need = rate["Solar PV"], rate["Wind"]
    speed = lambda r: (f"{num(r['needed'])} GW a year are needed on average until {last}, against "  # noqa: E731
                       f"{num(r['pace'])} GW a year in {pace_years}")
    above = (f"{num(gap)} Mtoe above" if gap > 0 else f"{num(-gap)} Mtoe below")
    world = origin.loc["world"]
    share_world = 100 * world / fossil_gas
    covered = [h for h in horizons if world[h] < 0.5 * TWH_PER_BCM]
    gas_lead = (f"Gas from outside Europe goes from {num(world[REF] * bcm)} bcm in {REF} to "
                + (f"zero in {covered[0]}: production in the EU, Norway and the UK is then enough."
                   if covered else f"{num(world[last] * bcm)} bcm in {last}, {num(share_world[last])} % of fossil gas demand."))
    sections = [
        ("renewables", "Renewables and electrification",
         f"Renewables grow from {num(res_elec[REF])} % to {num(res_elec[last])} % of electricity, and electricity "
         f"from {num(all_sectors[REF])} % to {num(all_sectors[last])} % of energy use",
         f"Solar reaches {num(pv[str(last)])} GW and wind {num(wind[str(last)])} GW in {last}. "
         f"Solar: {speed(r_need)}. Wind: {speed(p_need)}.", [
            figure("Share of renewable energy, and of clean energy with nuclear", fig_res,
                   "Green: renewable energy as the EU counts it (Eurostat SHARES method), without nuclear. Orange: what "
                   "nuclear adds. The figure on top is the clean energy share, renewables plus nuclear."
                   " Electricity: shares of the electricity consumed in the EU, not counting electricity used to make "
                   "hydrogen. As in the EU method, that electricity is deducted from renewables only, so nuclear's share "
                   "is higher here than in the Electricity supply chart."
                   + (" The total can pass 100 % when the EU exports electricity."
                      if shares["electricity"].sum().max() > 100 else ""),
                   data_table(clean_table, "%", 1),
                   "Clean energy is not an official EU indicator: it is the same calculation with nuclear electricity "
                   "counted like renewable electricity, also in the hydrogen and fuels made from it. Fossil plants with "
                   f"CO2 capture are not counted. {REF}: renewable shares from Eurostat (provisional); nuclear = gross "
                   "generation / gross final consumption, from Eurostat's 2024 balances and 2025 monthly electricity "
                   "data (total energy consumption: 2024)."),
            figure("Installed solar and wind capacity against today's pace", fig_cap,
                   f"Dashed: average deployment needed from {REF} to {last}. Dotted: pace of {pace_years} "
                   "continued (net additions, Ember).", data_table(fleet / 1e3, "GW")),
            figure("Electricity supply", fig_mix,
                   "Use the buttons to see all years together, or the shares in one year.", data_table(mix[years], "TWh/year")),
            figure("Electricity in final energy use, by sector", fig_el,
                   "Direct use of electricity, EV charging included, over final energy as the EU counts it: without the "
                   "ambient heat of heat pumps, raw materials and shipping. Hydrogen and district heating do not count as "
                   f"electricity. {REF}: Eurostat energy balances of 2024, the latest.", data_table(el, "%", 1))]),
        ("efficiency", "Energy efficiency",
         f"Final energy demand falls by {num(-change(final))} % by {last}",
         f"In 2030 demand is {num(final[2030] * mtoe)} Mtoe, {above} the EU target of 763 Mtoe." if gap == gap else "", [
            figure("Final energy consumption by sector, EU methodology", fig_fec,
                   "Scope of the Energy Efficiency Directive: international aviation included; non-energy uses, "
                   "shipping and the ambient heat of heat pumps excluded.",
                   data_table(sectors, "TWh/year", extra=("Mtoe", mtoe)))]),
        ("gas", "Fossil fuel dependence",
         f"Net fossil fuel imports fall by {num(-change(fossil))} %, and fossil gas demand from {num(fossil_gas[REF] * bcm)} to {num(fossil_gas[last] * bcm)} bcm",
         gas_lead, [
            figure("Net imports of the EU by fuel", fig_imports,
                   f"Net imports = imports minus exports, Norway and the UK included. In {last} the run also "
                   f"imports {num(net.loc['Green hydrogen and derived fuels', last])} TWh of green hydrogen, "
                   "ammonia and synthetic fuels.", data_table(net, "TWh/year")),
            figure("Gas demand by sector", fig_gas,
                   f"All gas: fossil, biomethane and synthetic; the diamonds show the fossil part. Biomethane and "
                   f"synthetic gas supply {num(green_gas[last] * bcm)} bcm in {last}. The {REF} bar is fossil gas only.",
                   data_table(gas[gas.sum(axis=1) > 0], "TWh/year", extra=("bcm", bcm)),
                   f"{REF}: plants from Eurostat's monthly gas statistics of 2025 (main activity producers); final uses "
                   "from the 2024 energy balances, the latest; the grey part is the rest of the 2025 demand (energy "
                   "sector, industrial cogeneration, hydrogen production in refineries, losses). "
                   + ("In the model years the grey part is the refineries' own gas (PatEx's refinery own use per "
                      "unit of oil refined); the model has no other energy-sector gas, nor gas in agriculture."
                      if gas.loc["Energy sector and other transformation", horizons].sum() > 0 else
                      "The model has no separate item for it, nor for gas in agriculture.")),
            figure("Electricity whose price gas plants set", fig_setter,
                   f"Share of the electricity generated in the EU in the 3-hour steps and bidding zones where a gas plant "
                   f"sets the price: {num(price_set.sum()[horizons[0]], 1)} % in {horizons[0]}, "
                   f"{num(price_set.sum()[last], 1)} % in {last}. A gas plant sets the price when it runs and its cost of "
                   "producing one more MWh of electricity equals the price of its zone (within 0.5 EUR/MWh). That cost "
                   "comes from the model's own prices: gas, CO2 and the plant's variable cost, divided by its efficiency; "
                   "for CHP plants the value of the heat they also produce is deducted. A zone with no gas plant at the "
                   "margin also counts when its price equals the cost of a gas plant at the margin elsewhere (no "
                   "congestion between them). Each step and zone is weighted by the electricity generated there. In the "
                   "other hours, renewables, storage, flexible demand (electrolysers, heat pumps, cars) or other plants "
                   "set the price.",
                   data_table(setter_table, "", 1),
                   "The model's prices are those of a cost optimisation with perfect foresight: no bidding, start-up costs "
                   "or scarcity mark-ups, every 3 hours. Gas plants include those burning biomethane or synthetic gas "
                   f"blended in the grid. {REF} is not shown (no model result)."),
            *plants_part,
            figure("Gas: today's suppliers against future demand", fig_suppliers,
                   f"Other suppliers are held at their {REF} level. Domestic production is what the EU uses of its own gas; "
                   "Norway and the UK show what they can export after their own use (official forecasts). Where the black line falls below an area, that supply is no "
                   f"longer needed.{extra_imports_note(available, 'bcm', bcm)} {ru['gas']} The buttons show, for one year, the share of each "
                   "supplier in the gas used.<br>Origin of the gas: Eurostat asks for the country that produced it, but pipeline gas is "
                   "sometimes reported under the last country it crossed. The clear cases are corrected here (Tunisia: North "
                   "Africa; Turkey and Serbia: Russia or Caspian). Gas that only passed through the United Kingdom cannot be told "
                   "apart, so part of the UK's share may come from elsewhere.",
                   data_table(suppliers, "TWh/year", extra=("bcm", bcm)),
                   "Demand is met first by EU production, then by Norway and the UK, then by the rest of the world. This order "
                   "is a rule applied to the model's gas demand, not a result: the model sees almost the same price for "
                   "every origin, and the order between world suppliers is only a reading aid. EU production is limited to "
                   "national forecasts (TYNDP 2024 where there is none), restarted from 2025 statistics; it includes "
                   "Romania's Neptun Deep field from 2027. Pipeline limits are not checked. "
                   f"United Kingdom: {REF} is actual net trade with the EU; later years are its production minus its own use, so "
                   "the two are not the same measure. The split between world suppliers in the pie charts follows the order of the chart. Net imports per group: imports minus exports. Gas reported from Turkey is booked to its origin "
                   "(TurkStream: Russia; TANAP/TAP: Caspian), Tunisia to North Africa. France does not publish the "
                   "origin of its LNG: it is in other countries."),
            figure("Oil: today's suppliers against future demand", fig_oil,
                   f"Crude oil and products, read in the same way, pie charts included.{extra_imports_note(oil_available, 'Mtoe', mtoe)} {ru['oil']}<br>"
                   "Origin of the oil: crude oil is recorded under the country that produced it, even when it passes through "
                   "others. Refined products are recorded under the country that refined or shipped them, so the crude they were "
                   "made from may come from elsewhere.",
                   data_table(supplier_table(oil_available, oil_used, oil_demand), "TWh/year", extra=("Mtoe", mtoe)),
                   "Other suppliers are held at their 2025 level; Norway and the UK follow their official production "
                   "forecasts. The order is a reading aid: the model does not choose between suppliers. In the pie "
                   "charts, oil is taken from the bottom of the chart up to the demand."),
            figure("Seasonal use of gas storage", fig_level,
                   f"Gas in storage above the lowest point of the year. The seasonal volume goes from "
                   f"{num(swing[REF] * bcm)} bcm in {REF} to {num(swing[last] * bcm)} bcm in {last}, while the available "
                   f"storage capacity stays at {num(model[last]['storage']['Gas storage']['energy'] / 1e3 * bcm)} bcm.",
                   data_table(storage_table, "", 1),
                   "The model knows the weather of the whole year and has no filling obligation or security reserve, so "
                   "it uses less storage than operators would. 2025: monthly stock changes, Eurostat.")]),
        ("flexibility", "Flexibility",
         f"Batteries grow from {num(b25)} to {num(use['power'].loc['Batteries', last])} GW, almost all of it after {horizons[0]}",
         f"In {last}, batteries return {num(use['twh'].loc['Batteries', last])} TWh to the grid. {phs_text}", [
            figure("Electricity storage: capacity and real use", fig_use,
                   "Hours of use at full power = yearly discharge / installed power. Batteries: grid-scale and home. "
                   f"Their {REF} power is the fleet really installed at the end of the year (market data, see ⓘ)"
                   f"{no_new}. Pumped hydro capacity is today's fleet, unchanged.",
                   data_table(use_table, "", 0),
                   "Batteries 2025: SolarPower Europe, EU Battery Storage Market Review (January 2026), for the EU total "
                   "and the largest markets; national statistics or PV capacity for the split between other countries. "
                   "The review gives energy (GWh); power is derived from published storage durations, so it is less "
                   "certain. No statistic of their yearly discharge. Pumped hydro 2025: generation from pumped storage reported to Eurostat. The model dispatches with "
                   "full knowledge of the year, so its use of pumped hydro is an upper estimate."),
            figure("Energy capacity of batteries and hydrogen storage", fig_energy, "", data_table(energy, "TWh", 2)),
            figure("Smart charging: how many electric cars and vans are flexible", fig_fleet,
                   "An assumption, not a result: the percentage is the share of vehicles that let the power market choose "
                   "when they charge, from Elia's High Flex case (extended beyond 2036). The others charge as soon "
                   "as they are plugged in, or follow the tariff or solar panels of the home. No vehicle sends power back to the grid.",
                   data_table(pd.DataFrame({
                       "Electric cars and vans (million)": ev("fleet_million"),
                       "of which flexible (million)": ev("steered_million"), "of which flexible (%)": share,
                       "Flexible charging (TWh/year)": ev("smart_twh"),
                       "Other charging (TWh/year)": ev("other_twh")}).T, "", 1),
                   "Elia, Adequacy and Flexibility Study 2025. Model settings: 11 kW per charger and 60 kWh of battery per "
                   "vehicle; a flexible vehicle can only charge when plugged in."),
            figure("Smart charging: when cars charge on an average day", fig_day,
                   "Average power of each three-hour block, UTC. Flexible cars move their charging to the midday solar "
                   "hours; the dashed line is the same energy if no car were flexible.",
                   data_table(day_table, "GW", 0)),
            figure("Smart charging: what it brings", fig_gain,
                   f"Flexible cars avoid the hours when power is scarce. In {last} they pay {num(ev('price_smart')[last])} "
                   f"EUR/MWh on average, against {num(ev('price_other')[last])} for the others. They do not lower the highest "
                   f"charging power of the year, which is reached in hours of cheap solar power ({num(ev('peak_gw')[last])} GW, "
                   f"against {num(ev('peak_unsteered_gw')[last])} GW if no car were flexible).",
                   data_table(ev_table, "", 0)),
            figure("Flexible hydrogen and ammonia production", fig_flex,
                   f"Moved in time = electricity used above the yearly average power. In the 5 % dearest hours of {last}, "
                   f"electrolysers draw {num(flat[1])} GW instead of {num(flat[0])} GW on average. All other industrial "
                   f"electricity ({num(ind['twh'])} TWh) is a constant load in the model: demand response in factories is "
                   "not represented.", data_table(flex_table, "", 1))]),
        ("nuclear", "Nuclear",
         f"Nuclear capacity falls from {num(total_n[REF])} to {num(total_n[last])} GW, and from "
         f"{num(nuc_share.iloc[0][REF])} % to {num(nuc_share.iloc[0][last])} % of electricity",
         f"Its share of primary energy moves from {num(nuc_share.iloc[1][REF])} % to {num(nuc_share.iloc[1][last])} %: "
         "this measure counts the heat of the reactors, and total primary energy falls as well.", [
            figure("Installed nuclear capacity and the Commission's outlook", fig_nuc,
                   f"The Commission expects 98 GW in 2025 and around 109 GW in 2050 (Nuclear Illustrative Programme, "
                   f"2025); it gives no {last} value on its page, and its path between the two years is not known, so only "
                   "the two points are shown. This "
                   "scenario keeps existing reactors and those under construction, with one 10-year extension, and "
                   "builds no others: it stays below the Commission's outlook and leaves out new reactors planned by "
                   "member states.", data_table(fleet_n, "GW", 1)),
            figure("Share of nuclear", fig_nshare,
                   "Electricity: nuclear output / total generation in the EU. Primary energy: heat of the reactors (about "
                   "three times their electricity, the Eurostat convention) / primary energy supply. Final energy: nuclear "
                   "electricity / final energy consumption; indicative, as losses and exports are not deducted.", data_table(nuc_share, "%", 1)),
            "<div class=soon><strong>Sensitivity analysis in preparation.</strong> The effect of allowing new "
            "reactors, for several construction costs, will be added here.</div>"]),
    ]
    modelled = len(data["modelled"])
    method = f"""<ul>
<li><b>Scenario.</b> {html.escape(scenario)}. Energy demand from the PatEx model (Climact); power, heat, gas and hydrogen
supply optimised with PyPSA-Eur (University of Liège) for {", ".join(map(str, horizons))}, every 3 hours of a year.</li>
<li><b>Region.</b> "EU" is the EU without Cyprus and Malta ({len(data["countries"])} countries, over 99 % of EU energy use).
"Europe" adds Norway, the United Kingdom (Great Britain) and Switzerland ({modelled} countries).</li>
<li><b>{REF}.</b> Grey bands are official statistics, not model results: Eurostat (gas and oil trade 2025, energy balances 2024, SHARES),
Ember (electricity and capacities 2025).</li>
<li><b>Units.</b> Lower heating value. 1 bcm of gas = 36 PJ = 10 TWh; 1 Mtoe = 11.63 TWh.</li>
<li><b>References.</b> Energy efficiency target: Directive (EU) 2023/1791, Article 4. Nuclear outlook:
<a href="https://energy.ec.europa.eu/topics/nuclear-energy/nuclear-investment-needs_en">European Commission, Nuclear investment needs</a>.
Smart charging: Elia, Adequacy and Flexibility Study 2025.</li>
<li><b>Model documentation.</b> Data sources, methods and assumptions, topic by topic, with a register of every key
assumption: <a href="methodology.html">How the model works</a> (also as PDF).</li>
</ul>"""
    profiles = profiles_section(results, last)
    if profiles:
        sections.append(profiles)
    nav = "".join(f'<a href="#{i}">{t}</a>' for i, t, *_ in sections) + '<a href="#method">Method</a>'
    main_html = ""
    for k, (i, title, finding, lead, parts) in enumerate(sections):
        main_html += (f'<section id="{i}"><p class=eyebrow>{title}</p><h2>{finding}</h2>'
                      f"{f'<p class=lead>{lead}</p>' if lead else ''}{''.join(parts)}</section>")
    # side page written by build_can_methodology.py into the same folder
    link = '<a class=full href="methodology.html">Model documentation</a>'
    link += f'<a href="{html.escape(full_report)}">Full results</a>' if full_report else ""
    ods = spreadsheet(SHEETS, [
        "The EU energy system to 2040: key results", f"CAN Europe PAC 2.0 scenario. {scenario}.",
        f"{REF}: official statistics; {', '.join(map(str, horizons))}: model results.", f"Run {run}"])
    # inside the page, so that the page can be sent as one file
    download = (f'<a class=download download="{ODS_NAME}" href="data:application/vnd.oasis.opendocument.spreadsheet;base64,'
                f'{base64.b64encode(ods).decode()}">Download all tables (LibreOffice, .ods)</a>')
    page = PAGE.format(script=SAVE_JS, download=download, plotly=PLOTLY_CDN, css=CSS, nav=nav, link=link, scenario=html.escape(scenario),
                       main=main_html, method=method, run=html.escape(run), span=f"{REF}–{last}")
    target = results / "can_report" / "index.html"
    target.parent.mkdir(exist_ok=True)
    (target.parent / ODS_NAME).write_bytes(ods)
    target.write_text(page, encoding="utf-8")
    print("EED 2030 gap", round(gap, 1), "| wrote", target, f"{len(page) / 1e6:.1f} MB")


#: groups of the electricity view that store or move energy rather than generate it
NOT_GENERATION = ("battery", "storage", "discharger", "V2G", "Net imports", "Other (small items)")


def profiles_section(results, last):
    """The profiles window (adapted from Climact's Streamlit page): two stacked charts of
    one carrier each, production or consumption, every time step of a year. Data from
    ``can_report_profiles.py``: one script file per year and carrier, loaded when chosen."""
    path = results / "can_report_profiles.json"
    if not path.exists():
        print("no", path.name, "- profiles window left out")
        return None
    meta = json.loads(path.read_text())
    if meta["run"] != results.name:
        raise SystemExit(f"{path.name} belongs to another run")
    summary = meta["summary"][str(last)]["Electricity"]
    by_group = summary["production_by_group_twh"]
    generation = {k: v for k, v in by_group.items() if not any(w in k for w in NOT_GENERATION)}
    vre = sum(generation.get(k, 0.0) for k in ("solar", "onshore wind", "offshore wind"))
    share = 100 * vre / sum(generation.values())
    step = meta["step_hours"]
    step_text = f"{step:g} hours" if step != 1 else "hour"
    finding = (f"Wind and solar make {num(share)} % of the EU's electricity in {last}: "
               f"supply and demand meet every {step_text} of the year")
    lead = (f"Choose a carrier, a year and a side (what produces it, what consumes it) for each chart. "
            f"In {last}, everything that draws electricity at the same time (consumers, storage charging, electrolysers, "
            f"exports) reaches at most {num(summary['peak_consumption'])} GW.")
    controls = "".join(
        f'<label>{label}<select data-k="{k}"></select></label>' for k, label in (
            ("year", "Year"), ("v1", "Top chart: carrier"), ("s1", "shows"),
            ("v2", "Bottom chart: carrier"), ("s2", "shows"), ("freq", "Time step")))
    note = (f"EU only (the EU countries of the model), every {step_text} of weather year {meta['start'][:4]}. "
            "Production: every flow into the carrier's buses (power plants, conversion, storage discharge); "
            "consumption: every flow out of them (final demand, conversion into other carriers, storage charging). "
            "Groups and colours of the full report; series that never reach 0.1 GW (0.1 kt/h of CO2) are in "
            "\"Other (small items)\". Network losses: losses of the lines, pipelines and distribution grids inside "
            "the EU. Net imports / exports: exchange with Norway, Great Britain and Switzerland; for oil and "
            "methanol, which the model trades on one market for all countries, refining and imports are counted "
            "in the EU and the use of the other three countries is the export. CO2 emitted: CO2 released (+) or "
            "taken from the air by biogenic carbon (−); CO2 captured: what is captured, then stored or used. "
            "Daily, weekly and monthly views add up the energy of each period (GWh a day, TWh a week or a month; "
            "kt and Mt of CO2).")
    info = ("Adapted from Climact's production and consumption profiles page. Zoom: drag on the chart; "
            "double-click to zoom out. Click a legend item to hide it, double-click to keep it alone.")
    data = json.dumps({k: meta[k] for k in ("views", "horizons", "start", "step_hours", "steps")} | {"last": last})
    title = "Production and consumption profiles"
    slug = "eu_profiles"
    body = (f"<figure><figcaption>{title}{info_icon(info)}</figcaption>"
            f'<div class=pcontrols>{controls}<span class=pbuttons><button type=button id=pcsv>Data (CSV)</button></span></div>'
            '<div id=pchart class=plotly-graph-div style="height:860px"><p class=note>Loading…</p></div>'
            f'<p class=save data-name="{slug}" data-title="{title}">Download chart: '
            "<button type=button data-as=png>PNG</button><button type=button data-as=pdf>PDF</button></p>"
            f"<p class=note>{html.escape(note)}</p></figure>"
            f"<script>window.CAN_PROFILES_META={data};{PROFILES_JS}</script>")
    return ("profiles", "Hour by hour", finding, lead, [body])


#: the profiles window: controls, loading of the data files, resampling, the chart, CSV
PROFILES_JS = r"""
(function(){
var M=window.CAN_PROFILES_META,D=window.CAN_PROFILES=window.CAN_PROFILES||{},gd=document.getElementById("pchart");
var views=Object.keys(M.views),first=views[0];
var FREQ=[["3h","Every "+M.step_hours+" hours"],["D","Daily"],["W","Weekly"],["M","Monthly"]];
var st={year:String(M.last),v1:first,s1:"0",v2:first,s2:"1",freq:"3h"};
function sel(k){return document.querySelector('.pcontrols select[data-k="'+k+'"]');}
function fill(k,opts){var s=sel(k);s.innerHTML=opts.map(function(o){return '<option value="'+o[0]+'">'+o[1]+'</option>';}).join("");s.value=st[k];}
function sides(v){return M.views[v].sides;}
function setup(){
  fill("year",M.horizons.map(function(h){return [String(h),String(h)];}));
  fill("v1",views.map(function(v){return [v,v];}));fill("v2",views.map(function(v){return [v,v];}));
  fill("s1",sides(st.v1).map(function(x,i){return [String(i),x];}));fill("s2",sides(st.v2).map(function(x,i){return [String(i),x];}));
  fill("freq",FREQ);
  document.querySelectorAll(".pcontrols select").forEach(function(s){s.addEventListener("change",function(){
    st[s.dataset.k]=s.value;
    if(s.dataset.k==="v1")fill("s1",sides(st.v1).map(function(x,i){return [String(i),x];}));
    if(s.dataset.k==="v2")fill("s2",sides(st.v2).map(function(x,i){return [String(i),x];}));
    draw();});});
  document.getElementById("pcsv").addEventListener("click",csv);
}
function load(v){
  var name=M.views[v].files[st.year];
  if(!name)return Promise.resolve(null);
  if(D[name])return Promise.resolve(D[name]);
  return new Promise(function(ok,ko){var e=document.createElement("script");e.src="profiles/"+name+".js";
    e.onload=function(){ok(D[name]);};e.onerror=function(){ko(new Error("data file "+name+".js not found"));};document.head.appendChild(e);});
}
var t0=new Date(M.start.replace(" ","T")+"Z");
function stamp(i){return new Date(t0.getTime()+i*M.step_hours*3600e3);}
function periods(){
  var key=[],x=[],last=null;
  for(var i=0;i<M.steps;i++){
    var d=stamp(i),k;
    if(st.freq==="3h")k=i;else if(st.freq==="D")k=Math.floor(i*M.step_hours/24);
    else if(st.freq==="W")k=Math.floor(i*M.step_hours/168);else k=d.getUTCMonth();
    if(k!==last){x.push(d.toISOString().slice(0,16).replace("T"," "));last=k;}
    key.push(x.length-1);
  }
  return {key:key,x:x};
}
function units(v){
  var co2=M.views[v].unit!=="GW";
  if(st.freq==="3h")return {u:co2?"kt/h":"GW",f:1};
  if(st.freq==="D")return {u:co2?"kt":"GWh",f:M.step_hours};
  return {u:co2?"Mt":"TWh",f:M.step_hours/1000};
}
/* one side of one carrier: positive (production) or negative (consumption) parts of every
   series, summed per period, largest yearly total first (drawn at the bottom) */
function side(data,v,s,P){
  var sign=s==="0"?1:-1,U=units(v),out=[];
  data.series.forEach(function(se){
    var y=new Array(P.x.length).fill(0),tot=0;
    for(var i=0;i<se.v.length;i++){var a=sign*se.v[i];if(a>0){y[P.key[i]]+=a/data.scale*U.f;tot+=a;}}
    if(tot<=0)return;
    var name=se.name==="Net imports"&&sign<0?"Net exports":se.name;
    out.push({name:name,color:se.color,y:y,tot:tot});
  });
  out.sort(function(a,b){return b.tot-a.tot;});
  return out;
}
var shown=[],turn=0;
function draw(){
  var mine=++turn;
  Promise.all([load(st.v1),load(st.v2)]).then(function(r){
    if(mine!==turn)return;  /* a later choice is being drawn */
    var P=periods(),traces=[],step=st.freq!=="3h";shown=[];
    [[st.v1,st.s1,r[0]],[st.v2,st.s2,r[1]]].forEach(function(c,row){
      if(!c[2])return;
      var U=units(c[0]),label=sides(c[0])[+c[1]];
      var rows=side(c[2],c[0],c[1],P);
      shown.push({title:c[0]+" – "+label.toLowerCase(),unit:U.u,rows:rows});
      rows.forEach(function(se){
        traces.push({type:"scatter",mode:"lines",x:P.x,y:se.y,name:se.name,stackgroup:"g"+row,
          line:{width:0,shape:step?"hv":"linear"},fillcolor:se.color,marker:{color:se.color},
          xaxis:row?"x2":"x",yaxis:row?"y2":"y",legend:row?"legend2":"legend",
          hovertemplate:"%{y:,.1f} "+U.u+"<extra>"+se.name+"</extra>"});
      });
    });
    var leg={traceorder:"reversed",x:1.01,xanchor:"left",yanchor:"top",font:{size:11},
      groupclick:"toggleitem",itemdoubleclick:"toggleothers"};
    var ttl=function(i){var s=shown[i];return s?"<b>"+s.title+"</b> ["+s.unit+"]":"";};
    var layout={height:860,margin:{l:64,r:10,t:40,b:40},paper_bgcolor:"#fff",plot_bgcolor:"#fff",
      font:{size:13,color:"#1d2b2a",family:"system-ui, sans-serif"},hovermode:"x unified",
      xaxis:{matches:"x2",anchor:"y",showticklabels:false,tickformat:"%d %b",gridcolor:"#e3e3e3"},
      xaxis2:{anchor:"y2",tickformat:"%d %b",gridcolor:"#e3e3e3",hoverformat:step?"%d %b":"%d %b %H:%M"},
      yaxis:{domain:[0.55,1],title:{text:shown[0]?shown[0].unit:""},gridcolor:"#e3e3e3",rangemode:"tozero"},
      yaxis2:{domain:[0,0.45],title:{text:shown[1]?shown[1].unit:""},gridcolor:"#e3e3e3",rangemode:"tozero"},
      legend:Object.assign({y:1},leg),legend2:Object.assign({y:0.45},leg),
      annotations:[0,1].map(function(i){return {text:ttl(i),xref:"paper",yref:"paper",x:0,y:i?0.46:1.01,
        xanchor:"left",yanchor:"bottom",showarrow:false,font:{size:14}};})};
    if(!gd._fullLayout)gd.innerHTML="";  /* the "Loading" text, before the first chart */
    Plotly.react(gd,traces,layout,{responsive:true,displaylogo:false,
      modeBarButtonsToRemove:["select2d","lasso2d","autoScale2d","toImage"]});
    var box=document.querySelector('#profiles .save');
    if(box)box.dataset.name="eu_profiles_"+st.year+"_"+st.v1.replace(/ /g,"_")+"_"+st.v2.replace(/ /g,"_")+"_"+st.freq;
  }).catch(function(e){Plotly.purge(gd);gd.innerHTML='<p class=note>'+e.message+'</p>';});
}
function csv(){
  if(!shown.length)return;
  var P=periods(),head=["time"],cols=[];
  shown.forEach(function(s){s.rows.forEach(function(r){head.push(s.title+": "+r.name+" ["+s.unit+"]");cols.push(r.y);});});
  var lines=[head.map(function(h){return '"'+h.replace(/"/g,'""')+'"';}).join(",")];
  for(var i=0;i<P.x.length;i++)lines.push([P.x[i]].concat(cols.map(function(c){return +c[i].toFixed(3);})).join(","));
  var a=document.createElement("a");
  a.href=URL.createObjectURL(new Blob([lines.join("\n")+"\n"],{type:"text/csv"}));
  a.download="eu_profiles_"+st.year+"_"+st.freq+".csv";document.body.appendChild(a);a.click();a.remove();
}
setup();draw();
})();
"""


def imports_coal(src):
    """Whether a horizon imports coal, from the report's per-vector import tables."""
    src.figures("supply", "supply_phaseout")  # loads the page
    text = src.pages["supply"]
    rows = re.findall(r"<tr.*?</tr>", text[text.index('id="supply_imports"'):], re.S)
    cells = [[re.sub("<.*?>", "", c).strip() for c in re.findall(r"<td.*?</td>", r, re.S)]
             for r in rows]
    coal = [c for c in cells if c and c[0] == "coal" and len(c) > 6]  # not the summary table
    if not coal:
        raise ValueError("no coal row in the import tables")
    return any(c[1] != "0" or c[2] != "0" for c in coal)


def stacked_suppliers(src, horizons):
    """One sentence per fuel: the suppliers not needed any more at each horizon."""
    out = {}
    for fuel, k in (("gas", 0), ("oil", 1)):
        fig = src.figures("supply", "supply_phaseout")[k]
        areas = {t.name: dict(zip(map(int, t.x), t.y)) for t in fig.data if t.name in phaseout.GROUPS}
        demand = next(dict(zip(map(int, t.x), t.y)) for t in fig.data if t.name not in phaseout.GROUPS)
        gone, parts, partly = [], [], ""
        for h in horizons:
            level = sum(a[h] for a in areas.values())
            new = []
            for g in phaseout.GROUPS:  # top of the stack first
                if g not in areas:
                    continue
                level -= areas[g][h]
                if level < demand[h]:
                    if g not in gone and h == horizons[0] and demand[h] - level < 0.95 * areas[g][h]:
                        factor, unit = ((1 / TWH_PER_BCM, "bcm") if fuel == "gas"
                                        else (1 / TWH_PER_MTOE, "Mtoe"))
                        partly = (f" In {h}, {(demand[h] - level) * factor:.0f} of the "
                                  f"{areas[g][h] * factor:.0f} {unit} of the {g} area are still needed.")
                    break
                if g not in gone:
                    new.append(g)
            gone += new
            if new:
                parts.append(f"{h}: {', '.join(new)}")
        out[fuel] = f"No longer needed, from the top: {'; '.join(parts)}.{partly}" if parts else partly
    return out


CSS = """
:root{--ink:#1d2b2a;--muted:#5d6b69;--line:#dfe5e3;--accent:#007a5e;--soft:#f3f7f5}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:#fff;color:var(--ink);font:16px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
a{color:var(--accent)}
header{background:#0d3b33;color:#fff;padding:3rem 0 2.6rem}header>div{padding:0 1.5rem}
header>div,main,footer{max-width:1080px;margin:0 auto}
header h1{font-size:clamp(1.8rem,4vw,2.7rem);line-height:1.15;margin:0 0 .6rem;text-wrap:balance}
header p{margin:0;color:#cfe3dc}
header .download{display:inline-block;margin-top:1.2rem;padding:.5rem .95rem;border:1px solid #cfe3dc;border-radius:4px;color:#fff;text-decoration:none}
header .download:hover{background:#fff;color:#0d3b33}
nav{position:sticky;top:0;z-index:40;background:#fff;border-bottom:1px solid var(--line)}
nav>div{max-width:1080px;margin:0 auto;display:flex;gap:1.3rem;overflow-x:auto;padding:.75rem 1.5rem;font-size:.92rem}
nav a{color:var(--ink);text-decoration:none;white-space:nowrap}nav a:hover{color:var(--accent);text-decoration:underline}
nav .full{margin-left:auto;color:var(--accent)}
main{padding:0 1.5rem 2rem}
section{padding:3.2rem 0 1.2rem;border-bottom:1px solid var(--line);scroll-margin-top:2.5rem}
.eyebrow{margin:0;color:var(--accent);font-weight:600}
h2{font-size:clamp(1.35rem,2.6vw,1.8rem);line-height:1.25;margin:.2rem 0 .6rem;max-width:34em;text-wrap:balance}
.lead{font-size:1.06rem;max-width:44em;margin:0 0 1rem}
figure{margin:2.4rem 0}figcaption{font-weight:650;font-size:1.08rem;margin-bottom:.3rem}
.note{color:var(--muted);font-size:.93rem;max-width:50em;margin:.4rem 0}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:.9rem;font-variant-numeric:tabular-nums}
th,td{padding:.42rem .6rem;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
tbody th,thead th:first-child{text-align:left;font-weight:500;white-space:normal}td.u{color:var(--muted)}
.save{color:var(--muted);font-size:.85rem;margin:.2rem 0 .5rem}
.save button{font:inherit;color:var(--accent);background:none;border:1px solid var(--line);border-radius:4px;padding:.1rem .6rem;margin-left:.4rem;cursor:pointer}
.pcontrols{display:flex;flex-wrap:wrap;gap:.6rem 1rem;align-items:flex-end;margin:.6rem 0 .8rem;font-size:.85rem;color:var(--muted)}
.pcontrols label{display:flex;flex-direction:column;gap:.15rem}
.pcontrols select{font:inherit;font-size:.92rem;color:var(--ink);padding:.25rem .4rem;border:1px solid var(--line);border-radius:4px;background:#fff}
.pcontrols button{font:inherit;color:var(--accent);background:none;border:1px solid var(--line);border-radius:4px;padding:.3rem .7rem;cursor:pointer}
.save button:hover,.save button:focus-visible{border-color:var(--accent)}.save button:disabled{opacity:.5;cursor:wait}
details{margin:.5rem 0}summary{cursor:pointer;color:var(--accent);font-size:.92rem}
.soon{background:var(--soft);padding:1.1rem 1.3rem;margin:1.5rem 0}
#method li{margin:.5rem 0;max-width:52em}
footer{padding:1.2rem 1.5rem 3rem;color:var(--muted);font-size:.82rem;overflow-wrap:anywhere}
.p2h-info{position:relative;display:inline-flex;align-items:center;justify-content:center;width:1.15em;height:1.15em;
margin-left:.45em;border:1px solid var(--accent);border-radius:50%;color:var(--accent);font:italic 600 .75rem/1 Georgia,serif;cursor:help}
.p2h-info-pop{display:none;position:absolute;z-index:60;left:0;top:1.6em;width:min(26rem,70vw);padding:.7rem .85rem;background:#fff;
color:var(--ink);border:1px solid var(--line);box-shadow:0 4px 14px rgba(0,0,0,.14);font:400 .86rem/1.45 system-ui,sans-serif}
.p2h-info:hover .p2h-info-pop,.p2h-info:focus .p2h-info-pop{display:block}
@media(max-width:720px){figure{overflow-x:auto}
figure .plotly-graph-div{min-width:640px}}
@media print{nav,.download,.save{display:none}figure{break-inside:avoid}}
"""

#: download of a chart as it is shown (chosen year, hidden series), with its title: PNG at
#: 3x, PDF at 4x the screen size (lossless image in a one-page PDF, no library needed)
SAVE_JS = r"""
(function(){
function shown(gd,title){
  var w=Math.max(gd._fullLayout.width,1000),top=44,l=JSON.parse(JSON.stringify(gd.layout));
  l.updatemenus=[];l.autosize=false;l.width=w;l.height=gd._fullLayout.height+top;
  l.margin=Object.assign({},l.margin,{t:((gd._fullLayout.margin||{}).t||0)+top});
  l.paper_bgcolor="#fff";l.plot_bgcolor="#fff";
  l.title={text:"<b>"+title.replace(/&/g,"&amp;").replace(/</g,"&lt;")+"</b>",x:0,xref:"container",xanchor:"left",
    y:1,yref:"container",yanchor:"top",pad:{t:14,l:14},font:{size:18,color:"#1d2b2a"}};
  return {data:gd.data,layout:l,width:w,height:l.height};
}
function image(gd,title,scale){
  var f=shown(gd,title);
  return Plotly.toImage({data:f.data,layout:f.layout,config:{}},{format:"png",width:f.width,height:f.height,scale:scale})
    .then(function(url){return {url:url,width:f.width,height:f.height};});
}
function save(blob,name){
  var a=document.createElement("a");a.href=URL.createObjectURL(blob);a.download=name;
  document.body.appendChild(a);a.click();a.remove();setTimeout(function(){URL.revokeObjectURL(a.href);},10000);
}
async function pdf(im){
  var img=new Image();img.src=im.url;await img.decode();
  var c=document.createElement("canvas");c.width=img.naturalWidth;c.height=img.naturalHeight;
  var x=c.getContext("2d");x.fillStyle="#fff";x.fillRect(0,0,c.width,c.height);x.drawImage(img,0,0);
  var d=x.getImageData(0,0,c.width,c.height).data,rgb=new Uint8Array(c.width*c.height*3);
  for(var i=0,j=0;i<d.length;i+=4){rgb[j++]=d[i];rgb[j++]=d[i+1];rgb[j++]=d[i+2];}
  var z=new Uint8Array(await new Response(new Blob([rgb]).stream().pipeThrough(new CompressionStream("deflate"))).arrayBuffer());
  var w=(im.width*.75).toFixed(2),h=(im.height*.75).toFixed(2),draw="q "+w+" 0 0 "+h+" 0 0 cm /I Do Q";
  var parts=[],at=[],n=0,enc=new TextEncoder();
  function put(b){if(typeof b==="string")b=enc.encode(b);parts.push(b);n+=b.length;}
  function obj(k,head,stream){at[k]=n;put(k+" 0 obj\n"+head);if(stream){put("\nstream\n");put(stream);put("\nendstream");}put("\nendobj\n");}
  put("%PDF-1.4\n");
  obj(1,"<</Type/Catalog/Pages 2 0 R>>");
  obj(2,"<</Type/Pages/Kids[3 0 R]/Count 1>>");
  obj(3,"<</Type/Page/Parent 2 0 R/MediaBox[0 0 "+w+" "+h+"]/Contents 4 0 R/Resources<</XObject<</I 5 0 R>>>>>>");
  obj(4,"<</Length "+draw.length+">>",draw);
  obj(5,"<</Type/XObject/Subtype/Image/Width "+c.width+"/Height "+c.height+
    "/ColorSpace/DeviceRGB/BitsPerComponent 8/Filter/FlateDecode/Length "+z.length+">>",z);
  var start=n,ref="xref\n0 6\n0000000000 65535 f \n";
  for(var k=1;k<6;k++)ref+=String(at[k]).padStart(10,"0")+" 00000 n \n";
  put(ref+"trailer\n<</Size 6/Root 1 0 R>>\nstartxref\n"+start+"\n%%EOF\n");
  return new Blob(parts,{type:"application/pdf"});
}
document.querySelectorAll(".save button").forEach(function(b){b.addEventListener("click",async function(){
  var box=b.parentNode,gd=box.parentNode.querySelector(".plotly-graph-div"),as=b.dataset.as;
  var m=gd.layout.updatemenus&&gd.layout.updatemenus[0],pick=m&&m.active>0?"_"+m.buttons[m.active].label:"";
  b.disabled=true;
  try{
    var im=await image(gd,box.dataset.title,as==="pdf"?4:3);
    save(as==="pdf"?await pdf(im):await (await fetch(im.url)).blob(),box.dataset.name+pick+"."+as);
  }catch(e){alert("The chart could not be saved: "+e.message);}
  b.disabled=false;
});});
})();
"""

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>The EU energy system to 2040: key results</title>{plotly}<style>{css}</style></head><body>
<header><div><h1>The EU energy system to 2040: key results</h1>
<p>CAN Europe PAC 2.0 scenario, {span}. {scenario}.</p>{download}</div></header>
<nav><div>{nav}{link}</div></nav>
<main>{main}<section id="method"><p class=eyebrow>Method</p><h2>How to read these figures</h2>{method}</section></main>
<footer>PatEx and PyPSA-Eur, University of Liège and Climact. Run {run}.</footer>
<script>{script}</script>
</body></html>
"""


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("pypsa_eur", type=Path)
    p.add_argument("run")
    p.add_argument("--scenario", default="Reference scenario")
    p.add_argument("--full-report", default="", help="link to the pypsa2html report")
    a = p.parse_args()
    build(a.pypsa_eur, a.run, a.scenario, a.full_report)
