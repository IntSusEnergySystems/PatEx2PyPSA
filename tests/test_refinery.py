"""PatEx refinery balance and own use per MWh refined (``patex.refinery_own_use``)."""

import pandas as pd
import pytest

from patex_pypsa.emissions import REFINERY_EMISSIONS, REFINERY_OUTPUT
from patex_pypsa.refinery import SANKEY, refinery_balance, refinery_intensities


def _tables(hydrogen=0.0):
    own = {
        "liquid-ff": 30.0,
        "liquid-bio": 1.0,
        "gaseous-ff": 20.0,
        "gaseous-bio": 60.0,
        "gaseous-synfuels": 10.0,
        "electricity": 14.0,
        "heat": 7.0,
        "hydrogen": hydrogen,
    }
    rows = [("consumption-energy-branch", "refineries-fec", k, v) for k, v in own.items()]
    rows += [
        ("transformation-input", "refineries", "liquid-ff-crude", 1800.0),
        # other flows of the same labels must not count
        ("consumption-energy-branch", "CO-BF-fec", "gaseous-ff", 99.0),
        ("fec", "ind-fec", "liquid-ff", 99.0),
    ]
    sankey = pd.DataFrame(rows, columns=["source", "target", "label", SANKEY])
    sankey = pd.concat([sankey.assign(Country=c, Years=2040, **{SANKEY: sankey[SANKEY] / 2})
                        for c in ("BE", "NL")])
    production = pd.DataFrame(
        {
            "Country": ["BE", "NL", "BE"],
            "Years": [2040] * 3,
            "way-of-production": ["refineries-oil", "refineries-oil", "refineries-gas"],
            "energy-carrier": ["liquid", "liquid", "gaseous"],
            REFINERY_OUTPUT: [800.0, 950.0, 5.0],
        }
    )
    emissions = pd.DataFrame(
        {
            "Country": ["BE", "BE", "NL"],
            "Years": [2040] * 3,
            "emissions-or-capture": ["emissions", "CCS", "emissions"],
            "module": ["elc"] * 3,
            "sector": ["refineries"] * 3,
            REFINERY_EMISSIONS: [6.0, -2.0, 7.0],
        }
    )
    return {SANKEY: sankey, REFINERY_OUTPUT: production, REFINERY_EMISSIONS: emissions}


def test_balance_sums_countries_and_keeps_only_refinery_flows():
    b = refinery_balance(_tables(), 2040)
    assert b["crude"] == pytest.approx(1800.0)
    assert b["output"] == pytest.approx(1750.0)  # liquids of refineries-oil only
    assert b["own oil"] == pytest.approx(31.0)  # fossil + bio liquids
    assert b["gas fossil"] == pytest.approx(20.0)
    assert b["gas bio"] == pytest.approx(60.0)
    assert b["gas synthetic"] == pytest.approx(10.0)
    assert b["co2"] == pytest.approx(13.0)  # emissions before capture


def test_intensities_per_mwh_of_output():
    i = refinery_intensities(refinery_balance(_tables(), 2040))
    assert i["own oil"] == pytest.approx(31.0 / 1750.0)
    assert i["gas"] == pytest.approx(90.0 / 1750.0)
    assert i["electricity"] == pytest.approx(14.0 / 1750.0)
    assert i["heat"] == pytest.approx(7.0 / 1750.0)


def test_unmapped_or_large_dropped_own_use_fails():
    t = _tables()
    t[SANKEY].loc[t[SANKEY]["label"] == "heat", "label"] = "ammonia"
    with pytest.raises(ValueError, match="unmapped"):
        refinery_balance(t, 2040)
    with pytest.raises(ValueError, match="hydrogen"):
        refinery_intensities(refinery_balance(_tables(hydrogen=10.0), 2040))


def test_no_refinery_left_gives_zero_intensities():
    t = _tables()
    t[REFINERY_OUTPUT][REFINERY_OUTPUT] = 0.0
    t[SANKEY] = t[SANKEY][t[SANKEY]["target"] != "refineries-fec"]
    assert (refinery_intensities(refinery_balance(t, 2040)) == 0).all()
