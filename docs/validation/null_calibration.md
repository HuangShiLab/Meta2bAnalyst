# Null calibration of four modules

Run by `scripts/null_calibration.py` of the evidence repository (HuangShiLab/Meta2bAnalyst-paper)
inside the backend container against the real service functions on 2026-12-14; the record is
`results/null_calibration.json` there. Every design draws from a seeded generator, so a re-run
reproduces the figures. Four of the 80 modules have a null simulation; for the others nothing
is known about the behaviour of their P values under the null.

| Module | Design | Type-I at 0.05 | Uniformity of the null P values | What the platform does about it |
|---|---|---|---|---|
| `differential_prevalence` | 200 null replicates x 30 features (20+20 samples, equal prevalence) | 4.9% of features below 0.05; 9.5% of replicates with any feature significant | KS D = 0.1036 over 5,996 values (departing) | the result carries a calibration note and the registry a constraint (since the commit that follows 2c27487): the per-feature values are posterior tail probabilities under a Jeffreys prior, calibrated at 0.05 but not uniform over the range |
| `metabolite_class_enrichment` | 1000 draws of 12 significant from 60 features, 6 balanced classes (no planted enrichment) | 2.0% of class P values below 0.05; global FDR 1.7% | KS D = 0.2765 over 895 values (departing) | calibration note and constraint: with few features the exact hypergeometric P values are conservative, so the test under-calls |
| `envfit` (environmental-vector fitting) | 300 random tables (30 samples x 40 features), 2 random numeric variables, 199 permutations | 4.3% | KS D = 0.0483, p = 0.1173 (not departing) | nothing needed |
| `causal_effect` | 400 cross-sectional and 400 longitudinal-clustered replicates, planted effect 1.5 | 95% interval coverage 95.5% (cross-sectional, WLS with HC1) and 95.8% (clustered); mean estimate 1.6006 and 1.5937 against 1.5 | not applicable (interval coverage) | nothing needed |

## Why the two departures are disclosed rather than "fixed"

`differential_prevalence` reports, per feature, a two-sided posterior tail probability of the
difference between two beta-binomial posteriors (Jeffreys prior). Such a value is not a
frequentist P value and need not be uniform under the null; at the conventional 0.05 level it is
calibrated (4.9% of null features fall below it). `metabolite_class_enrichment`
uses the exact hypergeometric over-representation test; with a small universe the null
distribution of its P values is discrete and conservative, so fewer classes are called than the
nominal rate implies and no anti-conservative behaviour is possible. In both cases the module is
the published procedure, so the platform keeps the procedure and states the calibration where
the user sees it: a `calibration_note` in the result's statistics block, shown by the interface
as an amber note (`EngineNotice`), a constraint in the module registry and a caution in the
method database. `backend/tests/test_null_calibration_disclosure.py` pins the three.

## Exclusions

In design A a feature that is absent from, or present in, every sample of a replicate is
excluded by the module and yields no value; 4 of 6,000 feature-replicate pairs
were excluded that way. In design B one target class per draw is read, and only when the
module's table holds that class's row (895 of 1,000 draws).
