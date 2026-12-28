"""The two modules whose null simulation showed non-uniform P values say so where the user looks.

The platform's null-calibration run (docs/validation/null_calibration.md) found the per-feature
values of differential prevalence calibrated at 0.05 but not uniform over their range, and the
hypergeometric P values of metabolite class enrichment conservative with few features. Neither
module is an approximation, so the engine notice never fired for them; a reader of a result had
no way to know. These tests pin the three places that now carry the calibration: the result's
statistics block, the registry constraint and the method database.
"""
import numpy as np
import pandas as pd
import pytest

from app.agent.module_registry import MODULE_REGISTRY
from app.services.differential_prevalence import CALIBRATION_NOTE as PREV_NOTE, run_differential_prevalence
from app.services.metabolite_enrichment import CALIBRATION_NOTE as ENR_NOTE, run_metabolite_class_enrichment

ENRICHMENT_BACKGROUND = [f"M{i:03d}" for i in range(60)]
ENRICHMENT_ANNOTATION = {f: f"C{i // 10}" for i, f in enumerate(ENRICHMENT_BACKGROUND)}


def _prevalence_tables(n=40, seed=0):
    rng = np.random.default_rng(seed)
    present = (rng.random((12, n)) < 0.5).astype(float)
    df = pd.DataFrame(present, index=[f"f{i}" for i in range(12)], columns=[f"s{j}" for j in range(n)])
    meta = pd.DataFrame({"grp": ["A"] * (n // 2) + ["B"] * (n // 2)}, index=df.columns)
    return df, meta


def test_differential_prevalence_carries_its_calibration_note():
    df, meta = _prevalence_tables()
    out = run_differential_prevalence(df, meta, group_column="grp", n_draws=400)
    note = out["statistics"]["calibration_note"]
    assert note == PREV_NOTE
    assert note.startswith("Calibration note:")
    assert "posterior tail probabilities" in note and "not frequentist P values" in note
    # the figures of the calibration run of record, not rounded differently from it
    assert "4.9% of features fell below 0.05" in note and "KS D = 0.10" in note


def test_metabolite_class_enrichment_carries_its_calibration_note():
    sig = ["M005", "M017", "M022", "M031", "M044", "M052"]
    out = run_metabolite_class_enrichment(sig, background_features=ENRICHMENT_BACKGROUND,
                                          annotation=ENRICHMENT_ANNOTATION)
    note = out["statistics"]["calibration_note"]
    assert note == ENR_NOTE
    assert note.startswith("Calibration note:")
    assert "conservative" in note and "under-calls" in note
    assert "2.0% of class P values fell below 0.05" in note


def test_the_registry_states_each_calibration_as_a_constraint():
    prev = MODULE_REGISTRY["differential_prevalence"].constraints
    enr = MODULE_REGISTRY["metabolite_class_enrichment"].constraints
    assert any("posterior tail probabilities" in c and "calibration note" in c for c in prev)
    assert any("conservative" in c and "calibration note" in c for c in enr)


def test_the_method_database_carries_the_same_cautions():
    try:
        import yaml
    except ImportError:  # pragma: no cover
        pytest.skip("PyYAML is not installed")
    from pathlib import Path
    db = yaml.safe_load((Path(__file__).resolve().parents[1] / "app" / "knowledge" / "method_db.yaml").read_text())
    assert any("posterior tail probabilities" in c for c in db["differential_prevalence"]["cautions"])
    assert any("conservative" in c for c in db["metabolite_class_enrichment"]["cautions"])
