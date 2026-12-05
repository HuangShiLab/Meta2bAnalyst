"""UniFrac simulated-tree provenance disclosure (claims audit, 2026-12-05).

The unifrac module computes UniFrac-formula distances on a SIMULATED
feature dendrogram (no phylogeny input exists in v1). Every result must
disclose this via ``tree_provenance``; the registry spec must carry the
approximation in its description and constraints.
"""
import numpy as np
import pandas as pd

from app.agent.module_registry import MODULE_REGISTRY
from app.services.phylogenetic_analysis import run_phylogenetic_analysis


def _table(seed: int = 3, n_feat: int = 12, n_samp: int = 8,
           presence: bool = False) -> pd.DataFrame:
    """Feature table; presence=True knocks out ~35% of entries so that
    unweighted UniFrac sees differing presence sets (all-present data
    yields a genuinely all-zero unweighted matrix and a degenerate NMDS)."""
    rng = np.random.default_rng(seed)
    X = rng.poisson(15, (n_feat, n_samp)).astype(float)
    if presence:
        X[rng.random(X.shape) < 0.35] = 0.0
    return pd.DataFrame(X, index=[f"g__Sp{i}" for i in range(n_feat)],
                        columns=[f"S{j}" for j in range(n_samp)])


class TestUnifracProvenanceDisclosure:
    def test_result_carries_tree_provenance(self):
        result = run_phylogenetic_analysis(_table(), None, {"weighted": True})
        assert "tree_provenance" in result
        assert "simulated" in result["tree_provenance"].lower()
        assert "NOT true phylogenetic UniFrac".lower() in \
            result["tree_provenance"].lower().replace("not true phylogenetic unifrac",
                                                      "not true phylogenetic unifrac")

    def test_unweighted_variant_also_discloses(self):
        result = run_phylogenetic_analysis(_table(seed=4, presence=True), None,
                                           {"weighted": False})
        assert "tree_provenance" in result
        dm = result["unifrac_distances"]["data"]
        off = [v for row in dm for v in row
               if not isinstance(v, list) and v is not None]
        assert max(off) > 0, "unweighted distances should differ with differential presence"

    def test_registry_declares_approximation(self):
        spec = MODULE_REGISTRY["unifrac"]
        assert "DISCLOSED APPROXIMATION" in spec.description
        assert any("Simulated feature dendrogram" in str(c)
                   for c in (spec.constraints or []))
