"""PatEx refinery balance per horizon, for PyPSA-Eur's ``oil refining`` link
(``patex.refinery_own_use``).

PatEx books the refineries' own energy use (``elc_energy-sankey-detailed``, source
``consumption-energy-branch``, target ``refineries-fec``) after its fuel switches (oil
→ gas → biogas / e-gas). The oil part is refinery gas, coke and fuel oil made from the
crude and burnt on site: it comes out of the refinery output. Gas, electricity and heat
are bought from outside. PyPSA-Eur refines the fossil oil its countries consume, an
endogenous amount, so the run takes these figures per MWh of products delivered (output
minus the refinery's own oil), not as fixed loads.

Written to ``patex_refinery_{h}.csv`` (``item``, ``TWh`` or ``MtCO2``), summed over every
country of the PatEx run (one EU refining link in PyPSA-Eur).
"""

from __future__ import annotations

import pandas as pd

from .emissions import REFINERY_EMISSIONS, REFINERY_OUTPUT

SANKEY = "elc_energy-sankey-detailed[TWh]"
#: PatEx variables the balance needs
REFINERY_TABLES = (SANKEY, REFINERY_OUTPUT, REFINERY_EMISSIONS)

#: sankey label of the refineries' own use -> item of the balance
OWN_USE = {
    "liquid-ff": "own oil",
    "liquid-bio": "own oil",
    "gaseous-ff": "gas fossil",
    "gaseous-bio": "gas bio",
    "gaseous-synfuels": "gas synthetic",
    "electricity": "electricity",
    "heat": "heat",
    "hydrogen": "hydrogen",
    "solid-ff": "solid",
    "solid-biomass": "solid",
    "solid-waste": "solid",
}
ITEMS = [
    "crude",
    "output",
    "own oil",
    "gas fossil",
    "gas bio",
    "gas synthetic",
    "electricity",
    "heat",
    "hydrogen",
    "solid",
    "co2",
]


def refinery_balance(tables: dict[str, pd.DataFrame], horizon: int) -> pd.Series:
    """PatEx refinery balance of ``horizon``, over every country of the run.

    ``crude`` [TWh]: crude oil into the refineries; ``output`` [TWh]: their gross output
    (PatEx's refined liquids, own oil included); own use by item [TWh]; ``co2``
    [MtCO2]: refinery emissions before capture (PatEx's inventory-calibrated figure).
    """
    sk = tables[SANKEY]
    sk = sk[sk["Years"] == horizon]
    own = sk[(sk["source"] == "consumption-energy-branch") & (sk["target"] == "refineries-fec")]
    unknown = set(own.loc[own[SANKEY].abs() > 1e-9, "label"]) - set(OWN_USE)
    if unknown:
        raise ValueError(f"PatEx refinery own use with unmapped carriers: {sorted(unknown)}")
    out = own.groupby(own["label"].map(OWN_USE))[SANKEY].sum()
    crude = sk[
        (sk["source"] == "transformation-input")
        & (sk["target"] == "refineries")
        & (sk["label"] == "liquid-ff-crude")
    ][SANKEY].sum()
    production = tables[REFINERY_OUTPUT]
    production = production[
        (production["Years"] == horizon)
        & (production["way-of-production"] == "refineries-oil")
        & (production["energy-carrier"] == "liquid")
    ][REFINERY_OUTPUT].sum()
    em = tables[REFINERY_EMISSIONS]
    em = em[
        (em["Years"] == horizon)
        & (em["emissions-or-capture"] == "emissions")
        & (em["module"] == "elc")
        & (em["sector"] == "refineries")
    ][REFINERY_EMISSIONS].sum()
    out["crude"], out["output"], out["co2"] = crude, production, em
    out = out.reindex(ITEMS, fill_value=0.0)
    if out["output"] > 0 and not out["own oil"] <= out["output"]:
        raise ValueError(f"PatEx refinery own oil above the output in {horizon}: {out.to_dict()}")
    out.index.name = "item"
    return out.rename("value")


def write_refinery_balances(
    tables: dict[str, pd.DataFrame], horizons: list[int], out_dir
) -> None:
    """``patex_refinery_{h}.csv`` for every horizon (EU figures: they do not depend on a
    downscaling to countries, so a downscaled bundle takes the EU run's)."""
    from pathlib import Path

    out_dir = Path(out_dir)
    for h in horizons:
        refinery_balance(tables, h).to_csv(
            out_dir / f"patex_refinery_{h}.csv", float_format="%.6f"
        )


#: own-use items the run passes, per MWh refined; the rest must stay negligible
GAS_ITEMS = ["gas fossil", "gas bio", "gas synthetic"]
DROPPED = ["hydrogen", "solid"]
#: largest dropped own use the run accepts, as a share of the refinery output
DROP_TOLERANCE = 1e-3


def refinery_intensities(balance: pd.Series) -> pd.Series:
    """Refinery own use per MWh refined [MWh/MWh], for PyPSA-Eur's ``oil refining`` link.

    The link takes 1 MWh of crude and delivers ``1 − own oil`` of products: the refinery
    gas, coke and fuel oil burnt on site come out of the crude. Gas (fossil, bio,
    synthetic: the run chooses its origin), electricity and heat are inputs on top.
    PatEx's refinery efficiency (a flat model assumption, the same in every country and
    year, well below one) is not taken: Eurostat's refinery transformation losses are
    0.5-0.7 % of the input (EU27 2019-2023, ``nrg_bal_c`` transformation input vs output of
    refineries), so PatEx's loss mostly repeats the own oil (4.5 % of the refinery intake
    in Eurostat 2021). Each MWh of crude is therefore one MWh of PatEx's gross output, and
    the intensities are per MWh of that output.
    """
    output = balance["output"]
    if output <= 0:
        return pd.Series(0.0, index=["own oil", "gas", "electricity", "heat"])
    dropped = balance.reindex(DROPPED).sum()
    if dropped > DROP_TOLERANCE * output:
        raise ValueError(
            f"PatEx refinery own use of {DROPPED} = {dropped:.3f} TWh, above "
            f"{DROP_TOLERANCE:.0e} of the output: the run has no input for it"
        )
    return pd.Series(
        {
            "own oil": balance["own oil"] / output,
            "gas": balance.reindex(GAS_ITEMS).sum() / output,
            "electricity": balance["electricity"] / output,
            "heat": balance["heat"] / output,
        }
    )
