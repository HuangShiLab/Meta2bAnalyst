#!/usr/bin/env python3
"""Prepare upload-ready HMP2/IBDMDB tables for Meta2bAnalyst.

Two harmonization steps, both needed only because the upstream IBDMDB
download keeps tool-specific naming artifacts:

1. MetaPhlAn profile columns carry a ``_profile`` suffix
   (``CSM5FZ3N_P_profile``) while metadata External IDs are ``CSM5FZ3N_P``.
2. 388 biosample IDs label BOTH a metagenomics and a metabolomics row in
   the original metadata. The collection's metadata file disambiguates
   them with ``_MGX`` / ``_MBX`` suffixes; this script applies the same
   suffix to the affected table columns so sample alignment works.

Usage:
    python prepare_upload.py          # writes hmp2_mgx_upload.tsv + hmp2_mbx_upload.tsv here
"""
from pathlib import Path

import pandas as pd

HERE = Path(__file__).parent
DATA = HERE / "data"


def main() -> None:
    meta = pd.read_csv(DATA / "hmp2_metadata_mgx_mbx.tsv", sep="\t")
    ext = meta["External ID"].astype(str)
    assert ext.is_unique, "metadata already unique? re-run the README steps"

    # raw IDs (before suffixing) that were duplicated
    dup_raw = {e.rsplit("_MGX", 1)[0] for e in ext if e.endswith("_MGX")} | \
              {e.rsplit("_MBX", 1)[0] for e in ext if e.endswith("_MBX")}

    mgx = pd.read_csv(DATA / "taxonomic_profiles_3.tsv.gz", sep="\t", index_col=0)
    mgx.columns = [c.replace("_profile", "") for c in mgx.columns]
    mgx.columns = [c + "_MGX" if c in dup_raw else c for c in mgx.columns]
    mgx.to_csv(HERE / "hmp2_mgx_upload.tsv", sep="\t")
    print(f"MGX: {mgx.shape}, columns aligned to metadata: "
          f"{len(set(mgx.columns) & set(ext))}/{mgx.shape[1]}")

    mbx = pd.read_csv(DATA / "HMP2_metabolomics_top2000.tsv.gz", sep="\t", index_col=0)
    mbx.columns = [c + "_MBX" if c in dup_raw else c for c in mbx.columns]
    mbx.to_csv(HERE / "hmp2_mbx_upload.tsv", sep="\t")
    print(f"MBX: {mbx.shape}, columns aligned to metadata: "
          f"{len(set(mbx.columns) & set(ext))}/{mbx.shape[1]}")


if __name__ == "__main__":
    main()
