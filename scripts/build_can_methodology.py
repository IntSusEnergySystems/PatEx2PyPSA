"""The model documentation page of the CAN Europe report: data sources, methods and
assumptions of the PatEx -> PyPSA-Eur soft-link, sector by sector, for one run.

A side page of ``can_report/index.html`` (``build_can_report.py``). The text summarises the
fork's ``docs/<sector>.md`` files; keep it in step with them. The run's settings (horizons,
CO2 cap, countries, nodes, time steps, weather year, climate shift, cost of capital) are read
from the configuration stored in the solved network, so the page cannot drift from the run.
Sources and assumptions are numbered automatically (bibliography and assumption register).
No PatEx or Climact figures go in this file (public repository).

    python ../PATEX2PYPSA/PATEX_PyPSA/scripts/build_can_methodology.py . <run> [--pdf]

Writes ``results/<run>/can_report/methodology.html`` and, with ``--pdf``, ``methodology.pdf``
(headless Chrome / Chromium). Opens no network.
"""

import argparse
import html
import json
import re
import shutil
import subprocess
from pathlib import Path

TITLE = "How the model works: data sources, methods and assumptions"
PDF_NAME = "methodology.pdf"

# -- sources ----------------------------------------------------------------------------
# key: (group, citation, url). Cited in the text as [[key]]; numbered by group, then by first use.

GROUPS = ("Models, scenario and tools", "Statistics and inventories", "Plans, policy and regulation",
          "Geodata", "Literature and studies")

SOURCES = {
    # models and tools
    "patex": (0, "Climact, <i>Pathways Explorer (PatEx)</i>, demand-side scenario model (AGPL). CAN Europe PAC 2.0 "
                 "scenario, EU27 run “S2-enhanced” (scenario files of 3 December 2026).", ""),
    "pypsaeur": (0, "PyPSA-Eur, open model of the European energy system, release v2026.09.0 "
                    "(Hörsch et al., <i>Energy Strategy Reviews</i> 22, 2018, 207–215; Neumann et al. for the sector-coupled "
                    "version).", "https://github.com/PyPSA/pypsa-eur"),
    "fork": (0, "IntSusEnergySystems, <i>PyPSA-Eur-CANEU</i>: public fork of PyPSA-Eur with the PatEx soft-link "
                "(documentation per sector in <code>docs/</code>).", "https://github.com/IntSusEnergySystems/PyPSA-Eur-CANEU"),
    "softlink": (0, "IntSusEnergySystems, <i>PatEx-PyPSA</i>: export of PatEx results to PyPSA-Eur input files "
                    "(Python package <code>patex_pypsa</code>).", "https://github.com/IntSusEnergySystems/PatEx-PyPSA"),
    "techdata": (0, "PyPSA, <i>technology-data</i> v0.15.0: costs, efficiencies and lifetimes per technology and year "
                    "(largely the Danish Energy Agency technology catalogues).", "https://github.com/PyPSA/technology-data"),
    "era5": (0, "Copernicus Climate Change Service, ERA5 hourly reanalysis (Hersbach et al., <i>QJRMS</i> 146, 2020), "
                "and EUMETSAT CM SAF, SARAH-3 surface solar radiation; weather year 2023, processed with atlite.", ""),
    "pypsawal": (0, "PyPSA-Wal, model of the Walloon energy system (University of Liège), soft-linked to TIMES-WAL: "
                    "onshore-wind land workflow, network-cost review, EV-charging inputs.", ""),
    # statistics
    "eurostat_bal": (1, "Eurostat, complete energy balances <code>nrg_bal_c</code> (editions of 2026).",
                     "https://ec.europa.eu/eurostat/databrowser/view/nrg_bal_c/default/table"),
    "eurostat_monthly": (1, "Eurostat, monthly energy statistics <code>nrg_cb_pem</code>, <code>nrg_cb_em</code>, "
                            "<code>nrg_cb_gasm</code>, <code>nrg_ti_gasm</code>/<code>nrg_te_gasm</code>, "
                            "<code>nrg_ti_oilm</code>/<code>nrg_te_oilm</code>; yearly trade by partner "
                            "<code>nrg_ti_*</code>/<code>nrg_te_*</code> (retrieved December 2026).", ""),
    "eurostat_shares": (1, "Eurostat, SHARES renewable energy statistics <code>nrg_ind_ren</code> (2025, provisional).", ""),
    "eurostat_ghg": (1, "Eurostat, greenhouse gas emissions by source sector <code>env_air_gge</code> (source EEA; "
                        "updated 2 June 2026).", ""),
    "eurostat_hdd": (1, "Eurostat, cooling and heating degree days <code>nrg_chdd_a</code> (last update 2026-05-08, "
                        "retrieved 2026-11-25); climate normal = mean 1991–2020.", ""),
    "eurostat_pop": (1, "Eurostat, population on 1 January <code>demo_pjan</code> and EUROPOP2023 baseline projections "
                        "<code>proj_23np</code> (retrieved 2026-11-25).", ""),
    "eurostat_hicp": (1, "Eurostat, HICP annual index <code>prc_hicp_aind</code>, euro area (price-year conversions to EUR2025).", ""),
    "eurostat_pc": (1, "Eurostat, electricity prices by consumption band <code>nrg_pc_205_v</code> (2023).", ""),
    "jrc_idees": (1, "European Commission JRC, <i>JRC-IDEES</i> integrated database of the European energy system: "
                     "release 2021 (archive 2023-v1) and JRC-IDEES 2023 (v2023-1.00), CC BY 4.0.",
                  "https://data.jrc.ec.europa.eu/collection/id-00399"),
    "unfccc": (1, "UNFCCC national greenhouse gas inventories (CRF tables), as compiled by the EEA; 1990 baseline "
                  "of the CO2 cap as in PyPSA-Eur (<code>build_co2_totals</code>).", ""),
    "dukes": (1, "UK DESNZ, <i>Digest of UK Energy Statistics (DUKES) 2026</i>, tables 1.1, 5.1.2 and 6.1 "
                 "(30 July 2026), Accredited Official Statistics.", ""),
    "bfe": (1, "Swiss Federal Office of Energy (BFE), <i>Schweizerische Gesamtenergiestatistik 2025</i> (10 July 2026).", ""),
    "ember": (1, "Ember (2026), <i>Yearly electricity data</i> (generation and capacity, CC BY 4.0).",
              "https://ember-energy.org/data/yearly-electricity-data/"),
    "irena": (1, "IRENA, IRENASTAT electricity statistics, 2026 H2 release (installed PV end 2022 and end 2025).", ""),
    "pris": (1, "IAEA, Power Reactor Information System (PRIS), accessed 2026-11-07; end dates from national laws, "
                "regulators and operators (one source per reactor in <code>data/nuclear_fleet.csv</code>).",
             "https://pris.iaea.org"),
    "batteries": (1, "SolarPower Europe, <i>EU Battery Storage Market Review 2025</i> (28 January 2026) and "
                     "<i>European Battery Market Outlook 2026–2030</i> (June 2026); national statistics (Marktstammdatenregister, "
                     "Terna Gaudì, RTE, Fingrid, Statistics Sweden, ARE, ILR, Swissolar, Modo Energy).", ""),
    "pv_stats": (1, "National PV statistics for the rooftop / ground split of today's fleet: MaStR via Fraunhofer ISE, "
                    "GSE, CBS, SEAI, DESNZ, IEA PVPS National Survey Reports and others (one source per country in the "
                    "fork's <code>docs/energy.md</code>).", ""),
    "scigrid": (1, "SciGRID_gas (IGGIELGN): gas storage (working gas volume) and pipeline entry points.", ""),
    "iea_ccus": (1, "IEA, <i>CCUS Projects Database</i> (CC BY 4.0), accessed 2026-11-09.",
                 "https://www.iea.org/data-and-statistics/data-product/ccus-projects-database"),
    "entsoe_tariffs": (1, "ENTSO-E, <i>Overview of Transmission Tariffs in Europe: Synthesis 2025</i>, chart 7.6.", ""),
    "cso_dc": (1, "CSO Ireland, <i>Data Centres Metered Electricity Consumption 2024</i> (June 2025).", ""),
    "gas_forecasts": (1, "Official national gas production forecasts: TNO annual review 2024 (NL), Transgaz development "
                         "plan 2024–2033 (RO), Snam/Terna scenarios 2024 (IT), Energistyrelsen resource assessment 2025 (DK), "
                         "FGSZ development plan 2025 (HU), Gas Networks Ireland development plan 2024 (IE).", ""),
    "oil_reserves": (1, "Official oil forecasts and reserves: Energistyrelsen <i>Ressourceopgørelse og prognose 2025</i> (DK), "
                        "NLOG/TNO annual report 2024 (NL), UNMIG databook 2026 (IT), BVEG (DE), PIG-PIB (PL), SZTFH (HU), "
                        "Ministry of Economy <i>Energija u Hrvatskoj 2024</i> (HR).", ""),
    "nsta": (1, "North Sea Transition Authority, <i>Projections of UK oil and gas production and expenditure</i> "
                "(October 2026); Norwegian Offshore Directorate, production forecast (norskpetroleum.no, 2026-10-07) and "
                "<i>Resource report 2026</i>.", ""),
    # plans and policy
    "tyndp26": (2, "ENTSO-E / ENTSOG, <i>TYNDP 2026 Scenarios</i> (draft, June 2026): National Trends+ installed "
                   "capacities for 2030; Energy Demand Dashboard (data centres).", ""),
    "tyndp24_scen": (2, "ENTSO-E / ENTSOG, <i>TYNDP 2024 Scenarios Report</i> (final, 28 January 2025): EU27 domestic "
                        "gas production, National Trends+.", ""),
    "tyndp24_grid": (2, "ENTSO-E, <i>TYNDP 2024</i>: transmission projects (cost-benefit export of 12 March 2025, via "
                        "Open-TYNDP) and system needs study (<i>Infrastructure Gaps Report</i>, April 2025).", ""),
    "tene": (2, "Member States' offshore renewable generation goals under the TEN-E Regulation (EU) 2022/869, Art. 14 "
                "(20 January 2023), as tabulated in ENTSO-E's TYNDP 2024 Offshore Network Development Plans; Norway: "
                "government goal of 30 GW by 2040.", ""),
    "farm_rules": (2, "National rules on ground-mounted PV on farmland (laws, decrees, planning guidance of 24 countries, "
                      "read 2026-11-12 and 2026-11-18; e.g. EEG §37 in Germany, loi APER in France), listed per country "
                      "in the fork's <code>data/ground_pv_potential.csv</code>.", ""),
    "onwind_rules": (2, "National and regional setback, forest, landscape and zoning rules for onshore wind (per "
                        "German Land, UK nation, Belgian region, else per country), applied with the PyPSA-Wal method "
                        "(potential version v13).", ""),
    "eed": (2, "Directive (EU) 2023/1791 on energy efficiency (EED), Article 4.", ""),
    "red": (2, "Renewable Energy Directive (EU) 2018/2001 as amended (Annex VII on heat pumps; Articles 3, 26 and 29 on "
               "biomass).", ""),
    "pinc": (2, "European Commission, <i>Nuclear Illustrative Programme</i> (PINC), SWD(2025) 160 final, 13 June 2025.", ""),
    "swd_2040": (2, "European Commission, 2040 climate target impact assessment, SWD(2024) 63, §6.2.1 and Annex 6 "
                    "(sustainable biomass).", ""),
    "com_dc": (2, "European Commission, COM(2026) 500, <i>Report on the energy efficiency of data centres in the EU</i> "
                  "(21 September 2026), based on IEA (2025) <i>Energy and AI</i>.", ""),
    "ofgem": (2, "Ofgem, <i>RIIO-3 Final Determinations</i> (December 2025), Finance Annex; other regulators' allowed "
                 "returns (CWaPE, CRU, BNetzA) as cross-checks.", ""),
    "nzia": (2, "Net-Zero Industry Act: EU objective of 50 Mt CO2 per year of injection capacity by 2030.", ""),
    "can_ccs": (2, "CAN Europe, position on carbon capture and storage: “CCS must not be used in the EU power sector”.",
                "https://caneurope.org/position-carbon-capture-storage"),
    # geodata
    "corine": (3, "Copernicus Land Monitoring Service, CORINE Land Cover 2018 (v18_5); Natura 2000 (release 2025-08-15).", ""),
    "wdpa": (3, "UNEP-WCMC and IUCN, World Database on Protected Areas (WDPA), November 2026.", "https://www.protectedplanet.net"),
    "hnv": (3, "European Environment Agency, High Nature Value farmland 2012 (100 m), November 2017.", ""),
    "gebco": (3, "GEBCO 2014 30″ terrain grid (slopes).", ""),
    "osm": (3, "OpenStreetMap contributors (power grid as processed by PyPSA-Eur, roads, military areas, buildings).", ""),
    "ghsl": (3, "European Commission JRC, Global Human Settlement Layer R2023A; official dwelling registers where "
                "available.", ""),
    "enspreso": (3, "European Commission JRC, ENSPRESO database (Ruiz et al., <i>Energy Strategy Reviews</i> 26, 2019; "
                    "JRC EUR 27575, 2015): wind potentials and biomass potentials per NUTS2, scenario “ENS_Med”.", ""),
    "jrc_rooftop": (3, "Kakoulaki et al., “Mapping Europe's rooftop photovoltaic potential with a building-level "
                       "database”, <i>Nature Energy</i> 11, 324–333 (2026), doi:10.1038/s41560-025-01947-x.", ""),
    "hotmaps": (3, "Pezzutto et al. (2019), Hotmaps project, <i>D2.3 Open Data Set for the EU28</i>: generic cooling "
                   "load profiles (Fraunhofer ISI, CC BY 4.0).", ""),
    # literature
    "gidden": (4, "Gidden et al. (2019), “Global emissions pathways under different socioeconomic scenarios for use in "
                  "CMIP6”, <i>Geoscientific Model Development</i> 12, 1443–1475, doi:10.5194/gmd-12-1443-2019.", ""),
    "vanvuuren": (4, "van Vuuren, Lucas and Hilderink (2007), “Downscaling drivers of global environmental change”, "
                     "<i>Global Environmental Change</i> 17, 114–130, doi:10.1016/j.gloenvcha.2006.04.004.", ""),
    "ehpa": (4, "European Heat Pump Association, <i>Market Report 2025</i>, executive summary, figure 3.", ""),
    "elia": (4, "Elia, <i>Adequacy and Flexibility Study for Belgium 2026–2036</i> (AdeqFlex 2025), scenario “Current "
                "commitments – High Flex”: EV charging behaviour and flexibility.", ""),
    "iea_nze": (4, "IEA, <i>Net Zero Roadmap</i>, 2023 update (26 September 2023), p. 94: international shipping fuels.", ""),
    "ipcc2006": (4, "IPCC (2006), <i>Guidelines for National Greenhouse Gas Inventories</i>, Volumes 2, 3 and 5.", ""),
    "copernicus_climate": (4, "Copernicus, <i>European State of the Climate 2025</i> and C3S climate indicators "
                              "(warming of Europe per decade).", ""),
    "eirgrid": (4, "EirGrid, <i>All-Island Resource Adequacy Assessment 2025–2034</i>, inputs and assumptions, table 6 "
                   "(flat data-centre load).", ""),
    "kamiya": (4, "Kamiya and Bertoldi (2024), <i>Energy Consumption in Data Centres and Broadband Communication Networks "
                  "in the EU</i>, JRC135926, doi:10.2760/706491.", ""),
    "nea": (4, "OECD NEA / IEA, <i>Projected Costs of Generating Electricity 2020</i>, §8.2.2 and table 8.1 (long-term "
               "operation of reactors).", ""),
    "courcomptes": (4, "Cour des comptes, <i>Rapport public annuel 2023</i> (EPR2 design life) and <i>La filière EPR</i> "
                       "(January 2025).", ""),
    "tong": (4, "Tong et al. (2019), “Committed emissions from existing energy infrastructure jeopardize 1.5 °C climate "
                "target”, <i>Nature</i> 572, 373–377 (average closure age of gas units).", ""),
    "trondle": (4, "Tröndle et al. (2019), technical-social potential of renewables in Europe, Zenodo 3533038 "
                   "(brownfield share and density for ground PV).", ""),
    "uba": (4, "German Environment Agency (UBA): land use of new ground-mounted PV plants (1 ha per MW).", ""),
    "multiconsult": (4, "Multiconsult (2023) for the Norwegian solar cluster and NHO Elektro, rooftop PV potential, as "
                        "reported by NVE (2024).", ""),
    "dea_biogas": (4, "Danish Energy Agency, <i>Technology Data – Renewable fuels</i>, data sheets v0015: “81 Biogas, "
                      "basic plant, small” and “91 Upgrading biogas, small”.", ""),
    "hampp": (4, "Hampp, Düren and Brown (2023), “Import options for chemical energy carriers from renewable sources to "
                 "Germany”, <i>PLOS ONE</i> 18(2), e0281380; designs on Zenodo 7293102.", ""),
    "hatton": (4, "Hatton, Staffell, Jansen, Oluleye and Hawkes (2025), “Historical and future projected costs of capital "
                  "for ten energy technologies across 176 countries”, <i>Scientific Data</i> 12, 1912.", ""),
}

# -- small helpers ----------------------------------------------------------------------

_used = []          # source keys in order of first use
_assumptions = []   # (section id, section title, card id, card title, text, why)


def cite(text):
    """[[a,b]] -> placeholders, numbered at the end."""
    def sub(m):
        keys = [k.strip() for k in m.group(1).split(",")]
        for k in keys:
            if k not in SOURCES:
                raise KeyError(f"unknown source {k}")
            if k not in _used:
                _used.append(k)
        return "\x00" + ",".join(keys) + "\x00"
    return re.sub(r"\[\[([^\]]+)\]\]", sub, text)


def number_sources(page):
    order = sorted(_used, key=lambda k: (SOURCES[k][0], _used.index(k)))
    num = {k: i + 1 for i, k in enumerate(order)}

    def sub(m):
        ns = sorted(num[k] for k in m.group(1).split(","))
        links = ",".join(f'<a href="#src-{n}">{n}</a>' for n in ns)
        return f'<sup class=ref>[{links}]</sup>'
    page = re.sub("\x00([^\x00]+)\x00", sub, page)
    return page, order, num


BADGES = {
    "patex": ("PatEx scenario", "b-patex"),
    "data": ("Official / literature data", "b-data"),
    "opt": ("Optimised by PyPSA-Eur", "b-opt"),
    "pypsa": ("PyPSA-Eur method", "b-pypsa"),
    "rule": ("Scenario choice", "b-rule"),
}


def badges(keys):
    return "".join(f'<span class="badge {BADGES[k][1]}">{BADGES[k][0]}</span>' for k in keys)


class Section:
    def __init__(self, sid, eyebrow, title, lead=""):
        self.sid, self.eyebrow, self.title, self.lead = sid, eyebrow, title, cite(lead)
        self.parts = []

    def add(self, part):
        self.parts.append(part)
        return self

    def card(self, cid, title, setby, what, sources=(), method=(), assumptions=(), limits=(), extra=""):
        """One topic: what, sources, method, assumptions (text, why), limits."""
        src = "".join(f"<li>{cite(s)}</li>" for s in sources)
        meth = "".join(f"<li>{cite(s)}</li>" for s in method)
        ass = ""
        for text, why in assumptions:
            _assumptions.append((self.sid, self.eyebrow, cid, title, cite(text), cite(why)))
            n = len(_assumptions)
            ass += (f'<li id="A{n}"><span class=aid>A{n}</span><div><b>{cite(text)}</b>'
                    f'{f"<span class=why>Why: {cite(why)}</span>" if why else ""}</div></li>')
        lim = "".join(f"<li>{cite(s)}</li>" for s in limits)
        body = f'<p class=what>{cite(what)}</p>{cite(extra)}<div class=grid>'
        if src:
            body += f'<div class="box src"><h4>Data and sources</h4><ul>{src}</ul></div>'
        if meth:
            body += f'<div class="box meth"><h4>Method</h4><ol>{meth}</ol></div>'
        body += "</div>"
        if ass:
            body += f'<div class="box ass"><h4>Key assumptions</h4><ul class=alist>{ass}</ul></div>'
        if lim:
            body += f'<div class="box lim"><h4>Limits</h4><ul>{lim}</ul></div>'
        self.parts.append(f'<article class=card id="{cid}"><header><h3>{title}</h3>'
                          f'<div class=badges>{badges(setby)}</div></header>{body}</article>')
        return self

    def render(self):
        lead = f"<p class=lead>{self.lead}</p>" if self.lead else ""
        cards = [p for p in self.parts if p.startswith("<article")]
        toc = ""
        if len(cards) > 1:
            items = re.findall(r'<article class=card id="([^"]+)"><header><h3>(.*?)</h3>', "".join(cards))
            toc = "<p class=toc>" + " · ".join(f'<a href="#{i}">{t}</a>' for i, t in items) + "</p>"
        return (f'<section id="{self.sid}"><p class=eyebrow>{self.eyebrow}</p><h2>{self.title}</h2>{lead}{toc}'
                f'{"".join(self.parts)}</section>')


# -- run settings -------------------------------------------------------------------------

def run_settings(results):
    """Settings of the run from the configuration stored in its last solved network."""
    import netCDF4
    nets = sorted((results / "networks").glob("solved_*.nc"))
    nets = [p for p in nets if re.fullmatch(r"solved_\d{4}\.nc", p.name)]
    d = netCDF4.Dataset(nets[-1])
    m = json.loads(d.getncattr("meta"))
    nodes = sum(1 for c in d.variables["buses_carrier"][:] if c == "AC")
    steps = len(d.variables["snapshots"][:])
    d.close()
    m["_nodes"], m["_steps"] = nodes, steps
    return m


def co2_chart(caps):
    """Bars of the CO2 cap, % of 1990."""
    items = [("1990", 100.0)] + [(str(h), 100 * v) for h, v in caps]
    w, h, bw, gap, top = 420, 190, 62, 38, 24
    bars = ""
    for i, (lab, v) in enumerate(items):
        x = 40 + i * (bw + gap)
        bh = (h - top - 30) * v / 100
        y = h - 30 - bh
        col = "#9aa5a3" if lab == "1990" else "#007a5e"
        bars += (f'<rect x="{x}" y="{y:.1f}" width="{bw}" height="{bh:.1f}" fill="{col}" rx="2"/>'
                 f'<text x="{x + bw / 2}" y="{y - 6:.1f}" text-anchor="middle" class="v">{v:.0f} %</text>'
                 f'<text x="{x + bw / 2}" y="{h - 10}" text-anchor="middle" class="l">{lab}</text>')
    return (f'<svg class=co2 viewBox="0 0 {w} {h}" role="img" aria-label="CO2 cap as a share of 1990 emissions">'
            f'<line x1="30" y1="{h - 30}" x2="{w - 10}" y2="{h - 30}" stroke="#bbb"/>{bars}</svg>')


# -- page -----------------------------------------------------------------------------------

def build(root, run, pdf):
    results = root / "results" / run
    m = run_settings(results)
    horizons = [int(h) for h in m["planning_horizons"]]
    caps = [(h, float(m["co2_budget"]["upper"][str(h)])) for h in horizons]
    shift = m["patex"]["temperature_shift"]
    shift_txt = ", ".join(f"+{shift[str(h)]} °C in {h}" for h in horizons if str(h) in shift)
    countries = m["countries"]
    fallback = [c for c in countries if c in m["patex"]["fallback_countries"]]
    patex_c = [c for c in countries if c not in fallback]
    weather = m["snapshots"]["start"][:4]
    res = m["clustering"]["temporal"]["averaging"]
    disc = 100 * float(m["costs"]["fill_values"]["discount rate"])
    disc_net = 100 * float(m["network_costs"]["discount_rate"])
    version = m.get("version", "")
    hz = ", ".join(map(str, horizons))
    cap_txt = ", ".join(f"−{100 - 100 * v:.0f} % in {h}" for h, v in caps)

    S = []

    # 1. overview ------------------------------------------------------------------------
    ov = Section("overview", "Overview", "Two models, one rule: PatEx sets what is needed, PyPSA-Eur decides how "
                 "it is supplied",
                 "The scenario joins two models. <b>PatEx</b>, Climact's demand model [[patex]], describes how much energy "
                 "each sector of each country needs in the PAC 2.0 scenario. <b>PyPSA-Eur</b> [[pypsaeur]], an open model "
                 "of the European energy system, finds the cheapest way to supply that energy, hour by hour, under the "
                 "climate target: power plants, storage, grids, fuels, imports and carbon capture. The link runs one way, "
                 "through files that anyone can inspect [[softlink,fork]].")
    ov.add("""<div class=flow>
<div class="step s-patex"><b>1. PatEx scenario</b><span>EU27 demand per sector, energy carrier and year (Climact)</span></div>
<div class=arrow>→</div>
<div class="step s-patex"><b>2. Downscaling</b><span>EU totals split over 25 countries by population, climate and each country's starting point</span></div>
<div class=arrow>→</div>
<div class="step s-link"><b>3. Coupling files</b><span>yearly totals per country, carrier and horizon; checked, nothing dropped silently</span></div>
<div class=arrow>→</div>
<div class="step s-opt"><b>4. PyPSA-Eur</b><span>%s nodes, every %s of a year; capacities and operation optimised</span></div>
<div class=arrow>→</div>
<div class="step s-out"><b>5. Results</b><span>key results page, full report, this documentation</span></div>
</div>""" % (m["_nodes"], res.replace("h", " hours")))
    ov.add(f"""<div class=tiles>
<div><b>{len(countries)}</b><span>countries: {len(patex_c)} EU with PatEx data, plus {", ".join(fallback)}</span></div>
<div><b>{m["_nodes"]}</b><span>nodes, one per bidding zone</span></div>
<div><b>{m["_steps"]:,}</b><span>time steps per year ({res}), weather of {weather}</span></div>
<div><b>{len(horizons)}</b><span>investment years: {hz}, solved in sequence</span></div>
<div><b>−{100 - 100 * caps[-1][1]:.0f} %</b><span>CO2 in {caps[-1][0]} against 1990</span></div>
</div>""")
    ov.add(f"""<div class=cols3>
<div class="who w-patex"><h4>PatEx scenario sets</h4><ul>
<li>final energy demand per country, sector, energy carrier and year (buildings, transport, industry, agriculture)</li>
<li>the share of district heating and its losses</li><li>the number of electric cars</li>
<li>process emissions of industry and the CO2 content of fossil fuels</li>
<li>the EU total of CO2 that can be stored underground</li></ul></div>
<div class="who w-data"><h4>Official data and literature set</h4><ul>
<li>hourly profiles from the weather of {weather} and measured load</li>
<li>wind and solar limits: national 2030 plans, then land and sea potentials</li>
<li>today's power plants, reactors and batteries, with official closure dates</li>
<li>cross-border grid: planned projects and ENTSO-E's system needs</li>
<li>fossil production forecasts, import prices of green fuels, technology costs</li></ul></div>
<div class="who w-opt"><h4>PyPSA-Eur optimises</h4><ul>
<li>new capacity of every technology and where it goes</li>
<li>operation of every plant, storage and grid, every {res.replace("h", " hours")}</li>
<li>which fuel serves each demand: fossil, bio, synthetic or imported</li>
<li>heating technologies, within the limits on heat pumps</li>
<li>carbon capture, transport and storage; trade between countries</li></ul></div>
</div>""")
    ov.add("""<figure class=wide><figcaption>What comes from where</figcaption><div class=scroll><table class=matrix>
<thead><tr><th>Item</th><th class=h-patex>PatEx scenario</th><th class=h-data>Official / literature data</th><th class=h-opt>PyPSA-Eur optimisation</th></tr></thead><tbody>
<tr><th>Energy demand of buildings, transport, industry, agriculture</th><td>yearly totals per country and carrier</td><td>hourly shape (weather, traffic, measured load)</td><td>—</td></tr>
<tr><th>Heating technologies</th><td>useful heat, district heating share</td><td>heat-pump growth from market data (Eurostat, EHPA)</td><td>mix of heat pumps, boilers, district heat, storage</td></tr>
<tr><th>Electric cars</th><td>fleet and electricity use</td><td>share that charges flexibly (Elia)</td><td>timing of flexible charging</td></tr>
<tr><th>Data centres, cooling</th><td>cooling demand</td><td>data centres (Commission, TYNDP); cooling profiles (Hotmaps)</td><td>—</td></tr>
<tr><th>Wind and solar power</th><td>—</td><td>2030: national plans; later: land and sea limits</td><td>how much and where, below the limits</td></tr>
<tr><th>Nuclear power</th><td>—</td><td>existing and under construction, official end dates, one extension</td><td>operation (above a must-run level)</td></tr>
<tr><th>Gas, coal and oil plants</th><td>—</td><td>today's fleet, closure age</td><td>new plants and operation</td></tr>
<tr><th>Grids between countries</th><td>—</td><td>planned projects; caps from ENTSO-E's needs</td><td>expansion below the caps</td></tr>
<tr><th>Fossil fuels</th><td>CO2 per MWh</td><td>domestic production caps (official forecasts)</td><td>use, under the CO2 cap; imports not capped</td></tr>
<tr><th>Hydrogen, ammonia, methanol</th><td>methanol and synthetic-fuel import caps</td><td>world-market import prices</td><td>production at home or import</td></tr>
<tr><th>Bioenergy</th><td>—</td><td>sustainable potentials (JRC ENSPRESO); no imports</td><td>use of each resource</td></tr>
<tr><th>CO2 capture and storage</th><td>EU total stored, process emissions</td><td>storage sites per country (IEA)</td><td>where CO2 is captured, used or stored</td></tr>
</tbody></table></div></figure>""")
    ov.add("""<div class=legend><b>How to read the cards below.</b> Each topic has the same layout: what it is, the
<span class=k-src>data and sources</span>, the <span class=k-meth>method</span>, the <span class=k-ass>key assumptions</span>
(numbered, with their reason, and collected in the <a href="#register">assumption register</a>) and its
<span class=k-lim>limits</span>. Coloured labels say who sets the topic: """ + badges(["patex", "data", "opt", "pypsa", "rule"]) +
           """. Numbers in brackets point to the <a href="#sources">list of sources</a>.</div>""")
    S.append(ov)

    # 2. set-up ------------------------------------------------------------------------------
    st = Section("setup", "Scenario and model set-up", "Settings of the run",
                 "Every value on this page is read from the configuration stored in the solved model, so it describes "
                 "exactly the run shown in the key results.")
    st.add(f"""<div class=setup><div class=scroll><table class=settings><tbody>
<tr><th>Demand scenario</th><td>Climact's PatEx run “S2-enhanced” for the EU27, split over {len(patex_c)} countries (see <a href="#countries">From the EU to countries</a>)</td></tr>
<tr><th>Supply model</th><td>PyPSA-Eur {html.escape(version)} with the PatEx soft-link (public fork)</td></tr>
<tr><th>Countries</th><td>{" ".join(countries)}. Cyprus and Malta are not modelled; their demand is spread over the other EU countries</td></tr>
<tr><th>Space</th><td>{m["_nodes"]} nodes: one per bidding zone (several in Norway, Sweden, Denmark and Italy), plus some islands</td></tr>
<tr><th>Time</th><td>{m["_steps"]:,} steps of {res} over the weather year {weather}</td></tr>
<tr><th>Climate</th><td>{weather} temperatures shifted by the warming trend: {shift_txt}</td></tr>
<tr><th>Investment years</th><td>{hz}; myopic foresight: each year is optimised in turn and keeps what earlier years built</td></tr>
<tr><th>CO2 cap</th><td>{cap_txt} against 1990 (CO2 only)</td></tr>
<tr><th>Costs</th><td>technology-data v0.15.0 for each investment year; cost of capital {disc:.0f} % real, {disc_net:.0f} % for regulated networks</td></tr>
<tr><th>Not allowed</th><td>direct air capture; carbon capture on gas power plants; new nuclear reactors; bioenergy imports</td></tr>
<tr><th>Operation</th><td>linearised unit commitment; transmission losses; no load shedding</td></tr>
</tbody></table></div><figure class=co2fig><figcaption>CO2 cap, % of 1990 emissions</figcaption>{co2_chart(caps)}</figure></div>""")
    st.card("time-space", "Space, time and weather", ["pypsa", "data"],
            f"The model is solved for one full year at each investment year, with the weather of {weather}, in steps of "
            f"{res}. Each bidding zone is one node: flows inside a zone are not modelled.",
            sources=[f"Weather: ERA5 reanalysis and SARAH-3 solar radiation for {weather} [[era5]].",
                     "Warming trend of 0.4 °C per decade for north-western Europe [[copernicus_climate]].",
                     "Grid, power plants, renewable sites and load profiles as processed by PyPSA-Eur [[pypsaeur,osm]]."],
            method=["Wind, solar and hydro output, heat demand and heat-pump efficiency are computed from the weather year.",
                    f"Temperatures are shifted per investment year ({shift_txt}) for heat demand, cooling, heat-pump "
                    "efficiency and district-heating temperatures; wind and solar keep the weather year, so their link "
                    "with temperature is kept.",
                    "Yearly energy totals do not change with the shift: only their shape does.",
                    f"Hours are averaged to {res} steps; storage and flexible demand are optimised over the whole year."],
            assumptions=[(f"{weather} is used as one realisation of today's climate, not corrected to an average year.",
                          "it is recent, with recent measured load, and is shifted forward for the warming of each horizon."),
                         ("One node per bidding zone.", "this matches how electricity markets clear and keeps the "
                          "model solvable for 28 countries; it is optimistic on grid bottlenecks inside zones."),
                         ("Myopic foresight across investment years, perfect foresight within each year.",
                          "investors do not know later targets; within a year the model knows the weather, so it "
                          "uses storage slightly better than real operators.")],
            limits=["Other weather years (e.g. cold or windless years) are run as separate sensitivities.",
                    "A uniform temperature shift slightly understates the growth of summer peaks."])
    st.card("costs", "Costs and cost of capital", ["pypsa", "data", "rule"],
            "All technologies are costed with the same open cost database, taken at each investment year. The total "
            "annual system cost is what the model minimises.",
            sources=["Costs, efficiencies and lifetimes: technology-data v0.15.0 [[techdata]].",
                     "Regulated network returns: Ofgem RIIO-3 and other regulators [[ofgem]].",
                     "Price-year conversions with the euro-area HICP [[eurostat_hicp]]."],
            method=["Each investment is turned into a yearly cost (annuity) over its lifetime.",
                    f"Cost of capital: {disc:.0f} % real for power plants, storage and conversion; {disc_net:.0f} % real "
                    "for regulated networks (distribution, transmission, offshore connections, gas, hydrogen and CO2 "
                    "pipelines).",
                    "Distribution grid at 620 EUR per kW of low-voltage peak, plus 120 EUR per kWp of rooftop PV for "
                    "local grid reinforcement (calibrated on Walloon grid operators' plans [[pypsawal]])."],
            assumptions=[(f"{disc_net:.0f} % real for networks.", "they are regulated monopolies, financed at the "
                          "regulated return (RIIO-3: 4.5–4.7 % real for transmission; other European regulators in the same "
                          "range), not at a merchant rate."),
                         ("Rooftop PV pays a grid hosting cost.", "with one low-voltage bus per node, rooftop PV would "
                          "never congest the modelled grid, while grid operators do reinforce feeders for it.")],
            limits=["The existing grid is charged at full annuity in the model; the costs page of the full report "
                    "shows it at today's tariff cost instead (see <a href=\"#reporting\">Reporting</a>)."])
    S.append(st)

    # 3. countries ----------------------------------------------------------------------------
    co = Section("countries", "From the EU to countries", "Splitting the EU scenario over countries",
                 "The PAC 2.0 scenario was delivered as one EU27 region. It is split over the countries before it enters "
                 "PyPSA-Eur, with a method that is standard for regional scenarios [[gidden,vanvuuren]].")
    co.card("downscaling", "Downscaling the EU scenario", ["patex", "data", "rule"],
            "Each country starts from its own observed energy use (2021, the last observed year of PatEx) and moves "
            "with the EU scenario. Countries add up exactly to the EU total in every category and year.",
            extra="""<div class=flow><div class="step s-patex"><b>EU totals</b><span>per sector, carrier, year</span></div>
<div class=arrow>→</div><div class="step s-data"><b>Drivers</b><span>population; population × normal heating degree days</span></div>
<div class=arrow>→</div><div class="step s-rule"><b>Convergence</b><span>half of the gap to EU intensity closed by 2050</span></div>
<div class=arrow>→</div><div class="step s-rule"><b>Fuel shares</b><span>catch-up on electrification</span></div>
<div class=arrow>→</div><div class="step s-link"><b>Balancing</b><span>every fuel sums to the EU; no country steps back</span></div></div>""",
            sources=["EU27 scenario: PatEx [[patex]]; 2021 country data from a country-level PatEx run (observed year only).",
                     "Heating degree days [[eurostat_hdd]] and population, past and projected [[eurostat_pop]].",
                     "Maximum district-heating share per country from PyPSA-Eur's own data [[pypsaeur]]."],
            method=["<b>Sector totals:</b> energy per person (or per person and degree day for space heating) relative "
                    "to the EU average closes half of its gap by 2050, linearly; population projections drive the rest.",
                    "<b>Fixed shares:</b> industry, ammonia, international aviation and shipping, agriculture and fossil "
                    "production keep each country's 2021 share.",
                    "<b>Fuel shares:</b> where the EU raises a share (e.g. electricity), each country closes its gap to "
                    "100 % at the EU's relative pace; where the EU lowers a share (fossil fuels), it falls in proportion.",
                    "<b>Balancing:</b> iterative proportional fitting so that every fuel and every country adds up.",
                    "<b>Heat:</b> split on useful heat (what buildings need), with district heating shared within each "
                    "country's maximum.",
                    "<b>No step back:</b> no country's share of collective transport, electrified uses or district "
                    "heating falls while the EU's rises."],
            assumptions=[("Partial convergence: half of each country's gap to the EU-average energy intensity closes "
                          "by 2050.", "a scenario choice for lagging countries catching up, not a calibration: a back-test against "
                          "country-level PatEx runs matched better without convergence."),
                         ("Industry, bunkers, agriculture and fossil production keep today's country shares.",
                          "their location is structure (plants, ports, fields), not a lag to close."),
                         ("No country regresses on transition indicators while the EU progresses.",
                          "a country ahead (e.g. in rail or district heating) should not be pulled back by an average."),
                         ("Cyprus and Malta, not modelled, have their demand spread over the other countries.",
                          "the EU totals of the scenario are kept whole.")],
            limits=["The split is a projection of the EU scenario, not a national scenario of each country.",
                    "Alternative splits (shares of Climact's country runs, fitted country levers) were tested but are "
                    "not used here."])
    co.card("fallback", "Norway, Great Britain and Switzerland", ["data", "patex", "rule"],
            "PatEx has no data for these three countries. They keep their own starting point and follow the EU's "
            "relative trend from PatEx, so that they decarbonise at the scenario's pace.",
            sources=["Base year: PyPSA-Eur energy totals (Eurostat, JRC-IDEES) [[pypsaeur,jrc_idees]]; Great Britain "
                     "scaled to DUKES [[dukes]].",
                     "Industry and waste: Eurostat balances [[eurostat_bal]]; process and other emissions: UNFCCC "
                     "inventories [[unfccc]]."],
            method=["Each sector total = the country's base value × the EU's relative change in the scenario.",
                    "Rising fuel shares follow the same catch-up rule as EU countries; falling shares fall in proportion.",
                    "Industry is placed relative to the EU in one source (Eurostat) and carried to PatEx definitions."],
            assumptions=[("Non-EU countries follow the EU scenario's relative trend.", "each keeps its own "
                          "structure (gas heating in Britain, electric heating and aluminium in Norway) while moving "
                          "at the PAC 2.0 pace.")],
            limits=["Switzerland's industry keeps PyPSA-Eur's values (no Eurostat industry data).",
                    "Norway's aluminium and ferro-alloy process emissions are understated."])
    S.append(co)

    # 4. demand ------------------------------------------------------------------------------------
    de = Section("demand", "Energy demand", "How the scenario's demand enters the supply model",
                 "For every country, the scenario's yearly energy use replaces PyPSA-Eur's own figures. PyPSA-Eur keeps "
                 "how each country's total is spread over its nodes and over the hours. A check after each run compares "
                 "every load with the coupling files (expected ratio: 1).")
    de.card("buildings", "Buildings: heating, hot water and cooking", ["patex", "data", "opt"],
            "PatEx gives final energy for space heating, hot water and cooking in homes and services, and the share of "
            "district heating. The model must deliver the scenario's <i>useful heat</i>; it chooses the heating "
            "technologies within limits on heat pumps.",
            sources=["Final energy, efficiencies, district heating share and losses: PatEx [[patex]].",
                     "Heat-pump market trend: ambient heat in Eurostat balances 2024 [[eurostat_bal]], EU heat-pump "
                     "stock growth [[ehpa]], heat-pump accounting rule [[red]].",
                     "Today's heating equipment by country: JRC-IDEES 2023 [[jrc_idees]].",
                     "Heat demand profiles from the weather year [[pypsaeur,era5]]."],
            method=["Useful heat is rebuilt from PatEx's final energy with PatEx's boiler and heat-pump efficiencies; "
                    "PyPSA-Eur's own renovation assumption is switched off.",
                    "Heat goes to rural, urban and district-heating buses, shaped by the weather year.",
                    "District heating takes the scenario's share, spread like urban population; its losses are a "
                    "separate load at the scenario's rate.",
                    "<b>Heat-pump limit:</b> the share of decentral heat from heat pumps may grow at most along a market "
                    "trend: a logistic curve starting from each country's 2024 share, at the EU's observed growth rate.",
                    "Each heat pump follows its building's load (output ≤ capacity × load / peak load).",
                    "Electric resistance heating stays at most at today's level.",
                    "Today's heating stock is installed in the first year: 1.65 × peak demand, split by the 2023 mix.",
                    "Cooking with fuels is its own load per fuel, with its CO2."],
            assumptions=[("Heat pumps cannot grow faster than the observed market trend.",
                          "a linear model sees no running advantage in existing boilers and would switch whole nodes to "
                          "heat pumps at once; the cap ties deployment to what markets have shown."),
                         ("One EU growth rate for every country; seasonal performance factor 3.0.",
                          "national rates would project short subsidy cycles (e.g. Italy's Superbonus, the 2024 sales "
                          "drops in Germany and Czechia) sixteen years ahead."),
                         ("Heat demand is the scenario's useful heat.", "PyPSA-Eur's fixed present-day efficiencies "
                          "would understate heat demand more and more over time.")],
            limits=["Countries with under-reported heat-pump statistics (Latvia, Croatia, Luxembourg, Hungary) start "
                    "from a floor (lower quartile of the others).",
                    "Heat-pump efficiency varies hour by hour in the model, but is annual in PatEx."])
    de.card("electricity", "Electricity for appliances, cooling and data centres", ["patex", "data"],
            "The scenario's electricity for appliances, lighting and electric cooking keeps the hourly shape of the "
            "load measured in the weather year. Cooling and data centres, which grow much faster, are loads of their "
            "own.",
            sources=["Measured hourly load of the weather year (ENTSO-E), as processed by PyPSA-Eur [[pypsaeur]]; "
                     "Great Britain scaled to DUKES “electricity available” [[dukes]].",
                     "Cooling profiles: Hotmaps [[hotmaps]]; today's cooling: JRC-IDEES 2023 [[jrc_idees]].",
                     "Data centres: today's use per country [[kamiya,cso_dc]]; EU total 2024 and 2030 [[com_dc]]; growth "
                     "after 2030 and country shares [[tyndp26]]; flat load [[eirgrid]]."],
            method=["Take out of the measured load what the model represents itself: today's electric heating, "
                    "industry, cooling and data centres.",
                    "Scale the rest so its yearly sum equals the scenario's (shape kept; negative hours set to zero).",
                    "Add the scenario's cooling with temperature-driven profiles (daily degree days above 18 °C).",
                    "Add data centres as a flat load: EU total from the Commission to 2030 (based on the IEA), then "
                    "TYNDP growth; no country below today's level."],
            assumptions=[("Data-centre demand follows the Commission and IEA, not the TYNDP level.",
                          "the TYNDP 2026 draft is about twice as high in 2030 and has country inconsistencies; it is "
                          "used only for growth after 2030 and country shares."),
                         ("Great Britain's load is rescaled to DUKES.",
                          "the grid operator's “National Demand” excludes embedded solar and wind and falls twice as "
                          "fast as real demand.")],
            limits=["No demand response from appliances, cooling or data centres.",
                    "Data centres are spread like the load, although they cluster around a few cities."])
    de.card("transport", "Transport", ["patex", "data", "opt"],
            "PatEx gives energy per mode and fuel and the number of electric cars. Each fuel becomes a load of its own; "
            "only the timing of part of electric-car charging is left to the model.",
            sources=["Energy by mode and fuel, bunkers, electric car fleet: PatEx [[patex]].",
                     "Charging behaviour and the share of cars that charge flexibly: Elia AdeqFlex 2025 [[elia]].",
                     "International shipping fuel mix: IEA Net Zero Roadmap 2023 [[iea_nze]].",
                     "Traffic profiles and port locations: PyPSA-Eur [[pypsaeur]]."],
            method=["Road and rail: one load per fuel (electricity, hydrogen, gas, liquid fuels) at the scenario's energy, "
                    "with PyPSA-Eur's traffic profiles.",
                    "Electric cars: only the share that charges under system control is flexible (13 % in 2030, 27 % in "
                    "2035, 36 % in 2040); it must be 80 % charged at 7:00. The rest charges as plugged in or by "
                    "tariff, following Elia's daily curves. No vehicle-to-grid.",
                    "Aviation: kerosene, fossil, bio or synthetic as chosen by the model.",
                    "International shipping: the scenario's energy, with the IEA's fuel split (ammonia, gas, methanol, "
                    "oil)."],
            assumptions=[("Loads follow the scenario's energy per fuel, not distance driven.",
                          "PyPSA-Eur's distance method would count the efficiency gain of electric cars twice."),
                         ("Only Elia's “market” share of electric cars is flexible, and there is no vehicle-to-grid.",
                          "PyPSA-Eur's default (half the fleet flexible, with vehicle-to-grid) overstates flexibility."),
                         ("Belgian charging data apply to every country.", "no harmonised source per country exists; "
                          "the flexible share is a policy assumption in any case."),
                         ("Shipping uses the IEA's fuel mix.", "PatEx has no ammonia or gas ships; only the split "
                          "changes, not the energy.")],
            limits=["Elia's data end in 2036 and are extrapolated beyond.",
                    "Countries with mostly flats (no private charger) are probably somewhat too flexible."])
    de.card("industry", "Industry", ["patex", "opt"],
            "PatEx gives industrial energy per country and carrier, process emissions and ammonia production. PyPSA-Eur "
            "places it on nodes like today's industrial sites and decides how fuels, hydrogen and ammonia are made.",
            sources=["Energy by carrier, feedstock, process emissions, ammonia production: PatEx [[patex]].",
                     "Location of industry: PyPSA-Eur's industrial site database [[pypsaeur]].",
                     "Emission accounting: IPCC 2006 guidelines [[ipcc2006]]."],
            method=["Each carrier (electricity, gas, hydrogen, biomass, coal, heat, naphtha, burnt oil) is a flat load "
                    "per node.",
                    "Feedstock gas and naphtha are not burnt: their carbon is in process emissions or stays in products.",
                    "Process emissions can be captured (cement, lime and other point sources).",
                    "Ammonia is a demand; the model chooses the route (electrolysis, gas with or without capture, imports).",
                    "Waste burnt for energy must be burnt within the year in waste plants, with its fossil CO2."],
            assumptions=[("Only carrier totals pass, not materials.", "this avoids mapping PatEx's materials onto "
                          "PyPSA-Eur's sub-sectors; site data only set the location."),
                         ("Industrial demand is flat over the year.", "PyPSA-Eur's default; no demand response "
                          "in factories is represented.")],
            limits=["Hydrogen produced as a by-product of chlorine is left out (small).",
                    "Electricity for industry cannot shift in time."])
    de.card("agriculture", "Agriculture", ["patex", "data"],
            "PatEx gives agricultural energy by carrier only. It is split into electricity, heat and machinery with "
            "each country's shares from JRC-IDEES.",
            sources=["Energy by carrier: PatEx [[patex]].", "Split into uses: JRC-IDEES 2021 [[jrc_idees]]."],
            method=["Split each carrier into uses with the country's shares (EU shares where missing).",
                    "Add an electricity load, a heat load (any heating technology) and an oil load for machinery.",
                    "PyPSA-Eur's own electrification of machinery is switched off, so electric machinery comes only "
                    "from the scenario."],
            assumptions=[("Use shares stay at their 2021 values.", "the scenario changes agriculture's fuel mix "
                          "little apart from switching fossil to bio fuels.")],
            limits=["Farm bioenergy is low in the scenario's base year; agricultural heat is below JRC-IDEES."])
    S.append(de)

    # 5. supply ------------------------------------------------------------------------------------
    su = Section("supply", "Energy supply", "What the model may build and use",
                 "Supply is optimised by PyPSA-Eur. The limits below keep it within what is planned, legal and physically "
                 "available. They are ceilings: the model may build less.")
    su.add("""<figure class=wide><figcaption>Limits on wind and solar power</figcaption><div class=scroll><table class=matrix>
<thead><tr><th>Technology</th><th>2030</th><th>After 2030</th></tr></thead><tbody>
<tr><th>Offshore wind</th><td rowspan=3>planned capacity in national plans (TYNDP 2026 National Trends+)</td><td>Member States' offshore goals for 2050 (TEN-E)</td></tr>
<tr><th>Onshore wind</th><td>land available under each country's setback, nature and zoning rules</td></tr>
<tr><th>Ground-mounted PV</th><td>share of farmland allowed by national rules (0.5–2 %), plus brownfield land</td></tr>
<tr><th>Rooftop PV</th><td>same as ground PV (one solar cap)</td><td>half of the technical rooftop potential (JRC 2026)</td></tr>
</tbody></table></div></figure>""")
    su.card("wind-solar", "Wind and solar power", ["data", "opt", "rule"],
            "Each country has a cap per technology, counting existing and new capacity. Within the cap, the model picks "
            "the best sites of each node (four resource classes per technology).",
            sources=["2030: National Trends+ of the TYNDP 2026 [[tyndp26]]; IRENA trend where it has no value [[irena]].",
                     "Offshore: TEN-E goals [[tene]]; sites: PyPSA-Eur [[pypsaeur]].",
                     "Onshore: land eligibility under national rules [[onwind_rules,corine,wdpa,ghsl,osm]], method of "
                     "PyPSA-Wal [[pypsawal]]; JRC ENSPRESO where needed [[enspreso]].",
                     "Ground PV: CORINE, Natura 2000, protected areas, high-nature-value farmland, slopes "
                     "[[corine,wdpa,hnv,gebco]]; national farmland rules [[farm_rules]]; densities [[uba,trondle]].",
                     "Rooftop PV: JRC building-level potential [[jrc_rooftop]]; Norway [[multiconsult]]; today's "
                     "rooftop/ground split [[pv_stats]]."],
            method=["2030 caps = planned capacity; after 2030 = potential (table above).",
                    "Offshore: all resource classes of a country are scaled together to reach its goal.",
                    "Onshore: turbines placed on eligible land after setbacks from dwellings, nature, forests (only near "
                    "main roads), landscape areas, slopes, airports and radars; 25 % kept back for unmapped constraints.",
                    "Ground PV: eligible farmland × national share × 1 MW per hectare, plus 10 % of brownfield and "
                    "transport-corridor land at 80 MW per km².",
                    "Rooftop PV: 50 % of the technical potential, spread by population.",
                    "Today's PV is split between rooftop and ground with national statistics."],
            assumptions=[("2030 values are ceilings from national plans, never national targets.",
                          "most 2030 capacity is already decided; CAN asked for a conservative 2030 fleet."),
                         ("After 2030, land and sea potentials cap wind and solar, not national goals.",
                          "a goal says what a government wants, not what land can host; goal caps would make results "
                          "circular."),
                         ("No limit on build rates after 2030.", "build-up rates are a result meant to inform policy, "
                          "compared with historical records."),
                         ("Farmland shares of 0.5 % (strict regimes), 1 % (planning-led) and 2 % (Denmark).",
                          "apart from Germany's EEG no text sets a quantity; graded by the strictness of national rules."),
                         ("Half of the rooftop potential.", "the technical potential counts every roof, including "
                          "unsuitable or protected ones.")],
            limits=["Onshore wind rules on defence zones, reindeer herding and some regional plans could not be mapped.",
                    "Offshore goals date from January 2023 (updated December 2024).",
                    "Single-axis tracking PV is not offered."])
    su.card("nuclear", "Nuclear power", ["data", "rule"],
            "Existing reactors and those under construction are modelled one by one, with official end dates and one "
            "ten-year extension. No new reactor is built in this run (new nuclear is a separate sensitivity).",
            sources=["Reactor list and capacities: IAEA PRIS; end dates from national laws, regulators and operators [[pris]].",
                     "Extension cost: OECD NEA [[nea]]; outlook for comparison: PINC 2025 [[pinc]]."],
            method=["Retirement at the official end date, else after 50 years; then one 10-year extension unless the "
                    "official date already includes one.",
                    "A reactor in extension runs at full capacity until its end; the extension costs 737 EUR per kW.",
                    "Reactors must run at no less than their country's availability minus 10 percentage points (must-run)."],
            assumptions=[("Existing and under-construction reactors, one extension, no new build.",
                          "the scenario's nuclear choice; new reactors from 2040 are tested separately at 4 000–8 000 "
                          "EUR per kW."),
                         ("Extended reactors are kept whole.", "whether a reactor is extended is a policy decision, "
                          "not a fraction the model can choose.")],
            limits=["Some end dates are uncertain (Spain, Belgium, Romania).",
                    "Planned French EPR2 reactors are not in the fleet."])
    su.card("thermal", "Fossil power plants and batteries", ["data", "opt"],
            "Today's fossil plants and batteries enter as existing capacity; the model may build new ones.",
            sources=["Power plants: powerplantmatching, as used by PyPSA-Eur [[pypsaeur]]; closure age [[tong]].",
                     "Batteries at end of 2025 [[batteries]]."],
            method=["Gas plants without an official closure date retire at 37 years (average closure age of gas units "
                    "worldwide), not at the 25-year technical life of a new plant.",
                    "Coal and lignite follow national phase-out dates.",
                    "Batteries of end 2025 (EU, Great Britain, Switzerland) are a fixed vintage with a 15-year life."],
            assumptions=[("37-year closure age for existing gas plants.", "observed closure ages; a 25-year life would "
                          "retire a large part of Europe's gas fleet that is still running."),
                         ("No carbon capture on gas power plants.", "dilute flue gas, a 100 % renewable power "
                          "scenario, and CAN Europe's position on CCS in power [[can_ccs]].")],
            limits=["The plant database misses some small gas units and CHPs compared with Ember."])
    su.card("bio", "Bioenergy", ["data", "rule", "opt"],
            "Domestic biomass, biogas and waste are limited to sustainable potentials. No bioenergy is imported.",
            sources=["Potentials: JRC ENSPRESO, medium scenario [[enspreso]].",
                     "Today's production: Eurostat 2023 [[eurostat_bal]], Great Britain via DUKES [[dukes]].",
                     "Biogas plant costs: Danish Energy Agency [[dea_biogas]]; policy context [[swd_2040,red]]."],
            method=["Residues only: agricultural and forestry residues, sawdust, landscape care, manure, sewage sludge, "
                    "municipal waste; no energy crops, no stemwood.",
                    "Today's bioenergy use is phased out (× 0.66 in 2030, × 0.33 in 2035, none in 2040) while the "
                    "sustainable potential is phased in (× 0.33, 0.66, 1).",
                    "Biogas costs: manure feedstock plus digester and upgrading costs (about 56 EUR/MWh of biomethane "
                    "in 2030)."],
            assumptions=[("No bioenergy imports.", "self-sufficiency, as EU policy points to domestic supply; imports "
                          "would need sustainability proof."),
                         ("No stemwood and no energy crops.", "stemwood lowers the forest sink; crops compete with food "
                          "and land."),
                         ("Today's use of bioenergy follows its phase-out path in full.", "otherwise the model would "
                          "drop most of today's bioenergy at once in 2030.")],
            limits=["The EU crop cap and transport-fuel rules are not modelled as such."])
    su.card("fossil", "Fossil fuels: domestic production and imports", ["data", "opt"],
            "Imports of gas, oil and coal are not capped: the CO2 cap decides how much is used. Domestic production is "
            "capped on official forecasts, so the model cannot produce more gas or oil in Europe than fields allow.",
            sources=["Gas: TYNDP 2024 EU27 trajectory [[tyndp24_scen]] and national forecasts [[gas_forecasts]]; Norway "
                     "and Great Britain [[nsta]]; Eurostat production [[eurostat_bal]].",
                     "Oil: national forecasts and official reserves [[oil_reserves]].",
                     "Norwegian pipelines and entry points [[scigrid]]."],
            method=["Gas production caps per country from national forecasts, else the TYNDP trajectory.",
                    "Oil: national forecasts where they exist; else production declines so that it exhausts official "
                    "proven and probable reserves.",
                    "Norway's and Britain's fields follow their official forecasts; for oil, only their surplus, at the "
                    "share they export to the EU, can supply the EU.",
                    "Small tie-break discounts order supply: EU fields, then Norway and Britain, then the world."],
            assumptions=[("No caps on fossil imports.", "with caps, fossil fuel became scarce and its price lost the CO2 "
                          "signal; the climate target should decide fossil use."),
                         ("Domestic caps from official forecasts, not reserves alone.",
                          "forecasts reflect fields in operation and decided; a reserve-based decline is used for oil "
                          "where no forecast exists.")],
            limits=["Domestic caps only change where fuel comes from, not how much CO2 is emitted."])
    su.card("imports", "Hydrogen, ammonia and methanol from the world market", ["data", "opt"],
            "The model may import hydrogen by pipeline and ammonia and methanol by ship at world-market prices, or "
            "make them in Europe.",
            sources=["Supply chains: Hampp et al. (2023) [[hampp]], re-costed with technology-data v0.15.0 [[techdata]].",
                     "Country cost of capital: Hatton et al. (2025) [[hatton]].",
                     "Price-year conversion [[eurostat_hicp]]."],
            method=["Take the published optimal supply chains and re-cost every component with the model's own "
                    "technology costs.",
                    "Finance the exporter's assets at 7 % plus its country risk premium over Germany.",
                    "Cheapest chains: hydrogen by pipeline from Morocco, ammonia and methanol by ship from Australia.",
                    "Hydrogen is priced at the EU border; the model builds its own network from there.",
                    "Hydrogen and ammonia imports are not capped; methanol and synthetic fuels are capped at the "
                    "scenario's imports."],
            assumptions=[("Imports are costed with the same technology data as European production.",
                          "otherwise imports would win partly because electrolysers are assumed far cheaper abroad."),
                         ("Exporters pay their country risk.", "at one rate everywhere, plants in high-risk countries "
                          "would be financed as in Europe.")],
            limits=["Prices are an upper bound of the optimum (designs not re-optimised); ±10 % and ±20 % are tested "
                    "separately."])
    S.append(su)

    # 6. networks ---------------------------------------------------------------------------------------
    ne = Section("networks", "Networks and storage", "Grids, storage and CO2 transport")
    ne.card("grid", "Cross-border electricity grid", ["data", "opt", "rule"],
            "Each border has a cap: the planned grid in 2030, then growth tied to ENTSO-E's estimate of what the "
            "system needs. The model decides how much of it to build.",
            sources=["Today's grid (OpenStreetMap) as in PyPSA-Eur [[pypsaeur,osm]].",
                     "Planned projects and system needs: TYNDP 2024 [[tyndp24_grid]]."],
            method=["2030 cap = today's grid + TYNDP projects in planning, permitting or construction due by 2030.",
                    "After 2030, per border: the larger of planned capacity and 2030 capacity + 2.5 × ENTSO-E's need; in "
                    "total: 2030 capacity + 1.5 × the sum of needs.",
                    "Capacities are physical line ratings (70 % of thermal rating for AC lines), not trading capacities."],
            assumptions=[("Interconnection is capped.", "nearly free expansion would understate the need for storage, "
                          "demand response and backup, which is what CAN asks about."),
                         ("Multipliers 2.5 per border and 1.5 in total.", "a choice that lets the budget spread over "
                          "several borders rather than the cheapest few.")],
            limits=["With one node per bidding zone, flows inside a zone are unconstrained.",
                    "ENTSO-E's needs come from its own scenarios, not a 100 % renewable 2040."])
    ne.card("storage", "Gas, hydrogen and CO2 networks and storage", ["data", "patex", "opt"],
            "The model includes a gas grid, may build hydrogen pipelines and a CO2 network, and stores CO2 underground "
            "only where real storage projects exist.",
            sources=["Gas storage by working-gas volume [[scigrid]].",
                     "CO2 storage projects [[iea_ccus]]; EU objective for comparison [[nzia]].",
                     "EU total of CO2 stored: PatEx [[patex]]."],
            method=["CO2 storage per country is capped by the injection capacity of projects: up to 2030 only those "
                    "operating or under construction; later also planned ones.",
                    "The EU total stored is capped at the scenario's value.",
                    "Countries without a site ship CO2 to others through the CO2 network.",
                    "New hydrogen pipelines are new build (no conversion of gas pipelines)."],
            assumptions=[("Injection capacity, not geological volume, limits storage before 2050.",
                          "Europe will store a few billion tonnes by 2050, far below its geological capacity; the "
                          "limit is how fast sites are developed.")],
            limits=["After 2030, caps rest on project announcements.",
                    "No cost for moving CO2 to the coast inside a country."])
    S.append(ne)

    # 7. emissions --------------------------------------------------------------------------------------
    em = Section("emissions", "Emissions", "How CO2 is counted",
                 "The CO2 cap covers the same scope as the 1990 inventory it is measured against: energy, industrial "
                 "processes, agriculture's CO2 and international aviation and shipping, without land use [[unfccc]].")
    em.card("co2-rule", "Who computes which emission", ["patex", "opt", "rule"],
            "Industrial process emissions and the CO2 content of fossil fuels come from PatEx. Every other emission is "
            "computed by PyPSA-Eur from the fuels it supplies, so fuel switching and carbon capture stay decisions of "
            "the optimisation.",
            sources=["CO2 factors and process emissions: PatEx [[patex]]; accounting rules: IPCC [[ipcc2006]]."],
            method=["Every plant burning a fossil fuel emits the scenario's CO2 factor; bio and synthetic fuels are "
                    "carbon-neutral.",
                    "The carbon balance closes on every conversion step (checked on the solved network).",
                    "Carbon stored in plastics is not counted; waste burnt for energy is, as in the inventory.",
                    "Inventory items with no flow in the model (coke ovens, fugitive emissions, liming and urea) are "
                    "fixed emissions, so the scope matches 1990."],
            assumptions=[("Physical CO2 factors, not factors calibrated to inventories.",
                          "calibration factors move emissions between sectors and would break capture and the biogenic "
                          "balance."),
                         ("No direct air capture.", "a scenario choice: negative emissions only from capturing "
                          "biogenic CO2."),
                         ("Carbon capture only on concentrated or large sources: process emissions, biogas upgrading, "
                          "biofuel plants, waste and biomass CHPs, hydrogen from gas.",
                          "capture on dilute, small sources is not realistic.")],
            limits=["Energy-sector own use outside the modelled plants is not added (small)."])
    S.append(em)

    # 8. reporting --------------------------------------------------------------------------------------
    rp = Section("reporting", "Reporting", "Statistics and conventions of the results pages",
                 "The grey “2025” bars of the results are official statistics, not model results. They use the same "
                 "definitions as the model results next to them.")
    rp.card("stats", "The 2025 statistics", ["data"],
            "The latest official data, country by country, summed over the modelled countries.",
            sources=["Electricity generation and capacity: Ember 2025 [[ember]].",
                     "Final energy, primary energy, trade of oil, coal and bioenergy: Eurostat balances 2024 "
                     "[[eurostat_bal]]; Great Britain [[dukes]]; Switzerland [[bfe]].",
                     "Gas and electricity 2025: Eurostat monthly data [[eurostat_monthly]].",
                     "Renewable shares: Eurostat SHARES [[eurostat_shares]]; CO2 by sector [[eurostat_ghg]].",
                     "Batteries [[batteries]]; existing grid at tariff cost [[entsoe_tariffs]].",
                     "Targets and outlooks: energy efficiency target [[eed]], nuclear outlook [[pinc]]."],
            method=["“EU” = the 25 modelled EU countries (over 99 % of EU energy use); “Europe” adds Norway, Great "
                    "Britain and Switzerland.",
                    "Lower heating value everywhere; 1 bcm of gas = 10 TWh; 1 Mtoe = 11.63 TWh."],
            limits=["Final energy, CO2 and oil, coal and bioenergy trade are 2024 values (latest complete balances)."])
    rp.card("conventions", "Reporting conventions", ["rule"],
            "Rules that make model results comparable with official indicators.",
            method=["<b>Origin of gas:</b> demand is met first by EU production, then Norway and Britain, then the "
                    "world (a merit order: in the model all gas costs about the same, so its own split is arbitrary).",
                    "<b>Final energy</b> as in the energy efficiency target: international aviation in; bunkers for "
                    "shipping, non-energy use and ambient heat of heat pumps out.",
                    "<b>Renewable share</b> as in Eurostat SHARES; “clean energy” also counts nuclear (not an official "
                    "indicator).",
                    "<b>Self-sufficiency</b> = production / (production + net imports) of primary energy.",
                    "<b>Network costs</b> on the costs page: today's grid at its tariff cost, new lines at model cost."],
            assumptions=[("Gas origin by merit order.", "the model sees nearly the same price for every origin, so "
                          "its own split is a tie-break, not a result.")])
    S.append(rp)

    # assemble ------------------------------------------------------------------------------------------
    body = "".join(s.render() for s in S)

    reg = ""
    last = None
    for n, (sid, eyebrow, cid, ctitle, text, why) in enumerate(_assumptions, 1):
        if sid != last:
            reg += f'<tr class=grp><th colspan=3>{eyebrow}</th></tr>'
            last = sid
        reg += (f'<tr><td class=aid><a href="#A{n}">A{n}</a></td><td><a href="#{cid}">{ctitle}</a></td>'
                f'<td><b>{text}</b> <span class=why>{why}</span></td></tr>')
    body += (f'<section id="register"><p class=eyebrow>Assumption register</p><h2>All {len(_assumptions)} key '
             f'assumptions in one table</h2><p class=lead>The same assumptions as in the cards above, with their reason. '
             f'They are the first place to look when a result is questioned.</p><div class=scroll><table class=reg>'
             f'<thead><tr><th>#</th><th>Topic</th><th>Assumption and reason</th></tr></thead><tbody>{reg}</tbody>'
             f'</table></div></section>')

    body, order, num = number_sources(body)
    bib = ""
    for g, gname in enumerate(GROUPS):
        keys = [k for k in order if SOURCES[k][0] == g]
        if not keys:
            continue
        items = ""
        for k in keys:
            _, text, url = SOURCES[k]
            link = f' <a href="{url}">{html.escape(url)}</a>' if url else ""
            items += f'<li id="src-{num[k]}" value="{num[k]}">{text}{link}</li>'
        bib += f"<h3>{gname}</h3><ol class=bib>{items}</ol>"
    body += (f'<section id="sources"><p class=eyebrow>Sources</p><h2>{len(order)} sources</h2><p class=lead>Full '
             f'details of every data set (editions, download dates, licences) are in the documentation of the public '
             f'fork [[fork]], one file per sector.</p>{bib}</section>')
    body, _, _ = number_sources(cite(body)) if "[[" in body else (body, None, None)

    nav = "".join(f'<a href="#{s.sid}">{s.eyebrow}</a>' for s in S) + \
        '<a href="#register">Assumptions</a><a href="#sources">Sources</a>'
    page = PAGE.format(title=TITLE, css=CSS, nav=nav, main=body, run=html.escape(run), horizons=hz, pdf=PDF_NAME)
    target = results / "can_report" / "methodology.html"
    target.parent.mkdir(exist_ok=True)
    target.write_text(page, encoding="utf-8")
    print(f"wrote {target}: {len(_assumptions)} assumptions, {len(order)} sources")
    if pdf:
        make_pdf(target, target.with_name(PDF_NAME))


def make_pdf(src, dst):
    exe = next((e for e in ("google-chrome", "chromium", "chromium-browser") if shutil.which(e)), None)
    if exe is None:
        raise SystemExit("no Chrome / Chromium for the PDF")
    subprocess.run([exe, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-pdf-header-footer",
                    f"--print-to-pdf={dst}", src.resolve().as_uri()], check=True, capture_output=True, timeout=120)
    print(f"wrote {dst} ({dst.stat().st_size / 1e6:.1f} MB)")


CSS = """
:root{--ink:#1d2b2a;--muted:#5d6b69;--line:#dfe5e3;--accent:#007a5e;--soft:#f3f7f5;
--patex:#2b7bba;--data:#b26b00;--opt:#007a5e;--pypsa:#6b5ca5;--rule:#8a8f8e}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:#fff;color:var(--ink);font:16px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
a{color:var(--accent)}code{font-size:.88em}
body>header{background:#0d3b33;color:#fff;padding:3rem 0 2.6rem}body>header>div{padding:0 1.5rem}
body>header>div,main,footer{max-width:1080px;margin:0 auto}
body>header h1{font-size:clamp(1.7rem,3.8vw,2.5rem);line-height:1.15;margin:0 0 .6rem;text-wrap:balance}
body>header p{margin:0;color:#cfe3dc;max-width:46em}
.btns{margin-top:1.2rem;display:flex;gap:.7rem;flex-wrap:wrap}
.btns a{display:inline-block;padding:.5rem .95rem;border:1px solid #cfe3dc;border-radius:4px;color:#fff;text-decoration:none}
.btns a:hover{background:#fff;color:#0d3b33}
nav{position:sticky;top:0;z-index:40;background:#fff;border-bottom:1px solid var(--line)}
nav>div{max-width:1080px;margin:0 auto;display:flex;gap:1.3rem;overflow-x:auto;padding:.75rem 1.5rem;font-size:.92rem}
nav a{color:var(--ink);text-decoration:none;white-space:nowrap}nav a:hover{color:var(--accent);text-decoration:underline}
main{padding:0 1.5rem 2rem}
section{padding:3.2rem 0 1.2rem;border-bottom:1px solid var(--line);scroll-margin-top:2.5rem}
.eyebrow{margin:0;color:var(--accent);font-weight:600}
h2{font-size:clamp(1.35rem,2.6vw,1.8rem);line-height:1.25;margin:.2rem 0 .6rem;max-width:34em;text-wrap:balance}
.lead{font-size:1.06rem;max-width:46em;margin:0 0 1rem}
.toc{font-size:.9rem;color:var(--muted);margin:.2rem 0 1rem}
sup.ref{font-size:.7em;line-height:0;color:var(--muted)}sup.ref a{text-decoration:none}
/* flow */
.flow{display:flex;align-items:stretch;gap:.4rem;margin:1.6rem 0;flex-wrap:wrap}
.flow .step{flex:1 1 150px;border-radius:6px;padding:.75rem .85rem;color:#fff;display:flex;flex-direction:column;gap:.25rem;min-width:140px}
.flow .step b{font-size:.98rem}.flow .step span{font-size:.84rem;line-height:1.35;opacity:.95}
.flow .arrow{align-self:center;font-size:1.4rem;color:var(--muted)}
.s-patex{background:var(--patex)}.s-data{background:var(--data)}.s-link{background:#4d6a66}.s-opt{background:var(--opt)}
.s-out{background:#0d3b33}.s-rule{background:#6f7675}
/* tiles */
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:.8rem;margin:1.4rem 0}
.tiles div{background:var(--soft);border-radius:6px;padding:.9rem 1rem}
.tiles b{display:block;font-size:1.9rem;line-height:1.1;color:#0d3b33}.tiles span{font-size:.86rem;color:var(--muted)}
/* who decides */
.cols3{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:1rem;margin:1.6rem 0}
.who{border-top:5px solid;border-radius:4px;background:var(--soft);padding:.4rem 1rem .6rem}
.who h4{margin:.5rem 0 .3rem}.who ul{margin:0;padding-left:1.1rem;font-size:.92rem}.who li{margin:.25rem 0}
.w-patex{border-color:var(--patex)}.w-data{border-color:var(--data)}.w-opt{border-color:var(--opt)}
/* tables */
figure{margin:2rem 0}figcaption{font-weight:650;font-size:1.08rem;margin-bottom:.4rem}
.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:.9rem}
th,td{padding:.45rem .6rem;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
thead th{font-weight:650;border-bottom:2px solid var(--line)}
.matrix tbody th{font-weight:600;width:22%}
.h-patex{color:var(--patex)}.h-data{color:var(--data)}.h-opt{color:var(--opt)}
.setup{display:grid;grid-template-columns:minmax(0,1.6fr) minmax(260px,1fr);gap:1.6rem;align-items:start;margin:1rem 0 1.5rem}
.settings th{width:30%;font-weight:600}
.co2fig{margin:0}.co2{width:100%;height:auto}.co2 .v{font:600 13px system-ui,sans-serif;fill:#1d2b2a}
.co2 .l{font:13px system-ui,sans-serif;fill:#5d6b69}
@media screen and (max-width:760px){.setup{grid-template-columns:1fr}}
/* legend and badges */
.legend{background:var(--soft);padding:1rem 1.2rem;border-radius:6px;font-size:.93rem;margin:1.5rem 0}
.badge{display:inline-block;font-size:.74rem;font-weight:600;padding:.12rem .5rem;border-radius:10px;color:#fff;margin:.1rem .25rem .1rem 0;white-space:nowrap}
.b-patex{background:var(--patex)}.b-data{background:var(--data)}.b-opt{background:var(--opt)}.b-pypsa{background:var(--pypsa)}.b-rule{background:var(--rule)}
.k-src,.k-meth,.k-ass,.k-lim{padding:0 .3rem;border-radius:3px}
.k-src{background:#eef3fa}.k-meth{background:#eef6f2}.k-ass{background:#fff4e0}.k-lim{background:#f1f1f1}
/* cards */
.card{border:1px solid var(--line);border-radius:8px;margin:1.6rem 0;padding:0 1.2rem 1rem;scroll-margin-top:3rem}
.card>header{display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:.4rem 1rem;
border-bottom:1px solid var(--line);padding:.9rem 0 .6rem;margin-bottom:.6rem}
.card h3{margin:0;font-size:1.22rem}
.what{margin:.4rem 0 .8rem;max-width:52em}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:.8rem}
.box{border-radius:6px;padding:.4rem .9rem .5rem;font-size:.92rem;margin-top:.8rem}.grid .box{margin-top:0}
.box h4{margin:.35rem 0 .25rem;font-size:.82rem;text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}
.box ul,.box ol{margin:.2rem 0;padding-left:1.15rem}.box li{margin:.3rem 0}
.src{background:#eef3fa}.meth{background:#eef6f2}.ass{background:#fff4e0}.lim{background:#f4f4f4}
.alist{list-style:none;padding-left:0!important}.alist li{display:flex;gap:.6rem;align-items:baseline}
.aid{font:600 .78rem/1 system-ui,sans-serif;color:#8a5200;background:#ffe2b0;border-radius:3px;padding:.2rem .35rem;white-space:nowrap}
.why{display:block;color:var(--muted);font-weight:400}
.reg td.aid{background:none;padding-top:.5rem}.reg .why{display:inline}
.reg tr.grp th{background:var(--soft);font-weight:650;color:#0d3b33}
.bib{font-size:.88rem;padding-left:2.2rem}.bib li{margin:.35rem 0;overflow-wrap:anywhere}
#sources h3{font-size:1rem;margin:1.4rem 0 .3rem;color:#0d3b33}
footer{padding:1.2rem 1.5rem 3rem;color:var(--muted);font-size:.82rem;overflow-wrap:anywhere}
/* print / PDF */
@page{size:A4;margin:14mm 13mm 15mm}
@media print{
html{font-size:10pt}body{font-size:10pt;-webkit-print-color-adjust:exact;print-color-adjust:exact}
nav,.btns{display:none}
body>header{padding:1.4rem 0 1.2rem}main{padding:0}
section{padding:1.2rem 0 .4rem;border:none}
section+section{break-before:page}
.who,.tiles div,figure.co2fig,.legend,.flow,tr,.box li,.card>header,.what{break-inside:avoid}
.flow{flex-wrap:nowrap;gap:.25rem}.flow .step{min-width:0;padding:.5rem .55rem}.flow .step span{font-size:.78rem}
.cols3{grid-template-columns:repeat(3,1fr)}.tiles{grid-template-columns:repeat(5,1fr)}.tiles b{font-size:1.5rem}
.setup{grid-template-columns:minmax(0,1.7fr) minmax(0,1fr)}
.card{margin:1rem 0}h2,h3,.card>header{break-after:avoid}
.grid{grid-template-columns:1fr 1fr}
a{text-decoration:none}.bib a{color:var(--ink)}
}
"""

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><style>{css}</style></head><body>
<header><div><h1>{title}</h1>
<p>Documentation of the PatEx → PyPSA-Eur model behind the CAN Europe PAC 2.0 results ({horizons}): where the data
come from, how they are processed and which assumptions are made, topic by topic.</p>
<div class=btns><a href="index.html">← Key results</a><a href="{pdf}" download>Download as PDF</a></div></div></header>
<nav><div>{nav}</div></nav>
<main>{main}</main>
<footer>PatEx (Climact) and PyPSA-Eur, University of Liège. Run {run}. Technical documentation per sector:
github.com/IntSusEnergySystems/PyPSA-Eur-CANEU, folder docs.</footer>
</body></html>
"""


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("pypsa_eur", type=Path)
    p.add_argument("run")
    p.add_argument("--pdf", action="store_true", help="also print methodology.pdf with headless Chrome")
    a = p.parse_args()
    build(a.pypsa_eur, a.run, a.pdf)
