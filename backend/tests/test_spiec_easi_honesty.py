"""SPIEC-EASI when the R package is absent, which is every fresh image.

The image installs its R packages against Bioconductor 3.20, where SpiecEasi
has no build (``docker/install_r_packages.R`` lists it as optional), so the
``spiec_easi`` module always runs the platform's Python implementation there.
Two things were wrong with that. The result said so only through
``r_engine_used: false``, and ``method="slr"``, offered by the module's own
parameter spec, silently ran the graphical lasso under the slr name, because
the Python path took every method other than "mb" as glasso.
"""
import numpy as np
import pandas as pd
import pytest

from app.agent.module_registry import MODULE_REGISTRY
from app.services import spiec_easi as spiec


def _table(n_features=8, n_samples=30, seed=0):
    """Counts for which the first two features share a latent factor."""
    rng = np.random.default_rng(seed)
    latent = rng.normal(size=(1, n_samples))
    values = rng.normal(size=(n_features, n_samples))
    values[:2] += 0.8 * latent
    return pd.DataFrame(
        np.exp(values) * 100,
        index=[f"otu{i}" for i in range(n_features)],
        columns=[f"s{j}" for j in range(n_samples)],
    )


@pytest.fixture
def r_without_spiec(monkeypatch):
    """The state of every fresh image: rpy2 is there, the R package is not."""
    monkeypatch.setattr(spiec, "R_AVAILABLE", True)
    monkeypatch.setattr(spiec, "R_SPIECEASI_AVAILABLE", False)


@pytest.fixture
def r_with_spiec(monkeypatch):
    monkeypatch.setattr(spiec, "R_AVAILABLE", True)
    monkeypatch.setattr(spiec, "R_SPIECEASI_AVAILABLE", True)


def _failing_r_call(*args):
    raise RuntimeError("pulsar failed")


# ---- what computed the result

def test_without_the_r_package_the_result_names_the_python_engine(r_without_spiec):
    out = spiec.run_spiec_easi(_table(), method="mb", nlambda=6, rep_num=3)
    assert out["r_engine_used"] is False
    assert out["engine"] == "python::spiec-easi"
    assert out["method"] == "mb"
    assert len(out["adjacency_matrix"]) == 8


def test_without_rpy2_at_all_the_module_runs_and_says_so(monkeypatch):
    monkeypatch.setattr(spiec, "R_AVAILABLE", False)
    out = spiec.run_spiec_easi(_table(), method="glasso", nlambda=6, rep_num=3)
    assert out["engine"] == "python::spiec-easi" and out["r_engine_used"] is False


def test_with_the_r_package_the_result_names_the_r_engine(r_with_spiec, monkeypatch):
    monkeypatch.setattr(spiec, "_run_spiec_easi_r", lambda df, method, *a: {"method": method, "adjacency_matrix": {}})
    out = spiec.run_spiec_easi(_table(), method="slr")
    assert out["engine"] == "R::SpiecEasi" and out["r_engine_used"] is True
    assert out["method"] == "slr"


def test_mb_still_falls_back_to_python_when_the_r_call_fails(r_with_spiec, monkeypatch):
    monkeypatch.setattr(spiec, "_run_spiec_easi_r", _failing_r_call)
    out = spiec.run_spiec_easi(_table(), method="mb", nlambda=6, rep_num=3)
    assert out["engine"] == "python::spiec-easi"


# ---- methods the Python implementation does not have

@pytest.mark.parametrize("written", ["slr", "SLR", " slr "])
def test_slr_is_refused_without_the_r_package_instead_of_running_glasso(r_without_spiec, written):
    with pytest.raises(ValueError, match="Use 'mb' or 'glasso'"):
        spiec.run_spiec_easi(_table(), method=written, nlambda=6, rep_num=3)


def test_slr_is_not_handed_to_python_when_the_r_call_fails(r_with_spiec, monkeypatch):
    monkeypatch.setattr(spiec, "_run_spiec_easi_r", _failing_r_call)
    with pytest.raises(ValueError, match="pulsar failed.*Use 'mb' or 'glasso'"):
        spiec.run_spiec_easi(_table(), method="slr")


def test_a_misspelt_method_is_refused_rather_than_run_as_glasso(r_without_spiec):
    with pytest.raises(ValueError, match="'glsso'"):
        spiec.run_spiec_easi(_table(), method="glsso", nlambda=6, rep_num=3)


@pytest.mark.parametrize("written, stored", [("MB", "mb"), (" Glasso ", "glasso")])
def test_the_method_name_is_matched_without_case_or_padding(r_without_spiec, written, stored):
    out = spiec.run_spiec_easi(_table(), method=written, nlambda=6, rep_num=3)
    assert out["method"] == stored


def test_the_agent_reaches_the_refusal_through_the_module_function(r_without_spiec):
    from app.agent.executor import _get_module_function

    run = _get_module_function("spiec_easi")
    with pytest.raises(ValueError, match="Use 'mb' or 'glasso'"):
        run(_table(), method="slr", nlambda=6, rep_num=3)
    out = run(_table(), method="mb", nlambda=6, rep_num=3)
    assert out["engine"] == "python::spiec-easi"


# ---- what the Agent states before anything runs

def test_the_module_spec_says_which_methods_need_r_and_what_runs_without_the_package():
    spec = MODULE_REGISTRY["spiec_easi"]
    assert "'slr'" in spec.parameters["method"]["description"]
    constraints = " ".join(spec.constraints)
    assert "Bioconductor 3.20" in constraints and "not the SpiecEasi package" in constraints
    assert spec.fidelity == "reimplementation"
    assert "python::spiec-easi" in spec.fidelity_note


def test_the_step_summary_carries_the_engine_so_the_agent_page_shows_it(r_without_spiec):
    from app.agent.executor import WorkflowExecutor

    out = spiec.run_spiec_easi(_table(), method="mb", nlambda=6, rep_num=3)
    stats = WorkflowExecutor()._summarize_result(out)["statistics"]
    assert stats["engine"] == "python::spiec-easi"
    assert stats["r_engine_used"] is False
    assert stats["method"] == "mb"
