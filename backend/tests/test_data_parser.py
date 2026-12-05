"""Tests for data_parser.py."""
import json
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.services.data_parser import DataParser, detect_file_format, parse_data_file


class TestDataParser:
    """Test suite for DataParser class."""

    def test_parse_csv_tsv(self, temp_csv_file, sample_feature_table):
        """Test CSV parsing."""
        parser = DataParser()
        df = parser.parse_csv_tsv(temp_csv_file, sep=",")
        assert df.shape == sample_feature_table.shape
        assert list(df.index) == list(sample_feature_table.index)
        assert list(df.columns) == list(sample_feature_table.columns)

    def test_parse_tsv(self, temp_tsv_file, sample_feature_table):
        """Test TSV parsing."""
        parser = DataParser()
        df = parser.parse_csv_tsv(temp_tsv_file, sep="\t")
        assert df.shape == sample_feature_table.shape

    def test_parse_csv_with_name_header(self):
        """Test CSV/TSV with #NAME header prefix."""
        lines = ["#NAME"]
        lines += ["\tSample_01\tSample_02\tSample_03"]
        lines += ["Feature_01\t10\t20\t30"]
        lines += ["Feature_02\t5\t15\t25"]
        with tempfile.NamedTemporaryFile(suffix=".tsv", delete=False, mode="w") as f:
            f.write("\n".join(lines))
            path = f.name
        parser = DataParser()
        df = parser.parse_csv_tsv(path, sep="\t")
        assert df.shape == (2, 3)
        assert list(df.columns) == ["Sample_01", "Sample_02", "Sample_03"]
        Path(path).unlink()

    def test_parse_biom(self, temp_biom_file):
        """Test BIOM JSON fallback parsing."""
        parser = DataParser()
        df, tax_df = parser.parse_biom(temp_biom_file)
        assert df.shape == (5, 5)
        assert tax_df is not None
        assert "taxonomy" in tax_df.columns


    def test_parse_biom_hdf5_list_taxonomy(self):
        """QIIME 2-style HDF5 BIOM with taxonomy stored as a list must
        parse; the taxonomy joins to a semicolon string (regression for
        the live format audit, 2026-12-05)."""
        biom = pytest.importorskip("biom")
        import numpy as np
        from biom.util import biom_open
        tbl = biom.Table(np.array([[5, 7, 2], [3, 0, 8]]),
                         ["otu1", "otu2"], ["S1", "S2", "S3"])
        tbl.add_metadata({"otu1": {"taxonomy": ["k__B", "p__F"]},
                          "otu2": {"taxonomy": ["k__B", "p__B"]}},
                         axis="observation")
        with tempfile.NamedTemporaryFile(suffix=".biom", delete=False) as f:
            path = f.name
        with biom_open(path, "w") as fh:
            tbl.to_hdf5(fh, "regression")
        df, tax = DataParser().parse_biom(path)
        assert df.shape == (2, 3)
        assert tax is not None
        assert tax.loc["otu1", "taxonomy"] == "k__B; p__F"
        Path(path).unlink()

    def test_parse_biom_json_without_column_metadata(self):
        """BIOM 1.0 JSON whose column entries omit the (spec-optional)
        metadata key must parse via the tolerant fallback
        (biom.load_table itself rejects such files)."""
        payload = {
            "id": "x", "format": "Biological Observation Matrix 1.0.0",
            "format_url": "http://biom-format.org", "type": "OTU table",
            "generated_by": "regression", "matrix_type": "dense",
            "matrix_element_type": "int", "shape": [2, 2],
            "rows": [{"id": "o1", "metadata": {"taxonomy": "k__B"}},
                     {"id": "o2", "metadata": {"taxonomy": "k__A"}}],
            "columns": [{"id": "S1"}, {"id": "S2"}],
            "data": [[1, 2], [3, 4]],
        }
        with tempfile.NamedTemporaryFile(suffix=".biom", delete=False,
                                         mode="w") as f:
            json.dump(payload, f)
            path = f.name
        df, tax = DataParser().parse_biom(path)
        assert df.shape == (2, 2)
        assert df.loc["o1", "S1"] == 1
        assert tax is not None and "o1" in tax.index
        Path(path).unlink()

    def test_parse_mothur_shared(self, temp_mothur_shared_file):
        """Test Mothur shared file parsing."""
        parser = DataParser()
        df, tax_df = parser.parse_mothur(temp_mothur_shared_file)
        assert df.shape == (5, 5)
        assert tax_df is None

    def test_parse_mothur_with_taxonomy(self, temp_mothur_shared_file, temp_mothur_taxonomy_file):
        """Test Mothur shared + taxonomy parsing."""
        parser = DataParser()
        df, tax_df = parser.parse_mothur(temp_mothur_shared_file, temp_mothur_taxonomy_file)
        assert df.shape == (5, 5)
        assert tax_df is not None
        assert "taxonomy" in tax_df.columns

    def test_parse_2brad_m(self, temp_tsv_file, temp_metadata_file):
        """Test 2bRAD-M parsing."""
        parser = DataParser()
        result = parser.parse_2brad_m(temp_tsv_file, temp_metadata_file)
        assert "species" in result
        assert "metadata" in result
        assert "functional" in result
        assert result["functional"] is None
        assert result["species"].shape[0] == 20

    def test_parse_strain2bscan(self, temp_strain2bscan_file, sample_strain_data):
        """Test Strain2bScan parsing."""
        parser = DataParser()
        df = parser.parse_strain2bscan(temp_strain2bscan_file)
        assert set(df.columns) == {"sample_id", "species", "strain", "abundance"}
        assert len(df) == len(sample_strain_data)

    def test_parse_tag2bmap(self, sample_strain_data):
        """Test Tag2bMap parsing."""
        lines = ["sample\tspecies\tstrain\tani\tcov\tabundance"]
        for _, row in sample_strain_data.head(10).iterrows():
            lines.append(
                f"{row['sample_id']}\t{row['species']}\t{row['strain']}\t{row['ani']}\t{row['coverage']}\t{row['abundance']}"
            )
        with tempfile.NamedTemporaryFile(suffix=".tsv", delete=False, mode="w") as f:
            f.write("\n".join(lines))
            path = f.name
        parser = DataParser()
        df = parser.parse_tag2bmap(path)
        assert set(df.columns) >= {"sample_id", "species", "strain", "ani", "coverage", "abundance"}
        assert len(df) == 10
        Path(path).unlink()

    def test_to_wide_format(self, sample_strain_data):
        """Test long-to-wide format conversion."""
        parser = DataParser()
        wide = parser.to_wide_format(
            sample_strain_data, sample_col="sample_id", feature_col="strain", value_col="abundance"
        )
        assert wide.shape[0] == sample_strain_data["sample_id"].nunique()
        assert wide.shape[1] == sample_strain_data["strain"].nunique()


class TestFileFormatDetection:
    """Test file format detection."""

    def test_detect_csv(self):
        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
            path = f.name
        assert detect_file_format(Path(path)) == "csv"
        Path(path).unlink()

    def test_detect_tsv(self):
        with tempfile.NamedTemporaryFile(suffix=".tsv", delete=False) as f:
            path = f.name
        assert detect_file_format(Path(path)) == "tsv"
        Path(path).unlink()

    def test_detect_biom(self):
        with tempfile.NamedTemporaryFile(suffix=".biom", delete=False) as f:
            path = f.name
        assert detect_file_format(Path(path)) == "biom"
        Path(path).unlink()

    def test_detect_mothur_shared(self):
        with tempfile.NamedTemporaryFile(suffix=".shared", delete=False) as f:
            path = f.name
        assert detect_file_format(Path(path)) == "mothur_shared"
        Path(path).unlink()

    def test_detect_unknown(self):
        with tempfile.NamedTemporaryFile(suffix=".xyz", delete=False) as f:
            path = f.name
        assert detect_file_format(Path(path)) == "unknown"
        Path(path).unlink()

    def test_detect_strain(self):
        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False, mode="w") as f:
            f.write("sample_id\tspecies\tstrain\tani\t\n")
            path = f.name
        assert detect_file_format(Path(path)) == "strain"
        Path(path).unlink()

    def test_detect_wide_table_with_barcode_sample_names(self):
        """Wide feature tables whose sample names embed barcode motifs such as
        GTAGAGGA / TAGATCGC (common in sequencing cohorts, e.g. the Thomas 2019
        CRC set) must not be misdetected as tag2bmap/strain long tables."""
        with tempfile.NamedTemporaryFile(suffix=".tsv", delete=False, mode="w") as f:
            f.write("species\tAHCNMFADXX.N712-S507_GTAGAGGA-AAGGAGTA\tmix20-N702-S501_CGTACTAG-TAGATCGC\n")
            f.write("s__Akkermansia_muciniphila\t1.23\t0.0\n")
            path = f.name
        assert detect_file_format(Path(path)) == "tsv"
        Path(path).unlink()

    def test_detect_tag2bmap_still_works(self):
        """A genuine Tag2bMap long table keeps its tag-prefixed column header."""
        with tempfile.NamedTemporaryFile(suffix=".tsv", delete=False, mode="w") as f:
            f.write("sample\tspecies\ttag_id\tani\tabundance\n")
            f.write("S1\ts__E_coli\ttag1\t99.1\t0.5\n")
            path = f.name
        # strain/ani columns take precedence, tag columns are the fallback;
        # either way the file must not fall through to plain tsv parsing.
        assert detect_file_format(Path(path)) in ("tag2bmap", "strain")
        Path(path).unlink()

    def test_detect_metaphlan(self):
        with tempfile.NamedTemporaryFile(suffix=".tsv", delete=False, mode="w") as f:
            f.write("clade_name\tSample1\tSample2\n")
            f.write("k__Bacteria\t100.0\t100.0\n")
            f.write("k__Bacteria|p__Firmicutes\t80.0\t75.0\n")
            path = f.name
        assert detect_file_format(Path(path)) == "metaphlan"
        Path(path).unlink()

    def test_detect_humann3(self):
        with tempfile.NamedTemporaryFile(suffix=".tsv", delete=False, mode="w") as f:
            f.write("# Pathway\tSample1\tSample2\n")
            f.write("UNMAPPED\t100.0\t200.0\n")
            f.write("GLYCOLYSIS\t50.0\t60.0\n")
            path = f.name
        assert detect_file_format(Path(path)) == "humann3"
        Path(path).unlink()


class TestParseDataFile:
    """Test the generic parse_data_file function."""

    def test_parse_csv(self, temp_csv_file, sample_feature_table):
        df, fmt = parse_data_file(Path(temp_csv_file))
        assert fmt == "csv"
        assert df.shape == sample_feature_table.shape

    def test_parse_tsv(self, temp_tsv_file, sample_feature_table):
        df, fmt = parse_data_file(Path(temp_tsv_file))
        assert fmt == "tsv"
        assert df.shape == sample_feature_table.shape

    def test_parse_metaphlan(self):
        with tempfile.NamedTemporaryFile(suffix=".tsv", delete=False, mode="w") as f:
            f.write("clade_name\tSample1\tSample2\n")
            f.write("k__Bacteria\t100.0\t100.0\n")
            f.write("k__Bacteria|p__Firmicutes\t80.0\t75.0\n")
            path = f.name
        df, fmt = parse_data_file(Path(path))
        assert fmt == "metaphlan"
        assert df.shape == (2, 2)
        assert list(df.columns) == ["Sample1", "Sample2"]
        assert "k__Bacteria" in df.index
        Path(path).unlink()

    def test_parse_humann3(self):
        with tempfile.NamedTemporaryFile(suffix=".tsv", delete=False, mode="w") as f:
            f.write("# Pathway\tSample1\tSample2\n")
            f.write("UNMAPPED\t100.0\t200.0\n")
            f.write("GLYCOLYSIS\t50.0\t60.0\n")
            path = f.name
        df, fmt = parse_data_file(Path(path))
        assert fmt == "humann3"
        assert df.shape == (2, 2)
        assert list(df.columns) == ["Sample1", "Sample2"]
        assert "UNMAPPED" in df.index
        Path(path).unlink()

    def test_parse_microbiome_label_auto_detects_metaphlan(self):
        with tempfile.NamedTemporaryFile(suffix=".tsv", delete=False, mode="w") as f:
            f.write("clade_name\tSample1\tSample2\n")
            f.write("k__Bacteria\t100.0\t100.0\n")
            path = f.name
        df, fmt = parse_data_file(Path(path), file_type="microbiome")
        assert fmt == "metaphlan"
        assert df.shape == (1, 2)
        Path(path).unlink()


class TestMetadataDelimiter:
    """Regression: TSV metadata whose headers contain commas (HMP2
    questionnaire columns like "In the past 6 months, have you used
    antibiotics?") must still parse as TSV -- pandas' sep=None sniffer
    picked ',' and collapsed the whole header into one mangled column."""

    def test_tsv_metadata_with_comma_in_header(self):
        parser = DataParser()
        lines = [
            "sample_id\tdiagnosis\tIn the past 6 months, have you used antibiotics?\tweek_num",
            "CSM5FZ3N_P\tCD\tNo\t0",
            "CSM5FZ3R_P\tUC\tYes\t4",
            "HSM5FZBJ\tnonIBD\tNo\t12",
        ]
        with tempfile.NamedTemporaryFile(suffix=".tsv", delete=False, mode="w") as f:
            f.write("\n".join(lines))
            path = f.name
        df = parser.parse_metadata(path)
        assert df.shape == (3, 3)
        assert "diagnosis" in df.columns
        assert "week_num" in df.columns
        assert list(df.index) == ["CSM5FZ3N_P", "CSM5FZ3R_P", "HSM5FZBJ"]
        Path(path).unlink()

    def test_csv_metadata_still_detected(self):
        parser = DataParser()
        lines = [
            "sample_id,diagnosis,week_num",
            "S1,CD,0",
            "S2,nonIBD,4",
        ]
        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False, mode="w") as f:
            f.write("\n".join(lines))
            path = f.name
        df = parser.parse_metadata(path)
        assert df.shape == (2, 2)
        assert list(df.columns) == ["diagnosis", "week_num"]
        Path(path).unlink()

    def test_read_indexed_table_tsv_with_comma_in_header(self):
        """The agent path (get_metadata_df -> read_indexed_table) must apply
        the same fix -- it used the same pandas sniffer."""
        from app.utils.tabular import read_indexed_table
        lines = [
            "External ID\tParticipant ID\tdiagnosis\tIn the past 6 months, have you used antibiotics?",
            "CSM5FZ3N_P\tP1\tCD\tNo",
            "CSM5FZ3R_P\tP2\tUC\tYes, in the past month",
        ]
        with tempfile.NamedTemporaryFile(suffix=".tsv", delete=False, mode="w") as f:
            f.write("\n".join(lines))
            path = f.name
        df = read_indexed_table(path)
        assert df.shape == (2, 3)
        assert "diagnosis" in df.columns
        assert list(df.index) == ["CSM5FZ3N_P", "CSM5FZ3R_P"]
        Path(path).unlink()
