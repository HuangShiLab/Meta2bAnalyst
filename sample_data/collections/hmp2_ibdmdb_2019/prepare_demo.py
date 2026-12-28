#!/usr/bin/env python3
"""Build the browser demo of HMP2/IBDMDB from the files in data/.

The full collection is longitudinal and its two omics layers carry different
sample IDs, which is the right teaching case for design-key pairing but a hard
first click. This demo is the simple cross-section: for every participant, the
first visit at which both a metagenomic and a metabolomic sample exist, one
sample per participant, the same sample ID (the Participant ID) in all three
files.

    python prepare_demo.py [OUT_DIR]      # default: frontend/public/examples/demo/hmp2-ibd-multi-omics

Writes HMP2_species.tsv (MetaPhlAn species rows only: the profile holds every
rank, so keeping them all would count each abundance once per rank),
HMP2_metabolites.tsv (the 2,000 most abundant metabolite features; upstream
gives feature IDs, not compound names) and HMP2_metadata.tsv.
"""
from pathlib import Path
import sys

import pandas as pd

HERE = Path(__file__).parent
DATA = HERE / "data"


def main() -> None:
    out = (Path(sys.argv[1]) if len(sys.argv) > 1
           else HERE.parents[2] / "frontend" / "public" / "examples" / "demo" / "hmp2-ibd-multi-omics")
    out.mkdir(parents=True, exist_ok=True)

    meta = pd.read_csv(DATA / "hmp2_metadata_mgx_mbx.tsv", sep="\t")
    # the metadata disambiguates IDs shared by both layers with a _MGX/_MBX suffix; the tables do not
    meta["External ID"] = (meta["External ID"].astype(str).str.removesuffix("_MGX").str.removesuffix("_MBX"))
    mgx_meta = meta[meta.data_type == "metagenomics"]
    mbx_meta = meta[meta.data_type == "metabolomics"]

    # a (participant, week) key pairs the layers only when each has exactly one sample there
    def unique_keys(frame):
        counts = frame.groupby(["Participant ID", "week_num"])["External ID"].agg(list)
        return {k: v[0] for k, v in counts.items() if len(v) == 1}

    mgx_keys, mbx_keys = unique_keys(mgx_meta), unique_keys(mbx_meta)
    paired = sorted(set(mgx_keys) & set(mbx_keys), key=lambda k: (str(k[0]), k[1]))
    chosen = {}
    for participant, week in paired:  # ascending week: the first paired visit is kept
        chosen.setdefault(participant, (week, mgx_keys[(participant, week)], mbx_keys[(participant, week)]))
    participants = sorted(chosen, key=str)
    print(f"paired (participant, week) keys: {len(paired)}; participants: {len(participants)}")
    print("first paired week:", pd.Series([chosen[p][0] for p in participants]).value_counts().sort_index().to_dict())

    # metadata: one row per participant, from its metagenomics row (both rows share the clinical fields)
    keep = ["diagnosis", "week_num", "site_name", "consent_age", "sex", "race", "Antibiotics", "Age at diagnosis"]
    rows = mgx_meta.set_index("External ID").loc[[chosen[p][1] for p in participants], keep].copy()
    rows.insert(0, "#SampleID", participants)
    rows = rows.rename(columns={"consent_age": "age", "site_name": "site", "Antibiotics": "antibiotics",
                                "Age at diagnosis": "age_at_diagnosis"})
    rows = rows.reset_index(drop=True).set_index("#SampleID")
    for column in ("age", "week_num", "age_at_diagnosis"):  # whole years; missing stays empty
        rows[column] = rows[column].astype("Int64")
    rows.to_csv(out / "HMP2_metadata.tsv", sep="\t")

    tax = pd.read_csv(DATA / "taxonomic_profiles_3.tsv.gz", sep="\t", index_col=0)
    tax.columns = [c.removesuffix("_profile") for c in tax.columns]
    species = tax[tax.index.str.contains(r"\|s__")]
    species = species[[chosen[p][1] for p in participants]]
    species.columns = participants
    assert species.index.is_unique and species.columns.is_unique
    species.index.name = "Microbes"
    species.to_csv(out / "HMP2_species.tsv", sep="\t", float_format="%.6g")

    mbx = pd.read_csv(DATA / "HMP2_metabolomics_top2000.tsv.gz", sep="\t", index_col=0)
    mbx = mbx[[chosen[p][2] for p in participants]]
    mbx.columns = participants
    assert mbx.index.is_unique
    mbx.index.name = "Metabolites"
    mbx.to_csv(out / "HMP2_metabolites.tsv", sep="\t", float_format="%.6g")

    print(f"species {species.shape}, metabolites {mbx.shape}, metadata {rows.shape}")
    print("diagnosis:", rows.diagnosis.value_counts().to_dict())
    print("species column sums: min %.2f max %.2f" % (species.sum(axis=0).min(), species.sum(axis=0).max()))
    print(f"written to {out}")


if __name__ == "__main__":
    main()
