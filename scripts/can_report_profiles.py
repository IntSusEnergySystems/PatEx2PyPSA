"""Time series of the EU energy system for the profiles window of the CAN Europe page.

Adapted from Climact's "Production and consumption profiles" page (Streamlit): for each
carrier, the production and the consumption of the EU at every time step of the run,
by technology group (the groups and colours of the pypsa2html report).

    PYTHONPATH=../pypsa2html/src python ../PATEX2PYPSA/PATEX_PyPSA/scripts/can_report_profiles.py . <run>

Run from the PyPSA-Eur fork with its pixi environment (post-processing only: no solve).
Writes ``results/<run>/can_report/profiles/<year>_<carrier>.js`` (one file per year and
carrier, loaded by the page only when chosen) and ``results/<run>/can_report_profiles.json``
(list of carriers, time steps, summary figures for the text of the page).

Balance of one carrier: every flow into (+) or out of (−) the carrier's buses at EU
locations, in GW (CO2 in kt/h). A link is placed at the location of its bus on the
carrier's side, or, for the commodity buses shared by the whole region (oil, methanol,
CO2 atmosphere, at the pseudo-location "EU"), at the first of its buses in a real location.
Lines, pipelines and links with two ends on the carrier's buses (transmission, the
distribution grid) count only where both ends are in the EU: what they lose is "Network
losses". What is left to close the balance is the exchange with the modelled countries
outside the EU (Norway, Great Britain, Switzerland), also through the shared commodity
buses: "Net imports" (+) or "Net exports" (−).
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pypsa
from pypsa2html.charts.base import apply_tech_map, normalize_carrier, resolve_tech_color, tech_color_map
from pypsa2html.nodes import PSEUDO_LOCATIONS

sys.path.insert(0, str(Path(__file__).parent))
from pypsa2html_config import EU27  # noqa: E402

#: carrier of the page -> (bus carriers of the network, unit, shared commodity buses
#: count as EU supply). Storage buses (battery, water tanks, EV battery) are left out,
#: so their chargers and dischargers show as storage.
VIEWS = {
    "Electricity": (["AC", "low voltage"], "GW"),
    "Hydrogen": (["H2"], "GW"),
    "Methane": (["gas"], "GW"),
    "Oil": (["oil"], "GW"),
    "Methanol": (["methanol"], "GW"),
    "Ammonia": (["NH3"], "GW"),
    "Solid biomass": (["solid biomass"], "GW"),
    "District heat": (["urban central heat"], "GW"),
    "Decentral heat": (["rural heat", "urban decentral heat"], "GW"),
    "CO2 captured": (["co2 stored"], "kt/h"),
    "CO2 emitted": (["co2"], "kt/h"),
}
#: views whose balance is not closed: the atmosphere bus is shared by every country and
#: its store is the cumulative emission, not an exchange
NO_RESIDUAL = {"CO2 emitted"}
#: a series that never reaches this level (GW or kt/h) goes into "Other (small items)"
THRESHOLD = 0.1
OTHER = "Other (small items)"
#: stored with two decimals, as integers
SCALE = 100
RESIDUAL = "Net imports"
LOSSES = "Network losses"
FIXED_COLORS = {RESIDUAL: "#8c8c8c", LOSSES: "#c8c8c8", OTHER: "#b0b0b0"}
#: the store of the carrier itself when the palette has no colour for it (gas, oil, ...):
#: the fallback, near the carrier's colour, would make it look like the carrier's supply
STORE_COLOR = "#6a3d9a"
#: names of the components that carry the carrier's own name: the demand on the bus, the
#: supply into it, its store
DEMAND_NAMES = {"Electricity": "electricity demand", "District heat": "heat demand",
                "Decentral heat": "heat demand"}
SUPPLY_NAMES = {"Methane": "fossil gas"}
OWN = {"Load": "\x00load", "Generator": "\x00supply", "Store": "\x00store", "StorageUnit": "\x00store"}
#: the two sides of the chart (default: Production / Consumption)
SIDES = {"CO2 emitted": ["Emissions", "Uptake"], "CO2 captured": ["Captured", "Used or stored"]}


def bus_locations(n):
    loc = n.buses["location"].astype(str)
    return loc.where(~loc.isin(PSEUDO_LOCATIONS))  # NaN = shared commodity bus


def first_real(n, loc):
    """Location of every link: its first bus in a real location (pypsa2html's rule)."""
    out = pd.Series(np.nan, index=n.links.index, dtype=object)
    for c in sorted((c for c in n.links.columns if c.startswith("bus") and c[3:].isdigit()),
                    key=lambda c: int(c[3:])):
        out = out.fillna(n.links[c].map(loc))
    return out


def balance(n, buses, eu, closed, own):
    """Flows into the buses at EU locations, by component carrier (MW, + = supply).

    ``closed``: components on the shared commodity buses (no real location: oil refining,
    imports) are EU supply. One-port components named after the carrier (``own``) are
    labelled by their kind (:data:`OWN`)."""
    loc = bus_locations(n)
    link_loc = first_real(n, loc)
    parts, losses = [], pd.Series(0.0, index=n.snapshots)
    for comp in ("Line", "Link", "Transformer"):
        static, dyn = n.components[comp].static, n.components[comp].dynamic
        ports = sorted(int(c[3:]) for c in static.columns if c.startswith("bus") and c[3:].isdigit())
        ports = [k for k in ports if f"p{k}" in dyn]
        on = pd.DataFrame({k: static[f"bus{k}"].isin(buses) for k in ports})
        # an end on the carrier is inside the EU (ends off the carrier do not matter)
        inside = pd.DataFrame({k: ~on[k] | static[f"bus{k}"].map(loc).isin(eu) for k in ports})
        transport = on.sum(axis=1) >= 2
        for k in ports:
            rows = static.index[on[k]]
            if not len(rows):
                continue
            where = static.loc[rows, f"bus{k}"].map(loc)
            if comp == "Link":
                where = where.fillna(link_loc[rows])
            rows = rows[(where.isin(eu) | (where.isna() & closed)).to_numpy()]
            if not len(rows):
                continue
            flow = -dyn[f"p{k}"].reindex(columns=rows, fill_value=0.0)
            inner = transport[rows]
            if inner.any():
                # both ends on the carrier: inside the EU = losses; across the border =
                # exchange, left to the residual
                both = rows[inner.to_numpy()]
                internal = both[inside.loc[both].all(axis=1).to_numpy()]
                losses = losses + flow[internal].sum(axis=1)
                flow = flow.drop(columns=both)
            if flow.shape[1]:
                parts.append(flow.T.groupby(static.loc[flow.columns, "carrier"]).sum().T)
    for comp in ("Generator", "Load", "StorageUnit", "Store"):
        static = n.components[comp].static
        rows = static.index[static.bus.isin(buses)]
        where = static.loc[rows, "bus"].map(loc)
        rows = rows[(where.isin(eu) | (where.isna() & closed)).to_numpy()]
        if not len(rows):
            continue
        flow = n.components[comp].dynamic["p"].reindex(columns=rows, fill_value=0.0) * static.loc[rows, "sign"]
        label = static.loc[rows, "carrier"].astype(str)
        label = label.where(~label.str.lower().isin(own), OWN[comp])
        parts.append(flow.T.groupby(label).sum().T)
    out = pd.concat(parts, axis=1) if parts else pd.DataFrame(index=n.snapshots)
    out = out.T.groupby(level=0).sum().T
    if losses.abs().max() > 0:
        out[LOSSES] = losses
    return out


def group(frame, view):
    """Tech groups of the report (dispatch view); the carrier's own components named."""
    fixed = {LOSSES: LOSSES, OWN["Load"]: DEMAND_NAMES.get(view, f"{view.lower()} demand"),
             OWN["Generator"]: SUPPLY_NAMES.get(view, f"{view.lower()} supply"),
             OWN["Store"]: f"{view.lower()} storage"}
    names = pd.Series([normalize_carrier(str(c)) for c in frame.columns], index=frame.columns)
    names = apply_tech_map(names, "dispatch")
    names = pd.Series([fixed.get(c, m) for c, m in zip(frame.columns, names)], index=frame.columns)
    out = frame.copy()
    out.columns = names.to_numpy()
    return out.T.groupby(level=0).sum().T


def view_frame(n, view, eu):
    buses = n.buses.index[n.buses.carrier.isin(VIEWS[view][0])]
    if buses.empty:
        return None
    shared = n.buses.loc[buses, "location"].astype(str).isin(PSEUDO_LOCATIONS).any()
    own = {b.lower() for b in VIEWS[view][0]} | {view.lower(), ""}
    if view == "Electricity":
        own |= {"electricity"}
    if "heat" in view.lower():
        own |= {"heat"}
    flows = balance(n, buses, eu, closed=shared and view not in NO_RESIDUAL, own=own)
    frame = group(flows, view) / 1e3
    if view not in NO_RESIDUAL:
        frame[RESIDUAL] = -frame.sum(axis=1)
    small = [c for c in frame.columns if frame[c].abs().max() < THRESHOLD and c not in (RESIDUAL,)]
    if small:
        frame[OTHER] = frame[small].sum(axis=1)
        frame = frame.drop(columns=small)
    frame = frame.loc[:, frame.abs().max() > 0]
    return frame if frame.shape[1] else None


def distinct(colors):
    """Colours of one carrier's series (largest first), a repeated one lightened so that two
    series of a chart never share a colour (the palette gives gas, gas storage and shipping
    gas the same orange)."""
    seen, out = set(), []
    for c in colors:
        rgb, k = np.array([int(c[i:i + 2], 16) for i in (1, 3, 5)]), 0
        while c.lower() in seen:
            k += 1
            mix = rgb + (255 - rgb) * min(0.3 * k, 0.9) if k % 2 else rgb * max(1 - 0.25 * k, 0.2)
            c = "#" + "".join(f"{int(round(v)):02x}" for v in mix)
        seen.add(c.lower())
        out.append(c)
    return out


def main(root, run):
    results = root / "results" / run
    out = results / "can_report" / "profiles"
    out.mkdir(parents=True, exist_ok=True)
    palette = tech_color_map()
    meta = {"run": run, "views": {}, "horizons": [], "summary": {}}
    for path in sorted((results / "networks").glob("solved_*.nc")):
        year = int(path.stem.split("_")[1])
        n = pypsa.Network(path)
        loc = n.buses["location"].astype(str)
        eu = sorted(set(loc[loc.str[:2].isin(EU27)]))
        step = float(n.snapshot_weightings.generators.iloc[0])
        meta["horizons"].append(year)
        meta.update(start=str(n.snapshots[0]), step_hours=step, steps=len(n.snapshots))
        summary = meta["summary"].setdefault(year, {})
        for view, (_buses, unit) in VIEWS.items():
            frame = view_frame(n, view, eu)
            if frame is None:
                continue
            gap = frame.sum(axis=1).abs().max()
            if view not in NO_RESIDUAL and gap > 1e-6:
                raise ValueError(f"{year} {view}: balance not closed ({gap})")
            frame = frame[frame.abs().sum().sort_values(ascending=False).index]
            colors = distinct([FIXED_COLORS.get(c) or palette.get(c)
                               or (STORE_COLOR if c == f"{view.lower()} storage" else None)
                               or resolve_tech_color(c, palette) for c in frame.columns])
            series = [{"name": c, "color": col, "v": np.round(frame[c].to_numpy() * SCALE).astype(int).tolist()}
                      for c, col in zip(frame.columns, colors)]
            name = f"{year}_{view.lower().replace(' ', '_')}"
            payload = json.dumps({"scale": SCALE, "series": series}, separators=(",", ":"))
            (out / f"{name}.js").write_text(
                f"(window.CAN_PROFILES=window.CAN_PROFILES||{{}})[{json.dumps(name)}]={payload};\n")
            meta["views"].setdefault(view, {"unit": unit, "files": {},
                                            "sides": SIDES.get(view, ["Production", "Consumption"])}
                                     )["files"][year] = name
            supply = frame.clip(lower=0)
            summary[view] = {
                "production_twh": float(supply.sum().sum() * step / 1e3),
                "peak_consumption": float((-frame.clip(upper=0)).sum(axis=1).max()),
                "production_by_group_twh": {c: float(v * step / 1e3) for c, v in supply.sum().items()},
            }
            print(year, view, frame.shape[1], "series")
    meta["views"] = {v: meta["views"][v] for v in VIEWS if v in meta["views"]}
    (results / "can_report_profiles.json").write_text(json.dumps(meta, indent=1))
    print("wrote", out, sum(f.stat().st_size for f in out.glob("*.js")) / 1e6, "MB")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("pypsa_eur", type=Path)
    p.add_argument("run")
    a = p.parse_args()
    main(a.pypsa_eur, a.run)
