#!/usr/bin/env python3
"""Build the browser demo of MetaCardis from the paper's Supplementary Tables.

Source workbook (not shipped here: 58 MB): Supplementary Table 9 (metadata),
Table 10 (individual gut microbiome taxonomy) and Table 12 (individual
log-transformed serum metabolites) of Fromentin et al., Nature Medicine 2022,
file ``41591_2022_1688_MOESM3_ESM.xlsx`` of the supplementary archive of
PMC8863577 (Europe PMC, ``.../rest/PMC8863577/supplementaryFiles``), sha256
ce68279db4ce3c0c29a244ef6fb5ff712dcee3e6c3b5b33250174368b0c74248.

    python prepare_demo.py /path/to/41591_2022_1688_MOESM3_ESM.xlsx [OUT_DIR]

What the cut keeps, and why:

* one row per participant. The sheets list the 154 participants of both the
  matched (MMC372) and the unmatched (UMCC222) metabolic-control sets twice;
  the omics rows of a repeated ID are identical, so the first row is kept.
* the four main groups only (HC275, MMC372, UMCC222, IHD372); the IHD subtypes
  (CIHD158, ACS112, HF102) and the second MMC set (MMC269) repeat participants
  already in them.
* participants with a species profile and a complete serum-metabolite row.
  Missingness in Table 12 comes in whole panels: of 992 participants with
  both layers, 843 have every named metabolite and then no named metabolite
  has a missing cell. The 301 unnamed ``X-`` features are dropped.
* species profiles are the gene counts of Table 10 scaled to 100 per sample
  (the table is not a relative abundance), 729 taxa. Both tables are written
  features x samples, the orientation every other demo table uses.
* serum metabolites are log values (Table 12), which the platform's validator
  refuses: abundance tables must be non-negative. Each metabolite is shifted
  by its own minimum so the smallest value is 0. Within a metabolite that is
  the original log value plus a constant, so every per-feature scaling
  (z-score, Pareto, range) gives the same result as on the log values.
"""
from pathlib import Path
import sys

import pandas as pd

HERE = Path(__file__).parent
GROUPS = {"HC275": "HC", "MMC372": "MMC", "UMCC222": "UMCC", "IHD372": "IHD"}
META = {
    "Age (years)": "age",
    "Gender": "sex",
    "Nationality": "country",
    "BMI (kg/m²)": "bmi",
    "Diabetic status": "diabetes",
    "HbA1c (%)": "hba1c",
    "Fasting plasma CRP (mg/L)": "crp",
    "Fasting plasma triglycerides (mmol/L)": "triglycerides",
    "Fasting plasma adiponectin (mg/L)": "adiponectin",
    "Systolic blood pressure (mmHg)": "systolic_bp",
    "Diastolic blood pressure (mmHg)": "diastolic_bp",
    "Physical activity (h/week)": "physical_activity",
}


def _sheet(path: Path, name: str) -> pd.DataFrame:
    df = pd.read_excel(path, sheet_name=name, header=1)
    return df.dropna(axis=1, how="all")


def main() -> None:
    workbook = Path(sys.argv[1])
    out = (Path(sys.argv[2]) if len(sys.argv) > 2
           else HERE.parents[2] / "sample_data" / "metacardis-cardiometabolic")
    out.mkdir(parents=True, exist_ok=True)

    meta = _sheet(workbook, "ST9")
    meta = meta[meta.Status.isin(GROUPS)].drop_duplicates("ID").set_index("ID")
    def one_row_per_id(df: pd.DataFrame) -> pd.DataFrame:
        df = df[~df.isna().all(axis=1)]            # a participant without this layer
        return df[~df.index.duplicated()]          # listed again under a second set

    species = one_row_per_id(_sheet(workbook, "ST10").set_index("ID").iloc[:, 4:])
    metabolites = one_row_per_id(_sheet(workbook, "ST12").set_index("ID"))
    metabolites = metabolites.drop(columns=["Status"])
    metabolites = metabolites[[c for c in metabolites.columns if not str(c).startswith("X-")]]

    ids = meta.index.intersection(species.index).intersection(metabolites.index)
    complete = metabolites.loc[ids].isna().sum(axis=1) == 0
    ids = ids[complete]
    metabolites = metabolites.loc[ids]
    assert metabolites.isna().sum().sum() == 0 and species.loc[ids].isna().sum().sum() == 0

    metabolites = metabolites.sub(metabolites.min(axis=0), axis=1)
    assert float(metabolites.min().min()) == 0.0

    # the sheets are participants x features; the platform's tables are features x samples
    species = species.loc[ids].T
    species = species.div(species.sum(axis=0), axis=1) * 100.0
    metabolites = metabolites.loc[ids].T
    assert species.index.is_unique and species.columns.is_unique
    assert metabolites.index.is_unique and metabolites.columns.is_unique
    assert list(species.columns) == list(metabolites.columns) == list(ids)

    rows = meta.loc[ids, list(META)].rename(columns=META).copy()
    rows.insert(0, "status", meta.loc[ids, "Status"].map(GROUPS))
    for column in ("age", "bmi", "physical_activity"):    # stored as text in the sheet
        rows[column] = pd.to_numeric(rows[column], errors="coerce")
    rows["age"] = rows["age"].astype(int)
    rows.insert(0, "#SampleID", ids)
    rows = rows.set_index("#SampleID")
    rows.to_csv(out / "MetaCardis_metadata.tsv", sep="\t")

    species.index.name = "Microbes"
    species.to_csv(out / "MetaCardis_species.tsv", sep="\t", float_format="%.4g")
    metabolites.index.name = "Metabolites"
    metabolites.to_csv(out / "MetaCardis_serum_metabolites.tsv", sep="\t", float_format="%.4g")

    print(f"participants {len(ids)}: {rows.status.value_counts().to_dict()}")
    print(f"species {species.shape}, serum metabolites {metabolites.shape}, metadata {rows.shape}")
    print(f"missing metadata cells: {int(rows.isna().sum().sum())}")
    print(f"written to {out}")


if __name__ == "__main__":
    main()
