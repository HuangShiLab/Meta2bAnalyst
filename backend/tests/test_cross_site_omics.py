"""Cross-site/cross-omics statistics (Zhang et al. 2026 framework)."""
import asyncio

import numpy as np
import pandas as pd
import pytest

from app.services.cross_site_omics import (
    db_permanova,
    cross_site_explained_variance,
    cross_omics_gbdt_screen,
    cross_site_correlation_network,
    cross_site_concordance,
)

RNG = np.random.default_rng(7)
N = 60


def _frame(data, prefix_rows="S", cols=None):
    return pd.DataFrame(data, index=[f"{prefix_rows}{i}" for i in range(len(data))],
                        columns=cols)


class TestDbPermanova:
    def test_strong_predictor_detected(self):
        x = RNG.normal(size=N)
        # target distance fully driven by x
        target = _frame(np.column_stack([x, x * 0.5 + RNG.normal(scale=0.01, size=N)]),
                        cols=["t1", "t2"])
        from app.services.cross_site_omics import _euclidean_dist
        res = db_permanova(_frame(x.reshape(-1, 1), cols=["driver"]), _euclidean_dist(target),
                           n_perm=199)
        term = res["terms"][0]
        assert term["pvalue"] < 0.05
        assert term["r2"] > 0.5

    def test_noise_predictor_not_significant(self):
        x = RNG.normal(size=N)
        target = _frame(RNG.normal(size=(N, 3)), cols=["a", "b", "c"])
        from app.services.cross_site_omics import _euclidean_dist
        res = db_permanova(_frame(x.reshape(-1, 1), cols=["noise"]), _euclidean_dist(target),
                           n_perm=199)
        assert res["terms"][0]["pvalue"] > 0.05


class TestCrossSiteExplainedVariance:
    def test_signal_site_outranks_noise_site(self):
        driver = RNG.normal(size=N)
        target = _frame(np.column_stack([driver + RNG.normal(scale=0.3, size=N),
                                         RNG.normal(size=N)]), cols=["m1", "m2"])
        sites = {
            "gut": _frame(np.column_stack([driver, RNG.normal(size=N)]), cols=["g1", "g2"]),
            "oral": _frame(RNG.normal(size=(N, 2)), cols=["o1", "o2"]),
        }
        out = cross_site_explained_variance(sites, target, n_perm=99)
        gut = out["sites"]["gut"]
        oral = out["sites"]["oral"]
        assert gut["n_significant"] >= 1
        assert gut["cumulative_r2"] > oral["cumulative_r2"]
        sig_feats = [d["feature"] for d in gut["per_feature"] if d["pvalue"] < 0.05]
        assert "g1" in sig_feats


class TestGbdtScreen:
    def test_recovers_driver_feature(self):
        x1 = RNG.normal(size=N)
        x2 = RNG.normal(size=N)
        # nonlinear response: GBDT should capture it
        y = (x1 > 0).astype(float) * 2.0 + RNG.normal(scale=0.2, size=N)
        feats = _frame(np.column_stack([x1, x2]), cols=["driver", "noise"])
        target = _frame(y.reshape(-1, 1), cols=["met1"])
        out = cross_omics_gbdt_screen(feats, target, n_bootstrap=4, cv_folds=3, seed=1)
        assert out["n_targets_modelled"] == 1
        res = out["results"][0]
        assert res["mean_r2"] > 0.3
        top_feats = [f["feature"] for f in res["top_features"]]
        assert "driver" in top_feats

    def test_constant_target_skipped(self):
        feats = _frame(RNG.normal(size=(N, 2)), cols=["a", "b"])
        target = _frame(np.ones((N, 1)), cols=["const"])
        out = cross_omics_gbdt_screen(feats, target, n_bootstrap=2, cv_folds=3)
        assert out["n_targets_modelled"] == 0


class TestCorrelationNetwork:
    def test_shared_target_detected(self):
        g = RNG.normal(size=N)
        o = g * 0.8 + RNG.normal(scale=0.2, size=N)   # oral correlates with gut
        met = g * 0.9 + RNG.normal(scale=0.1, size=N)  # metabolite driven by both
        sites = {
            "gut": _frame(g.reshape(-1, 1), cols=["Genu"]),
            "oral": _frame(o.reshape(-1, 1), cols=["Ora"]),
        }
        target = _frame(met.reshape(-1, 1), cols=["Met1"])
        out = cross_site_correlation_network(sites, target)
        assert out["n_edges"] == 2
        assert out["shared_targets"][0]["target"] == "Met1"
        assert out["shared_targets"][0]["n_sites"] == 2
        assert out["site_hubs"]["gut"][0]["feature"] == "Genu"

    def test_no_signal_no_edges(self):
        sites = {"gut": _frame(RNG.normal(size=(N, 2)), cols=["a", "b"])}
        target = _frame(RNG.normal(size=(N, 2)), cols=["m1", "m2"])
        out = cross_site_correlation_network(sites, target, r_threshold=0.9)
        assert out["n_edges"] == 0


class TestConcordance:
    def _metadata(self, n=N):
        grp = ["ctrl"] * (n // 2) + ["disease"] * (n // 2)
        return pd.DataFrame({"group": grp}, index=[f"S{i}" for i in range(n)])

    def test_concordant_feature_flagged(self):
        half = N // 2
        up = np.concatenate([RNG.normal(0, 0.5, half), RNG.normal(2, 0.5, half)])
        tables = {
            "gut": _frame(up.reshape(-1, 1), cols=["F1"]),
            "oral": _frame((up * 1.2).reshape(-1, 1), cols=["F1"]),
        }
        out = cross_site_concordance(tables, self._metadata(), "group", min_sites=2)
        assert len(out["concordant_features"]) == 1
        c = out["concordant_features"][0]
        assert c["feature"] == "F1"
        assert c["concordant_direction"] is True
        assert set(c["layers"]) == {"gut", "oral"}

    def test_discordant_direction_reported_not_concordant(self):
        half = N // 2
        up = np.concatenate([RNG.normal(0, 0.5, half), RNG.normal(2, 0.5, half)])
        tables = {
            "gut": _frame(up.reshape(-1, 1), cols=["F1"]),
            "oral": _frame((-up).reshape(-1, 1), cols=["F1"]),
        }
        out = cross_site_concordance(tables, self._metadata(), "group", min_sites=2)
        assert out["concordant_features"][0]["concordant_direction"] is False

    def test_min_sites_filters(self):
        half = N // 2
        up = np.concatenate([RNG.normal(0, 0.5, half), RNG.normal(2, 0.5, half)])
        noise = RNG.normal(size=N)
        tables = {
            "gut": _frame(up.reshape(-1, 1), cols=["F1"]),
            "oral": _frame(noise.reshape(-1, 1), cols=["F1"]),
        }
        out = cross_site_concordance(tables, self._metadata(), "group", min_sites=2)
        assert out["concordant_features"] == []

    def test_requires_two_groups(self):
        md = pd.DataFrame({"group": ["a"] * 5}, index=[f"S{i}" for i in range(5)])
        tables = {"gut": _frame(RNG.normal(size=(5, 1)), cols=["x"])}
        with pytest.raises(ValueError, match="exactly 2 levels"):
            cross_site_concordance(tables, md, "group")


class TestExecutorWiring:
    """The four cross-site modules must be registered and executable through
    the agent executor's module-function table."""

    def _session_data(self):
        n_subj, visits = 20, 2
        rows, meta = [], []
        for s in range(n_subj):
            for site in ("gut", "oral"):
                for v in range(visits):
                    rows.append(f"S{s}_{site}_{v}")
                    meta.append({"subject": f"subj{s}", "site": site,
                                 "group": "case" if s % 2 else "ctrl"})
        driver = RNG.normal(size=n_subj)
        mb = np.column_stack([
            np.repeat(driver, 4) + RNG.normal(scale=0.2, size=len(rows)),
            RNG.normal(size=len(rows)),
        ])
        met = np.column_stack([
            np.repeat(driver, 2) + RNG.normal(scale=0.3, size=n_subj * 2),
        ])
        met_rows = [f"S{s}_plasma_{v}" for s in range(n_subj) for v in range(visits)]
        met_meta = pd.DataFrame(
            {"subject": [f"subj{s}" for s in range(n_subj) for v in range(visits)],
             "group": ["case" if s % 2 else "ctrl" for s in range(n_subj) for v in range(visits)]},
            index=met_rows)
        microbiome = pd.DataFrame(mb.T, columns=rows, index=["gA", "gB"])     # features x samples
        metabolome = pd.DataFrame(met.T, columns=met_rows, index=["m1"])
        metadata = pd.concat([
            pd.DataFrame(meta, index=rows),
            met_meta,
        ])
        return microbiome, metabolome, metadata

    def test_modules_registered(self):
        from app.agent.module_registry import MODULE_REGISTRY
        for m in ("cross_site_permanova", "cross_omics_gbdt",
                  "cross_site_network", "cross_site_concordance"):
            assert m in MODULE_REGISTRY, m

    def test_executor_functions_exist(self):
        from app.agent.executor import _get_module_function
        for m in ("cross_site_permanova", "cross_omics_gbdt",
                  "cross_site_network", "cross_site_concordance"):
            assert callable(_get_module_function(m)), m

    def test_concordance_end_to_end(self):
        from app.agent.executor import _get_module_function
        mb, met, md = self._session_data()
        fn = _get_module_function("cross_site_concordance")
        out = fn(mb, df2=met, metadata_df=md, group_column="group", min_sites=2)
        assert "concordant_features" in out

    def test_network_end_to_end(self):
        from app.agent.executor import _get_module_function
        mb, met, md = self._session_data()
        fn = _get_module_function("cross_site_network")
        out = fn(mb, df2=met, metadata_df=md, r_threshold=0.3)
        assert "site_hubs" in out and "shared_targets" in out

    def test_permanova_end_to_end(self):
        from app.agent.executor import _get_module_function
        mb, met, md = self._session_data()
        fn = _get_module_function("cross_site_permanova")
        out = fn(mb, df2=met, metadata_df=md, n_permutations=49)
        assert "sites" in out and "gut" in out["sites"]

    def test_gbdt_end_to_end(self):
        from app.agent.executor import _get_module_function
        mb, met, md = self._session_data()
        fn = _get_module_function("cross_omics_gbdt")
        out = fn(mb, df2=met, metadata_df=md, n_bootstrap=2, cv_folds=3)
        assert "results" in out


def _single_site_session():
    """One body site, clinical metadata in the iPOP style: no column names a
    site, and several low-cardinality columns (Condition, Gender, Group) that
    the old detector took for one."""
    n = 24
    rows = [f"S{i:02d}" for i in range(n)]
    mb = pd.DataFrame(RNG.normal(size=(5, n)), index=[f"g{i}" for i in range(5)], columns=rows)
    met = pd.DataFrame(RNG.normal(size=(4, n)), index=[f"m{i}" for i in range(4)], columns=rows)
    md = pd.DataFrame({"Host_ID": [f"P{i % 8}" for i in range(n)],
                       "Group": ["Healthy" if (i % 8) < 4 else "Non-healthy" for i in range(n)],
                       "Condition": ["Healthy"] * 12 + ["Infection"] * 6 + ["Immunization"] * 6,
                       "Gender": ["F", "M"] * 12}, index=rows)
    return mb, met, md


class TestSiteColumnIsNeverGuessed:
    """The site column used to be auto-detected as "the first column with 2 to
    10 distinct values". On a single-site session with clinical metadata that
    is the disease condition: cross_site_permanova answered with "sites" called
    Healthy / Infection / Immunization (iPOP example, 2026-12-25)."""

    def test_the_detector_reads_names_only(self):
        from app.services.multisite_analysis import _detect_site_column

        _, _, md = _single_site_session()
        assert _detect_site_column(md) is None
        assert _detect_site_column(md.rename(columns={"Condition": "Body_Site"})) == "Body_Site"
        assert _detect_site_column(md.rename(columns={"Condition": "sampling site"})) == "sampling site"
        assert _detect_site_column(md.rename(columns={"Gender": "Cohort"})) == "Cohort"
        # the same vocabulary the Multi-site page treats as site-like
        for name in ("Position", "Plaque", "Tissue", "SampleType", "sample_type", "BODY SITE"):
            assert _detect_site_column(md.rename(columns={"Gender": name})) == name, name
        assert _detect_site_column(pd.DataFrame(index=["a"])) is None

    def test_cross_site_modules_refuse_on_one_site_and_list_the_columns(self):
        from app.agent.executor import _get_module_function

        mb, met, md = _single_site_session()
        for module in ("cross_site_permanova", "cross_site_network"):
            with pytest.raises(ValueError) as excinfo:
                _get_module_function(module)(mb, df2=met, metadata_df=md, subject_column="Host_ID",
                                             n_permutations=9)
            message = str(excinfo.value)
            assert message.startswith(f"{module} compares body sites, and nothing in this session's metadata")
            assert "Pass site_column" in message
            assert "Metadata columns: Host_ID, Group, Condition, Gender." in message
            assert "Healthy" not in message.replace("Healthy, Non-healthy", "")  # no "site" called Healthy

    def test_a_site_column_with_one_level_refuses(self):
        from app.agent.executor import _get_module_function

        mb, met, md = _single_site_session()
        md["Site"] = "gut"
        for module in ("cross_site_permanova", "cross_site_network"):
            with pytest.raises(ValueError, match=f"{module} compares body sites, but the site column 'Site' holds a single level"):
                _get_module_function(module)(mb, df2=met, metadata_df=md, subject_column="Host_ID", n_permutations=9)
        # named or detected makes no difference when it holds two sites
        md["Site"] = ["gut"] * 12 + ["nasal"] * 12
        for kw in ({}, {"site_column": "Site"}):
            out = _get_module_function("cross_site_permanova")(mb, df2=met, metadata_df=md, subject_column="Host_ID",
                                                               n_permutations=9, **kw)
            assert sorted(out["sites"]) == ["gut", "nasal"]

    def test_concordance_needs_two_layers_and_names_them(self):
        from app.agent.executor import _get_module_function

        mb, met, md = _single_site_session()
        run = _get_module_function("cross_site_concordance")
        with pytest.raises(ValueError, match=r"cross_site_concordance compares layers .*this session has 1 \(microbiome\)"):
            run(mb, metadata_df=md, group_column="Group", subject_column="Host_ID")
        out = run(mb, df2=met, metadata_df=md, group_column="Group", subject_column="Host_ID")
        assert sorted(out["n_features_tested_per_layer"]) == ["metabolome", "microbiome"]

    def test_concordance_refuses_a_visit_level_group_label(self):
        from app.agent.executor import _get_module_function

        mb, met, md = _single_site_session()
        md["Group"] = ["Healthy"] * 12 + ["Non-healthy"] * 12          # by visit, as in the iPOP metadata
        run = _get_module_function("cross_site_concordance")
        with pytest.raises(ValueError) as excinfo:
            run(mb, df2=met, metadata_df=md, group_column="Group", subject_column="Host_ID")
        message = str(excinfo.value)
        assert "'Group' takes different values within 8 of 8 participants" in message
        assert "Host_ID P0: Healthy, Non-healthy" in message and "one visit per participant" in message
        with pytest.raises(ValueError, match="subject column 'Host' is not in the metadata"):
            run(mb, df2=met, metadata_df=md, group_column="Group", subject_column="Host")
        # one visit per participant, each with the label of its group: the way out the message names
        one_visit = md.iloc[[0, 1, 2, 3, 12, 13, 14, 15]]
        out = run(mb[one_visit.index], df2=met[one_visit.index], metadata_df=one_visit, group_column="Group",
                  subject_column="Host_ID")
        assert "concordant_features" in out
        # a per-participant label is the other way out
        md["IR_IS"] = ["IR" if (i % 8) < 4 else "IS" for i in range(24)]
        assert "concordant_features" in run(mb, df2=met, metadata_df=md, group_column="IR_IS", subject_column="Host_ID")

    def test_the_refusal_is_not_repaired_away(self):
        from app.agent.executor import WorkflowExecutor, _get_module_function

        mb, met, md = _single_site_session()
        with pytest.raises(ValueError) as excinfo:
            _get_module_function("cross_site_permanova")(mb, df2=met, metadata_df=md, subject_column="Host_ID",
                                                         site_column=None)
        message = str(excinfo.value).lower()
        assert not any(marker in message for marker in WorkflowExecutor._REPAIRABLE_MARKERS), message

    def test_the_multi_site_pages_do_not_guess_either(self):
        from app.services.multisite_analysis import run_multisite_pcoa, run_multisite_permanova

        mb, _, md = _single_site_session()
        for run in (run_multisite_pcoa, run_multisite_permanova):
            with pytest.raises(ValueError, match="No site column found"):
                run(mb.T, md)


class TestConcordanceGetsTheMetabolome:
    def test_a_plan_step_hands_over_the_second_omics_layer(self):
        # cross_site_concordance is registered with the metabolome as optional; the
        # executor never passed it, so a single-site session with a metabolome was
        # handed the microbiome alone (and refused for having one layer)
        from app.agent.executor import ExecutionPlan, PlanStep, WorkflowExecutor

        mb, met, md = _single_site_session()
        md["IR_IS"] = ["IR" if (i % 8) < 4 else "IS" for i in range(len(md))]
        ex = WorkflowExecutor(session_id="concordance-wiring")
        ex.set_session_data(mb, met, md)
        plan = ExecutionPlan(query="q", steps=[PlanStep(
            id="s1", module="cross_site_concordance",
            params={"group_column": "IR_IS", "subject_column": "Host_ID"}, depends_on=[])])

        async def run():
            last = None
            async for ev in ex.execute(plan):
                if ev.step_id == "s1":
                    last = ev
            return last

        last = asyncio.run(run())
        assert last is not None and last.event_type == "step_complete", getattr(last, "payload", None)
