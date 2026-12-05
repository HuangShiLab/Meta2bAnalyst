"""Regression: permanova_strata must actually use vegan::adonis2 when R is
available (claims audit, 2026-12-05).

The R path historically crashed at result extraction — an active
``localconverter`` applies ``rpy2py`` at call-return time (rpy2 >= 3.5), so
the returned named list arrived as an ``OrderedDict`` without ``.rx2``, and
every real run silently degraded to the skbio Python fallback. This test
pins the R engine so that regression is impossible to miss.
"""
import numpy as np
import pandas as pd
import pytest

from app.services.r_analysis import R_AVAILABLE, rpackage_available

pytestmark = pytest.mark.skipif(
    not R_AVAILABLE or not rpackage_available("vegan"),
    reason="rpy2/R with vegan not installed in this environment",
)


def _data(seed: int = 42):
    rng = np.random.default_rng(seed)
    mb = pd.DataFrame(rng.poisson(50, (30, 24)).astype(float),
                      index=[f"g{i}" for i in range(30)],
                      columns=[f"S{j}" for j in range(24)])
    md = pd.DataFrame({"Group": ["A", "B"] * 12,
                       "subject": [f"P{i % 8}" for i in range(24)]},
                      index=mb.columns)
    return mb, md


class TestPermanovaREngine:
    def test_no_strata_uses_vegan(self):
        from app.services.permanova_strata import run_permanova_strata
        mb, md = _data()
        r = run_permanova_strata(mb, metadata_df=md, group_column="Group")
        assert r["statistics"]["engine"] == "R::vegan::adonis2"
        assert isinstance(r["statistics"]["pvalue"], float)

    def test_strata_uses_vegan(self):
        from app.services.permanova_strata import run_permanova_strata
        mb, md = _data(seed=7)
        r = run_permanova_strata(mb, metadata_df=md, group_column="Group",
                                 strata_column="subject")
        assert r["statistics"]["engine"] == "R::vegan::adonis2"
        assert r["statistics"]["strata_column"] == "subject"
