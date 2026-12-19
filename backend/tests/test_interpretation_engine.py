"""Interpretation engine narrative correctness (module counting, key aliases)."""
from app.services.interpretation_engine import EnhancedInterpreter


class TestIntegratedNarrative:
    def test_counts_frontend_style_results_without_status(self):
        """Frontend sends bare {"result_data": ...} entries; the narrative must
        not report '0 analytical modules'."""
        interp = EnhancedInterpreter().interpret_full(
            all_results={
                "alpha": {"result_data": {"significant": False}},
                "permanova": {"result_data": {"pvalue": 0.02, "significant": True}},
                "lefse": {"result_data": {"n_significant": 2}},
            },
            use_llm=False,
        )
        assert "3 analytical modules" in interp.integrated_narrative

    def test_alpha_key_alias(self):
        """The 'alpha' analysis-type key must feed the alpha-diversity story."""
        interp = EnhancedInterpreter().interpret_full(
            all_results={
                "alpha": {"result_data": {
                    "group_statistics": {"shannon": {"statistical_test": {
                        "pvalue": 0.31, "significant": False}}},
                }},
            },
            use_llm=False,
        )
        assert "Shannon" in interp.integrated_narrative

    def test_llm_off_is_never_enhanced(self):
        interp = EnhancedInterpreter().interpret_full(
            all_results={"permanova": {"result_data": {"pvalue": 0.02}}},
            use_llm=False,
        )
        assert interp.llm_enhanced is False
        assert interp.llm_model is None


class TestModuleMethodCaveats:
    """Agent steps carry a ``module`` field; when that module has a
    knowledge-base entry (method_db.yaml), its two leading cautions reach the
    interpretation - "predicted values are not measurements" must not live
    only inside the module's own result."""

    def test_module_caveats_reach_the_interpretation(self):
        interp = EnhancedInterpreter().interpret_full(
            all_results={
                "step18_mmvec": {"module": "mmvec", "result_data": {"ranks": {"g__A": {}}}},
                "step4_diablo": {"module": "diablo", "result_data": {
                    "engine": "R::mixOmics::block.splsda"}},
            },
            use_llm=False,
        )
        assert any(c.startswith("[mmvec]") and "not p-values" in c for c in interp.caveats)
        assert any(c.startswith("[diablo]") and "mixOmics" in c for c in interp.caveats)

    def test_a_mapped_or_unknown_module_is_not_repeated(self):
        interp = EnhancedInterpreter().interpret_full(
            all_results={
                "step7_permanova_mb": {"module": "permanova", "result_data": {"pvalue": 0.3}},
                "step8_permanova_met": {"module": "permanova", "result_data": {"pvalue": 0.4}},
                "step9_heatmap": {"module": "heatmap", "result_data": {"x": 1}},
            },
            use_llm=False,
        )
        # the legacy analysis-type map already covers permanova: once, not twice
        assert len([c for c in interp.caveats if c.startswith("[permanova]")]) <= 2
        assert not [c for c in interp.caveats if c.startswith("[heatmap]")]

    def test_every_protocol_module_has_a_knowledge_base_entry(self):
        from app.knowledge import lookup_method
        from app.agent.protocols import get_protocol

        for step in get_protocol()["steps"]:
            for module in step["modules"]:
                assert lookup_method(module) is not None, module
