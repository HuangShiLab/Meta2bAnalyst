"""The Agent page shows a step through its summary alone.

``WorkflowExecutor._summarize_result`` copies a whitelist of scalar keys and
the module's own ``statistics`` dict into that summary. Modules that state
what computed the result anywhere else - a top-level ``engine`` or
``is_approximation``, or the ``provenance`` record the multi-omics modules
attach (``engine_record``: engine, fidelity, reference, note) - produced a
card indistinguishable from the published software's: an approximation and
the real method read the same on screen.
"""
import pytest

from app.agent.executor import WorkflowExecutor
from app.services.multiomics_common import FIDELITY_REIMPLEMENTATION, engine_record


def _summary(result):
    """The statistics of a step summary; empty when nothing was worth a card."""
    return WorkflowExecutor()._summarize_result(result).get("statistics", {})


def test_a_top_level_engine_is_shown():
    stats = _summary({"method": "mb", "engine": "python::spiec-easi", "r_engine_used": False,
                      "adjacency_matrix": {"otu0": {"otu1": 0.0}}})
    assert stats["engine"] == "python::spiec-easi"
    assert stats["r_engine_used"] is False
    assert stats["method"] == "mb"
    assert "adjacency_matrix" not in stats


@pytest.mark.parametrize("flag", [True, False])
def test_an_approximation_flag_is_shown_whichever_way_it_points(flag):
    assert _summary({"is_approximation": flag})["is_approximation"] is flag


def test_the_provenance_record_is_shown_but_not_its_note():
    result = {
        "n_samples": 40,
        "provenance": engine_record("python::mmvec-numpy", FIDELITY_REIMPLEMENTATION,
                                    "biocore/mmvec model", "a long note " * 20),
    }
    stats = _summary(result)
    assert stats["engine"] == "python::mmvec-numpy"
    assert stats["fidelity"] == FIDELITY_REIMPLEMENTATION
    assert stats["reference"] == "biocore/mmvec model"
    assert stats["n_samples"] == 40
    assert "note" not in stats and "provenance" not in stats


def test_a_provenance_sentence_is_left_out_of_the_card():
    """envfit and metabolite enrichment state their provenance as a sentence."""
    stats = _summary({"r_squared": 0.5,
                      "provenance": "envfit-style vector fitting (pure Python), NOT the R implementation"})
    assert stats == {"r_squared": 0.5}


def test_what_the_module_wrote_in_its_statistics_is_not_overwritten():
    result = {"statistics": {"engine": "R::WGCNA::blockwiseModules", "n_modules": 3},
              "engine": "something else"}
    stats = _summary(result)
    assert stats["engine"] == "R::WGCNA::blockwiseModules" and stats["n_modules"] == 3


def test_a_result_that_states_no_engine_gets_no_engine_row():
    assert "engine" not in _summary({"pvalue": 0.2})


def test_a_nested_or_empty_value_is_not_turned_into_a_row():
    assert "engine" not in _summary({"engine": {"name": "R::x"}})
    stats = _summary({"provenance": engine_record("R::x", "", "")})
    assert stats == {"engine": "R::x"}
