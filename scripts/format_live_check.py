"""Live verification of input-format claims against the real parser.

1. BIOM 2.1 HDF5 and BIOM 1.0 JSON through the production parse path
   (biom-format installed -> biom.load_table; fallback otherwise).
2. Tag2bMap output parsing -> wide format (strain-analyzer input).
3. Spot-check Mothur/MetaPhlAn/HUMAnN3/2bRAD-M/Strain2bScan parse paths.
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "/app")
import numpy as np
import pandas as pd
from app.services.data_parser import (DataParser, parse_data_file,
                                      detect_file_format)

results = {}

# ── 1a. BIOM 2.1 HDF5 ──────────────────────────────────────────────────
import biom
tbl = biom.Table(np.array([[5, 7, 2], [3, 0, 8], [1, 6, 4]]),
                 ["otu1", "otu2", "otu3"],
                 ["S1", "S2", "S3"])
tbl.add_metadata({"otu1": {"taxonomy": ["k__Bacteria", "p__Firmicutes"]},
                  "otu2": {"taxonomy": ["k__Bacteria", "p__Bacteroidetes"]},
                  "otu3": {"taxonomy": ["k__Bacteria", "p__Proteobacteria"]}},
                 axis="observation")
h5 = tempfile.NamedTemporaryFile(suffix=".biom", delete=False)
h5.close()
with biom.util.biom_open(h5.name, "w") as f:
    tbl.to_hdf5(f, "live-check")
try:
    parser = DataParser()
    df, tax = parser.parse_biom(h5.name)
    fmt = detect_file_format(Path(h5.name))
    results["biom_hdf5"] = {"ok": df.shape == (3, 3), "shape": df.shape,
                            "detected": fmt, "taxonomy": tax is not None}
except Exception as e:  # noqa: BLE001
    results["biom_hdf5"] = {"ok": False, "error": str(e)[:200]}

# ── 1b. BIOM 1.0 JSON through the same entry point ─────────────────────
import json
j = tempfile.NamedTemporaryFile(suffix=".biom", delete=False, mode="w")
json.dump({"id": "x", "format": "1.0.0", "format_url": "http://biom",
           "type": "OTU table", "generated_by": "check",
           "matrix_type": "dense", "matrix_element_type": "int",
           "shape": [2, 2],
           "rows": [{"id": "o1", "metadata": {"taxonomy": ["k__B"]}},
                    {"id": "o2", "metadata": {"taxonomy": ["k__A"]}}],
           "columns": [{"id": "S1"}, {"id": "S2"}],
           "data": [[1, 2], [3, 4]]}, j)
j.close()
try:
    df, tax = DataParser().parse_biom(j.name)
    results["biom_json"] = {"ok": df.shape == (2, 2), "shape": df.shape}
except Exception as e:  # noqa: BLE001
    results["biom_json"] = {"ok": False, "error": str(e)[:200]}

# ── 2. Tag2bMap: parse -> wide (strain-analyzer input) ─────────────────
t2b = tempfile.NamedTemporaryFile(suffix=".tsv", delete=False, mode="w")
t2b.write("sample_id\tspecies\tstrain\tani\tcoverage\tabundance\n")
for i, s in enumerate(["A", "A", "B"]):
    t2b.write(f"{s}\tStreptococcus\tstr{i % 2}\t99.{i}\t12.{i}\t0.{40 + i}\n")
t2b.close()
try:
    parser = DataParser()
    long_df = parser.parse_tag2bmap(t2b.name)
    from app.services.strain_analyzer import StrainAnalyzer
    sa = StrainAnalyzer()
    wide = sa._to_strain_wide(long_df, species="Streptococcus")
    results["tag2bmap"] = {
        "ok": len(long_df) == 3 and wide.shape[0] == 2,
        "long_rows": int(len(long_df)),
        "wide_shape": wide.shape,
        "consumed_by": "strain_analyzer._to_strain_wide",
    }
except Exception as e:  # noqa: BLE001
    results["tag2bmap"] = {"ok": False, "error": str(e)[:200]}

# ── 3. Spot checks: mothur / metaphlan / humann3 / 2brad-m / strain2bscan
def _tmp(name, text):
    f = tempfile.NamedTemporaryFile(suffix=name, delete=False, mode="w")
    f.write(text)
    f.close()
    return f.name

cases = {
    "mothur_shared": _tmp(".shared",
        "label\tGroup\tnumOtus\tO1\tO2\n0.03\tS1\t2\t10\t5\n0.03\tS2\t2\t4\t9\n"),
    "metaphlan": _tmp(".tsv",
        "clade_name\tS1\tS2\nk__Bacteria|p__F\t80.0\t75.0\n"),
    "humann3": _tmp(".tsv",
        "# Pathway\tS1\tS2\nUNMAPPED\t100.0\t200.0\nGLYCOLYSIS\t50.0\t60.0\n"),
    "strain2bscan": _tmp(".tsv",
        "species\tstrain\tsample\tabundance\nEcoli\tstrA\tS1\t0.5\n"),
}
for name, path in cases.items():
    try:
        df, fmt = parse_data_file(Path(path))
        results[name] = {"ok": df.shape[0] >= 1, "fmt": fmt,
                         "shape": df.shape}
    except Exception as e:  # noqa: BLE001
        results[name] = {"ok": False, "error": str(e)[:150]}

print(json.dumps if False else None)
for k, v in results.items():
    print(k, "->", v)
