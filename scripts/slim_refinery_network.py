"""
Slim copy of a solved network for reporting: the multi-port refinery link split by node.

With ``patex.refinery_own_use`` the ``EU oil refining`` link has one port per refinery node
and carrier (gas, electricity, heat: ~93 ports). PyPSA gives every link of the network a
dense flow table per port number when it loads a network (``links_t.p3`` ... ``p95``), so a
solved EU28 3h network needs ~16 GB instead of ~4 GB, too much for the report jobs.

This script writes an equivalent network for the reports: the link is replaced by one link
per refinery node, ``EU oil refining <node>``, with the same crude input bus, oil output bus
and CO2 bus, and that node's gas / electricity / heat ports (at most a handful). Node ``j``
carries the share ``f_j`` of the crude (its share of the electricity draw, i.e. the refinery
key); its port efficiencies are the original ones divided by ``f_j``. Every flow (crude, oil,
CO2, gas, electricity, heat, per bus and snapshot) is unchanged, and so are capacity and
costs (``p_nom``, ``p_nom_opt`` x ``f_j``). Ports on a bus without an electricity port at
the same location (e.g. ``EU gas``) go to the largest node link.

    python scripts/slim_refinery_network.py <solved.nc> <slim.nc> [--link "EU oil refining"]

Run in the PyPSA-Eur pixi env. A network without such a link is copied unchanged.
"""

import argparse
import logging
import re
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pypsa

logger = logging.getLogger(__name__)

#: static Link attributes that scale with the crude share of a node link
SCALED = ("p_nom", "p_nom_opt", "p_nom_min", "p_nom_max", "p_nom_mod")


def port_numbers(columns) -> list[int]:
    return sorted(int(m.group(1)) for c in columns if (m := re.fullmatch(r"bus(\d+)", c)))


def split_ports(n: pypsa.Network, name: str) -> tuple[list[str], list[list[int]], np.ndarray]:
    """Node locations, their port numbers (>= 3) on link ``name`` and their crude shares."""
    link = n.links.loc[name]
    ports = [k for k in port_numbers(n.links.columns) if k >= 3 and link[f"bus{k}"] != ""]
    loc = n.buses["location"].astype(str)
    carrier = n.buses["carrier"].astype(str)
    groups: dict[str, list[int]] = {}
    for k in ports:
        groups.setdefault(loc[link[f"bus{k}"]], []).append(k)
    ac = {
        place: [k for k in ks if carrier[link[f"bus{k}"]] == "AC"] for place, ks in groups.items()
    }
    main = {place: ks for place, ks in groups.items() if ac[place]}
    if not main:
        raise ValueError(f"{name}: no electricity port, cannot split by node")
    weight = pd.Series({
        place: -sum(link[f"efficiency{k}"] for k in ac[place]) for place in main
    })
    if (weight <= 0).any():
        raise ValueError(f"{name}: electricity port with efficiency >= 0")
    largest = weight.idxmax()
    for place, ks in groups.items():
        if place not in main:
            main[largest] = main[largest] + ks
    places = list(main)
    # fixed layout for the reports (ports are read by number): gas, electricity, the rest
    role = {"gas": 0, "AC": 1}
    order = [sorted(main[p], key=lambda k: (role.get(carrier[link[f"bus{k}"]], 2), k))
             for p in places]
    return places, order, (weight[places] / weight.sum()).to_numpy()


def slim(n: pypsa.Network, name: str) -> int:
    """Replace link ``name`` by one link per node in ``n``; returns the number of links."""
    places, groups, shares = split_ports(n, name)
    link = n.links.loc[name].copy()
    width = max(len(g) for g in groups)
    old_ports = port_numbers(n.links.columns)
    keep_ports = list(range(3, 3 + width))

    flows = {f"p{k}": n.links_t[f"p{k}"][name].copy()
             for k in [0, 1, 2] + [k for k in old_ports if k >= 3]
             if f"p{k}" in n.links_t and name in n.links_t[f"p{k}"].columns}
    p0 = flows.get("p0")
    names = [f"{name} {place}" for place in places]

    static = pd.DataFrame([link] * len(places), index=names)
    for k in old_ports:
        if k >= 3:
            static[f"bus{k}"] = ""
            static[f"efficiency{k}"] = 1.0
    for row, place, group, f in zip(names, places, groups, shares):
        static.at[row, "location"] = place
        for col in SCALED:
            if col in static.columns and np.isfinite(link[col]):
                static.at[row, col] = link[col] * f
        for new, k in zip(keep_ports, group):
            static.at[row, f"bus{new}"] = link[f"bus{k}"]
            static.at[row, f"efficiency{new}"] = link[f"efficiency{k}"] / f

    n.remove("Link", name)
    drop = [k for k in old_ports if k >= 3 + width]
    cols = [c for c in static.columns
            if not re.fullmatch(r"(bus|efficiency|delay|cyclic_delay)(\d+)", c)
            or int(re.search(r"\d+", c).group()) < 3 + width]
    n.add("Link", names, **{col: static[col] for col in cols})

    # remove the now unused port numbers everywhere (static columns, flow tables)
    c = n.c.links if hasattr(n, "c") else n.components["Link"]
    unused = [col for col in c.static.columns
              if (m := re.fullmatch(r"(bus|efficiency|delay|cyclic_delay|p)(\d+)", col))
              and int(m.group(2)) in drop]
    c.static.drop(columns=unused, inplace=True)
    for k in drop:
        for attr in (f"p{k}", f"efficiency{k}"):
            if attr in c.dynamic:
                del c.dynamic[attr]

    # flows of the node links: crude, oil and CO2 by share, node ports as they were
    if p0 is not None:
        for row, group, f in zip(names, groups, shares):
            for attr in ("p", "p0", "p1", "p2"):
                src = p0 if attr == "p" else flows.get(attr)
                if src is not None and attr in c.dynamic:
                    c.dynamic[attr][row] = src * f
            for new, k in zip(keep_ports, group):
                c.dynamic[f"p{new}"][row] = flows[f"p{k}"]
    return len(names)


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[1])
    p.add_argument("src", type=Path)
    p.add_argument("dst", type=Path)
    p.add_argument("--link", default="EU oil refining")
    a = p.parse_args()
    a.dst.parent.mkdir(parents=True, exist_ok=True)
    n = pypsa.Network(a.src)
    if a.link not in n.links.index or len(
        [k for k in port_numbers(n.links.columns) if n.links.at[a.link, f"bus{k}"] != ""]
    ) <= 6:
        logger.info("%s: no multi-port %r, copied unchanged", a.src, a.link)
        shutil.copy2(a.src, a.dst)
        return
    before = len(port_numbers(n.links.columns))
    count = slim(n, a.link)
    n.export_to_netcdf(a.dst)
    logger.info("%s: %r split into %d node links; link ports %d -> %d; wrote %s",
                a.src, a.link, count, before, len(port_numbers(n.links.columns)), a.dst)


if __name__ == "__main__":
    main()
