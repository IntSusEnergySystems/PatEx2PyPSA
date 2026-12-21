"""Indicators of the CAN Europe report page that the pypsa2html report does not have.

Reads the solved networks of one run and the 2025 statistics, and writes
``results/<run>/can_report_data.json`` for ``build_can_report.py``: gas demand by
sector, gas supply by origin (EU and all modelled countries), use of the storages, EV
smart charging, flexible hydrogen and ammonia production, nuclear, "clean energy" share
(renewables + nuclear; needs ``results/<run>/pypsa2html.yaml``).

    PYTHONPATH=../pypsa2html/src python ../PATEX2PYPSA/PATEX_PyPSA/scripts/can_report_data.py . <run>

Run from the PyPSA-Eur fork with its pixi environment (post-processing only: no solve).
All energies in TWh/a (lower heating value), powers in GW, prices in EUR/MWh.
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pypsa

sys.path.insert(0, str(Path(__file__).parent))
import build_statistics_2025 as stats  # noqa: E402
from pypsa2html.charts.supply_limits import GAS_AVAILABLE, eu_gas_available  # noqa: E402
from pypsa2html.extract.supply_limits import SupplyBalance  # noqa: E402
from pypsa2html_config import EU27  # noqa: E402

#: link carriers drawing on the gas buses -> sector of the chart
GAS_LINKS = {
    "CCGT": "Power and heat plants", "OCGT": "Power and heat plants",
    "CCGT CC": "Power and heat plants",
    "urban central gas CHP": "Power and heat plants",
    "urban central gas CHP CC": "Power and heat plants",
    "urban central gas boiler": "Power and heat plants",
    "rural gas boiler": "Buildings", "urban decentral gas boiler": "Buildings",
    "gas for cooking": "Buildings",
    "gas for industry": "Industry: energy", "gas for industry CC": "Industry: energy",
    "SMR": "Hydrogen production", "SMR CC": "Hydrogen production",
    "land transport gas": "Transport and shipping", "shipping gas": "Transport and shipping",
}
GAS_LOADS = {"gas feedstock for industry": "Industry: feedstock"}
#: links drawing gas on a further port (bus2, bus3, ...) -> sector of the chart
#: (refinery own use, ``patex.refinery_own_use``)
GAS_SIDE_INPUTS = {"oil refining": "Energy sector and other transformation"}
#: links between gas buses: not a use
GAS_GRID = {"gas pipeline", "gas pipeline new"}
#: final gas use of the statistics (``indicator.fec_matrix`` rows) -> sector
GAS_STATS = {
    "gaz_fe>ind": "Industry: energy", "gaz_fe>neind": "Industry: feedstock",
    "gaz_fe>res": "Buildings", "gaz_fe>tra": "Transport and shipping",
    "gaz_fe>wati": "Transport and shipping", "gaz_fe>agr": "Agriculture",
}
REST = "Energy sector and other transformation"
#: NCV / GCV of natural gas, as in build_statistics_2025
NCV = 0.9


#: component -> dynamic table of the network
DYNAMIC = {"Link": "links_t", "Load": "loads_t", "Store": "stores_t",
           "StorageUnit": "storage_units_t"}


def series(n, component, attr, names):
    """Solved time series of ``names`` (zero where the network stores none)."""
    return getattr(n, DYNAMIC[component])[attr].reindex(columns=names, fill_value=0.0)


def gas_use(n, eu, w):
    buses = n.buses.index[(n.buses.carrier == "gas") & n.buses.index.str[:2].isin(eu)]
    links = n.links[n.links.bus0.isin(buses) & ~n.links.carrier.isin(GAS_GRID)]
    energy = series(n, "Link", "p0", links.index).mul(w, axis=0).sum() / 1e6
    by_carrier = energy.groupby(links.carrier).sum()
    unknown = by_carrier[~by_carrier.index.isin(list(GAS_LINKS))]
    if unknown.sum() > 0.05:
        raise ValueError(f"gas use without a sector: {unknown.to_dict()}")
    out = by_carrier.groupby(GAS_LINKS).sum()
    loads = n.loads[n.loads.bus.isin(buses)]
    if not set(loads.carrier) <= set(GAS_LOADS):
        raise ValueError(f"gas loads without a sector: {set(loads.carrier)}")
    load = series(n, "Load", "p", loads.index).mul(w, axis=0).sum() / 1e6
    out = out.add(load.groupby(loads.carrier.map(GAS_LOADS)).sum(), fill_value=0.0)
    return out.add(gas_side_inputs(n, buses, w), fill_value=0.0)


def gas_side_inputs(n, buses, w):
    """Gas drawn on the further ports of multi-port links (e.g. the refinery gas of
    ``oil refining``, ``bus3...``) [TWh], by sector. ``p<k>`` is positive where the
    link withdraws from the bus."""
    ports = sorted(int(c[3:]) for c in n.links.columns
                   if c.startswith("bus") and c[3:].isdigit() and int(c[3:]) >= 2)
    total = pd.Series(dtype=float)
    for k in ports:
        links = n.links[n.links[f"bus{k}"].isin(buses) & (n.links[f"efficiency{k}"] < 0)]
        if links.empty:
            continue
        unknown = set(links.carrier) - set(GAS_SIDE_INPUTS)
        if unknown:
            raise ValueError(f"gas drawn on port {k} of links without a sector: {unknown}")
        p = getattr(n.links_t, f"p{k}").reindex(columns=links.index, fill_value=0.0)
        energy = p.clip(lower=0).mul(w, axis=0).sum() / 1e6
        total = total.add(energy.groupby(links.carrier.map(GAS_SIDE_INPUTS)).sum(), fill_value=0.0)
    return total


def flows_of(frame, w):
    """(annual energy out, hours-weighted) of a discharge series [TWh]."""
    return float((frame.clip(lower=0).sum(axis=1) * w).sum() / 1e6)


def storage(n, eu, w):
    in_eu = lambda idx: idx.str[:2].isin(eu)  # noqa: E731
    hours = float(w.sum())
    out = {}
    dis = n.links[n.links.carrier.isin(["battery discharger", "home battery discharger"])
                  & in_eu(n.links.index)]
    sto = n.stores[n.stores.carrier.isin(["battery", "home battery"]) & in_eu(n.stores.index)]
    power = float((dis.p_nom_opt * dis.efficiency).sum())
    out["Batteries"] = {"power": power / 1e3, "energy": float(sto.e_nom_opt.sum()) / 1e3,
                        "discharge": flows_of(-series(n, "Link", "p1", dis.index), w)}
    su = n.storage_units[(n.storage_units.carrier == "PHS") & in_eu(n.storage_units.index)]
    p = series(n, "StorageUnit", "p", su.index)
    out["Pumped hydro"] = {"power": float(su.p_nom_opt.sum()) / 1e3,
                           "energy": float((su.p_nom_opt * su.max_hours).sum()) / 1e3,
                           "discharge": flows_of(p, w)}
    for name, carrier in (("Gas storage", "gas"), ("Hydrogen storage", "H2 Store")):
        st = n.stores[(n.stores.carrier == carrier) & in_eu(n.stores.index)]
        e = series(n, "Store", "e", st.index).sum(axis=1)
        p = series(n, "Store", "p", st.index).sum(axis=1)  # net of all sites
        out[name] = {"energy": float(st.e_nom_opt.sum()) / 1e3, "power": float(p.max()) / 1e3,
                     "discharge": float((p.clip(lower=0) * w).sum()) / 1e6,
                     "swing": float(e.max() - e.min()) / 1e6}
        if carrier == "gas":
            # the start level of a cyclic store is free: only the volume above the
            # yearly minimum means something
            level = (e - e.min()).resample("7D").mean() / 1e6
            out[name]["level"] = {"day": [int(d.dayofyear) for d in level.index],
                                  "twh": level.round(2).tolist()}
    for v in out.values():
        v["full_load_hours"] = 1e3 * v["discharge"] / v["power"] if v["power"] > 1e-3 else None
    out["hours"] = hours
    return out


def power_price(n, eu, w):
    """Mean electricity price of the region's AC buses, weighted by consumption."""
    buses = n.buses.index[(n.buses.carrier == "AC") & n.buses.index.str[:2].isin(eu)]
    grid = n.links[(n.links.carrier == "electricity distribution grid") & n.links.bus0.isin(buses)]
    draw = series(n, "Link", "p0", grid.index).clip(lower=0).mul(w, axis=0).sum()
    share = draw.groupby(grid.bus0).sum().reindex(buses).fillna(0.0)
    return n.buses_t.marginal_price[buses].mul(share / share.sum(), axis=1).sum(axis=1)


def smart_charging(n, eu, w, horizon, mean_price):
    in_eu = lambda idx: idx.str[:2].isin(eu)  # noqa: E731
    cfg = n.meta["ev_flexibility"]
    share = float(cfg["market_share"][str(horizon)] if str(horizon) in cfg["market_share"]
                  else cfg["market_share"][horizon])
    chargers = n.links[(n.links.carrier == "BEV charger") & in_eu(n.links.index)]
    store = n.stores[(n.stores.carrier == "EV battery") & in_eu(n.stores.index)]
    fixed = n.loads[(n.loads.carrier == "land transport EV inflexible") & in_eu(n.loads.index)]
    smart = series(n, "Link", "p0", chargers.index)
    other = series(n, "Load", "p", fixed.index)
    avail = (n.get_switchable_as_dense("Link", "p_max_pu")[chargers.index]
             * chargers.p_nom_opt).sum(axis=1)
    steered = float(store.e_nom_opt.sum()) / float(cfg["bev_energy"])  # MWh / MWh per EV
    s, o = smart.sum(axis=1), other.sum(axis=1)
    total = s + o
    # same energy on the shape of the charging that is not steered by the market
    unsteered = o * float((total * w).sum() / (o * w).sum())
    price = n.buses_t.marginal_price
    paid = lambda p, buses: float((p * price[buses].to_numpy()).mul(w, axis=0).sum().sum()  # noqa: E731
                                  / p.mul(w, axis=0).sum().sum())
    top = mean_price >= mean_price.quantile(0.95)
    hour = lambda x: (x.groupby(x.index.hour).mean() / 1e3).round(2)  # noqa: E731
    return {
        "market_share": share, "fleet_million": steered / share / 1e6,
        "steered_million": steered / 1e6, "charger_gw": float(chargers.p_nom_opt.sum()) / 1e3,
        "available_mean_gw": float((avail * w).sum() / w.sum()) / 1e3,
        "available_max_gw": float(avail.max()) / 1e3,
        "battery_gwh": float(store.e_nom_opt.sum()) / 1e3,
        "smart_twh": float((s * w).sum()) / 1e6, "other_twh": float((o * w).sum()) / 1e6,
        "peak_gw": float(total.max()) / 1e3, "peak_unsteered_gw": float(unsteered.max()) / 1e3,
        "smart_peak_gw": float(s.max()) / 1e3,
        "scarce_gw": float(total[top].mean()) / 1e3,
        "scarce_unsteered_gw": float(unsteered[top].mean()) / 1e3,
        "price_smart": paid(smart, chargers.bus0), "price_other": paid(other, fixed.bus),
        "v2g": bool((n.links.carrier == "V2G").any()),
        "day": {"hour": hour(s).index.tolist(), "smart": hour(s).tolist(),
                "other": hour(o).tolist(), "unsteered": hour(unsteered).tolist()},
    }


def flexible_industry(n, eu, w, price):
    """Electricity use of hydrogen and ammonia production and how far it moves."""
    top = price >= price.quantile(0.95)
    out = {}
    for name, carrier in (("Electrolysis", "H2 Electrolysis"), ("Ammonia synthesis", "Haber-Bosch")):
        links = n.links[(n.links.carrier == carrier) & n.links.index.str[:2].isin(eu)]
        ports = [c[3:] for c in links if c.startswith("bus") and c[3:].isdigit()]
        p, rated = 0.0, 0.0
        for port in ports:  # the electricity port
            at = links.index[n.buses.carrier.reindex(links[f"bus{port}"]).isin(
                ["AC", "low voltage"]).to_numpy()]
            if len(at):
                p = p + series(n, "Link", f"p{port}", at).clip(lower=0).sum(axis=1)
                ratio = 1.0 if port == "0" else -links.loc[
                    at, "efficiency" if port == "1" else f"efficiency{port}"]
                rated += float((links.p_nom_opt[at] * ratio).sum())
        mean = float((p * w).sum() / w.sum())
        out[name] = {
            "twh": mean * float(w.sum()) / 1e6, "power_gw": rated / 1e3,
            "shifted_twh": float(((p - mean).clip(lower=0) * w).sum()) / 1e6,
            "mean_gw": mean / 1e3, "scarce_gw": float(p[top].mean()) / 1e3,
        }
    loads = n.loads[(n.loads.carrier == "industry electricity") & n.loads.index.str[:2].isin(eu)]
    p = series(n, "Load", "p", loads.index).sum(axis=1)
    out["industry_electricity"] = {"twh": float((p * w).sum()) / 1e6,
                                   "flat": bool(p.max() - p.min() < 1e-3 * p.max())}
    return out


def nuclear(n, eu, w):
    links = n.links[(n.links.carrier == "nuclear") & n.links.index.str[:2].isin(eu)]
    power = (links.p_nom_opt * links.efficiency).groupby(links.index.str[:2]).sum() / 1e3
    return {"gw": power[power > 1e-3].round(3).to_dict(),
            "twh": float((-series(n, "Link", "p1", links.index)).mul(w, axis=0).sum().sum()) / 1e6,
            "heat_twh": float(series(n, "Link", "p0", links.index).mul(w, axis=0).sum().sum()) / 1e6}


def clean_shares(root, run):
    """Renewable share (SHARES method) and the same with nuclear counted, EU [%]."""
    from pypsa2html.config import load_config
    from pypsa2html.context import build_context
    from pypsa2html.res_share import renewable_share

    config = load_config(root / "results" / run / "pypsa2html.yaml", {"root": str(root.resolve())})
    ctx = build_context(config)
    out = {}
    for name, nuclear_counts in (("renewable", False), ("clean", True)):
        table = renewable_share(ctx, "EU", nuclear=nuclear_counts)
        for year, row in table.iterrows():
            out.setdefault(str(int(year)), {})[name] = {
                "final": float(row["overall"]), "electricity": float(row["electricity"])}
    return out


def nuclear_points(data, geos):
    """2025 nuclear electricity as a share [%] of the SHARES denominators (gross final
    consumption of electricity and of energy), to add to Eurostat's renewable shares.

    Annual balances of 2024 (the latest: gross nuclear generation, gross consumption),
    electricity carried to 2025 with the monthly statistics (net nuclear generation,
    electricity supplied); the energy total stays at 2024. International aviation is
    below the 6.18 % cap (checked)."""
    file = next((data / "eurostat_balances" / "archive").glob("*/estat_nrg_bal_c.tsv.gz"))
    b = pd.read_csv(file, sep="\t", dtype=str)
    keys = b.iloc[:, 0].str.split(",", expand=True)
    b = pd.DataFrame({"bal": keys[1], "siec": keys[2], "unit": keys[3], "geo": keys[4],
                      "value": pd.to_numeric(b[next(c for c in b if c.strip() == "2024")]
                                             .str.strip().str.split(" ").str[0], errors="coerce")})
    b = b[(b.unit == "GWH") & b.geo.isin(geos)].groupby(["bal", "siec"]).value.sum() / 1e3
    monthly = data / "statistics_2025" / "eurostat_monthly"

    def total(file, year, **where):
        d = stats.read_eurostat(monthly / file, [f"{year}-{m:02d}" for m in range(1, 13)])
        for k, v in where.items():
            d = d[d[k] == v]
        return d[(d.unit == "GWH") & d.geo.isin(geos)].value.sum() / 1e3

    growth = lambda file, **w: total(file, 2025, **w) / total(file, 2024, **w)  # noqa: E731

    nuclear_gross = b["GEP", "N900H"] * growth("nrg_cb_pem.tsv", siec="N9000")
    pumped = total("nrg_cb_pem.tsv", 2024, siec="RA130")  # storage: not generation
    electricity = b["GEP", "TOTAL"] - pumped + b["IMP", "E7000"] - b["EXP", "E7000"]
    own = sum(b.get(("NRG_EHG_E", s), 0.0) + b["DL", s] for s in ("E7000", "H8000"))
    energy = b["FC_E", "TOTAL"] + b["INTAVI", "TOTAL"] + own
    if b["INTAVI", "TOTAL"] + b["FC_TRA_DAVI_E", "TOTAL"] > 0.0618 * energy:
        raise ValueError("aviation above the cap of the directive: apply it")
    return {"final": 100 * nuclear_gross / energy,
            "electricity": 100 * nuclear_gross / (electricity * growth("nrg_cb_em.tsv", nrg_bal="AIM")),
            "terms_twh": {"nuclear_gross": nuclear_gross, "electricity_2024": electricity,
                          "energy_2024": energy, "own_use_and_losses": own, "pumped": pumped}}


def statistics(root, run, eu):
    """The 2025 column: gas by sector and origin, storage use, nuclear."""
    table = pd.read_csv(root / "results" / run / "statistics_2025.csv")
    rows = lambda node, key: table[(table.node == node) & (table.table == key)].set_index(  # noqa: E731
        "row").value
    data = root / "data" / "statistics_2025"
    geos = sorted({"GR": "EL"}.get(c, c) for c in eu)
    months = [f"2025-{m:02d}" for m in range(1, 13)]
    cb = stats.read_eurostat(data / "eurostat_trade" / "nrg_cb_gasm.tsv", months)
    cb = cb[(cb.unit == "TJ_GCV") & (cb.siec == "G3000") & cb.geo.isin(geos)]
    twh = NCV / 3600
    flow = cb.groupby("nrg_bal").value.sum() * twh
    # gas by sector: plants from the monthly statistics of 2025, final uses from the
    # balances of 2024 (latest), the rest up to the 2025 demand
    fec = rows("EU", "indicator.fec_matrix")
    gas = pd.Series({k: float(fec.get(k, 0.0)) for k in GAS_STATS}).groupby(GAS_STATS).sum()
    gas["Power and heat plants"] = float(flow["TI_EHG_MAP"])
    demand = float(rows("EU", "supply.phaseout")["gas|demand"])
    gas[REST] = demand - float(gas.sum())
    if gas[REST] < 0:
        raise ValueError("gas uses above the 2025 demand")
    supply = {}
    for node in ("EU", "Europe"):
        r = rows(node, "supply.region")
        get = lambda m: float(r.get(f"molecules {m}|gas", 0.0))  # noqa: E731,B023
        supply[node] = {
            "domestic": get("domestic"),
            "neighbours": get("imports from modelled regions") - get("exports"),
            "world": get("imports from outside the model")
            - get("exports to non-modelled countries")}
    region = rows("EU", "supply.region")
    net = {f: float(region[f"molecules imports|{f}"] - region[f"molecules exports|{f}"]
                    - region[f"molecules exports to non-modelled countries|{f}"])
           for f in ("gas", "oil", "coal")}
    net["oil"] = float(rows("EU", "supply.phaseout")["oil|demand"]
                       - rows("EU", "supply.phaseout")["oil|Domestic production"])
    # working volume of the gas storages: cumulated monthly stock changes
    change = []
    for month in months:
        c = stats.read_eurostat(data / "eurostat_trade" / "nrg_cb_gasm.tsv", [month])
        change.append(c[(c.unit == "TJ_GCV") & (c.siec == "G3000") & c.geo.isin(geos)
                        & (c.nrg_bal == "STK_CHG_MG")].value.sum() * twh)
    change = pd.Series(change)
    level = pd.concat([pd.Series([0.0]), change.cumsum()])
    level = level - level.min()
    ends = [1] + [pd.Timestamp(2025, m, 1).dayofyear - 1 for m in range(2, 13)] + [365]
    pem = stats.read_eurostat(data / "eurostat_monthly" / "nrg_cb_pem.tsv", months)
    pumped = pem[(pem.siec == "RA130") & (pem.unit == "GWH") & pem.geo.isin(geos)].value.sum()
    bal = stats.read_eurostat(data / "eurostat_trade" / "nrg_bal_c_pprd_imp_exp.tsv", ["2024"])
    bal = bal[(bal.unit == "GWH") & bal.geo.isin(geos)]
    heat = bal[(bal.nrg_bal == "PPRD") & (bal.siec == "N900H")].value.sum() / 1e3
    primary = {m: float(region[f"primary {m}"]) for m in ("domestic", "imports", "exports")}
    mix = rows("EU", "balance.electricity") / 1e6
    ember = stats.read_ember(data / "ember_global" / "yearly_full_release_europe.csv")
    trend = stats.trend_rows(ember, sorted(eu))
    return {
        "gas_by_sector": gas.round(2).to_dict(), "gas_supply": supply, "net_imports": net,
        "gas_level": {"day": ends, "twh": level.round(2).tolist()},
        "pumped_hydro_twh": float(pumped) / 1e3,
        "nuclear": {"gw": {c: float(v) / 1e3 for c in sorted(eu)
                           if (v := rows(c, "capacity.power").get("nuclear", 0.0)) > 0},
                    "twh": float(mix["supply:nuclear"]), "heat_twh": float(heat)},
        "primary": primary["domestic"] + primary["imports"] - primary["exports"],
        "pace_mw": trend.groupby("row").value.sum().to_dict(),
        "pace_years": list(stats.TREND_YEARS),
        "nuclear_points": nuclear_points(root / "data", geos),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("pypsa_eur", type=Path)
    p.add_argument("run")
    a = p.parse_args()
    results = a.pypsa_eur / "results" / a.run
    out = {"run": a.run, "horizons": {}}
    table = pd.read_csv(results / "statistics_2025.csv")
    available = table[(table.node == "EU") & (table.table == GAS_AVAILABLE)].set_index("row").value
    if available.empty:
        raise ValueError("no EU gas production rows: build_statistics_2025.py --phaseout-only")
    files = {int(f.stem.split("_")[1]): f for f in (results / "networks").glob("solved_????.nc")}
    for horizon, file in sorted(files.items()):
        n = pypsa.Network(file)
        w = n.snapshot_weightings.generators
        countries = set(n.buses.country[n.buses.carrier == "AC"]) - {""}
        eu = countries & EU27
        balance = SupplyBalance(n, eu_gas=eu_gas_available(available, horizon))
        table = balance.self_sufficiency()
        world = balance.import_vectors().loc["EU", "imports from outside the model"]
        fuel = lambda region, name, m: float(table.at[region, f"{name} {m}"])  # noqa: E731,B023
        price = power_price(n, eu, w)
        gas = gas_use(n, eu, w)
        out["horizons"][str(horizon)] = {
            "gas_by_sector": gas.round(2).to_dict(),
            "gas_supply": {
                r: {"domestic": fuel(r, "gas", "domestic"),
                    "neighbours": fuel(r, "gas", "imports from modelled regions")
                    - fuel(r, "gas", "exports"),
                    "world": fuel(r, "gas", "imports from outside the model")}
                for r in ("EU", "Europe")},
            "net_imports": {f: fuel("EU", f, "imports") - fuel("EU", f, "exports")
                            for f in ("gas", "oil")},
            "green_imports": {v: float(world.get(v, 0.0)) for v in (
                "H2", "NH3", "synthetic gas", "synthetic oil", "methanol")},
            "storage": storage(n, eu, w), "ev": smart_charging(n, eu, w, horizon, price),
            "flexible_industry": flexible_industry(n, eu, w, price),
            "nuclear": nuclear(n, eu, w),
            "primary": sum(s * fuel("EU", "primary", m) for s, m in (
                (1, "domestic"), (1, "imports"), (-1, "exports"))),
        }
        print(horizon, "gas", round(float(gas.sum()), 1))
    for horizon, shares in clean_shares(a.pypsa_eur, a.run).items():
        out["horizons"][horizon]["shares"] = shares
    out["countries"] = sorted(eu)
    out["modelled"] = sorted(countries)
    out["statistics"] = statistics(a.pypsa_eur, a.run, eu)
    target = results / "can_report_data.json"
    target.write_text(json.dumps(out, indent=1))
    print("wrote", target)


if __name__ == "__main__":
    main()
