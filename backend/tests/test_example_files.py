"""The repository's own example files through the parsers and the upload route.

Found while writing the README's example table (2026-12-24):

* the Mothur shared table came back samples x OTUs (the docstring promises the
  other way round), so the upload response counted the 100 OTUs as samples;
* a Mothur .taxonomy file could not be parsed at all -- its reader was called
  with an empty shared-file path -- and its columns were named by position
  (OTU, taxonomy, size), the reverse of what mothur writes (OTU, Size,
  Taxonomy);
* the Strain2bScan reader assumed tabs: the comma-separated example collapsed
  into one column and came out as a 0-row table whose "samples" were the
  column names;
* the Upload page labels a user's own .shared file "shared", a label that
  skipped the Mothur reader;
* an upload that could not be parsed was recorded anyway and answered "File
  uploaded successfully".
"""
import io
from pathlib import Path

import pandas as pd
import pytest

from app.config import settings
from app.models import DataFile
from app.services.data_parser import DataParser, parse_data_file

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text)
    return path


def _upload(client, session_id, name, file_type, content=None):
    content = content if content is not None else (EXAMPLES / name).read_bytes()
    return client.post(f"/api/v1/sessions/{session_id}/upload", data={"file_type": file_type},
                       files={"file": (name, io.BytesIO(content), "application/octet-stream")})


def _new_session(client):
    return client.post("/api/v1/sessions", json={"name": "example files"}).json()["id"]


def _files(client, session_id):
    resp = client.get(f"/api/v1/sessions/{session_id}/files")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    return body if isinstance(body, list) else body.get("files", [])


# ──────────────────────────────────────────────────────────────────────────────
# Mothur
# ──────────────────────────────────────────────────────────────────────────────

class TestMothurExamples:
    def test_the_shared_file_is_otus_x_samples(self):
        df, fmt = parse_data_file(EXAMPLES / "mothur_otu_table.shared")
        assert fmt == "mothur_shared" and df.shape == (100, 30)
        assert df.index[0] == "Otu001" and list(df.columns[:2]) == ["S01", "S02"]
        assert df.loc["Otu001", "S01"] == 1955

    @pytest.mark.parametrize("label", ["microbiome", "shared"])
    def test_both_upload_labels_reach_the_mothur_reader(self, label):
        df, fmt = parse_data_file(EXAMPLES / "mothur_otu_table.shared", file_type=label)
        assert fmt == "mothur_shared" and df.shape == (100, 30)
        assert list(df.columns[:2]) == ["S01", "S02"]

    def test_the_taxonomy_file_parses_on_its_own(self):
        df, fmt = parse_data_file(EXAMPLES / "mothur_otu_taxonomy.taxonomy", file_type="taxonomy")
        assert fmt == "mothur_taxonomy" and df.shape == (100, 2)
        assert list(df.columns) == ["taxonomy", "size"]
        assert df.loc["Otu001", "size"] == 960
        assert str(df.loc["Otu001", "taxonomy"]).startswith("Bacteria(100);Firmicutes(100);")

    @pytest.mark.parametrize("line", [
        "Otu1\t12\tBacteria(100);Firmicutes(100);",      # what mothur writes
        "Otu1\tBacteria(100);Firmicutes(100);\t12",      # size last
        "Otu1\tBacteria(100);Firmicutes(100);",          # no size
    ])
    def test_taxonomy_columns_are_told_apart_by_content(self, tmp_path, line):
        path = _write(tmp_path, "otu.taxonomy", line + "\n")
        df = DataParser().parse_mothur_taxonomy(str(path))
        assert df.loc["Otu1", "taxonomy"] == "Bacteria(100);Firmicutes(100);"
        assert ("size" in df.columns) == (line.count("\t") == 2)
        if "size" in df.columns:
            assert df.loc["Otu1", "size"] == 12

    def test_a_taxonomy_file_without_a_lineage_is_refused(self, tmp_path):
        path = _write(tmp_path, "otu.taxonomy", "Otu1\t12\nOtu2\t7\n")
        with pytest.raises(ValueError, match="no lineage column"):
            DataParser().parse_mothur_taxonomy(str(path))

    def test_the_shared_file_with_its_taxonomy(self, tmp_path):
        df, tax = DataParser().parse_mothur(str(EXAMPLES / "mothur_otu_table.shared"),
                                            str(EXAMPLES / "mothur_otu_taxonomy.taxonomy"))
        assert df.shape == (100, 30) and tax is not None and len(tax) == 100
        assert set(tax.index) == set(df.index)


# ──────────────────────────────────────────────────────────────────────────────
# strain-level examples
# ──────────────────────────────────────────────────────────────────────────────

class TestStrainExamples:
    def test_the_comma_separated_strain2bscan_example_parses(self):
        raw = pd.read_csv(EXAMPLES / "strain2bscan_output.csv")
        df, fmt = parse_data_file(EXAMPLES / "strain2bscan_output.csv", file_type="strain")
        assert fmt == "strain" and len(df) == len(raw) > 0
        assert list(df.columns) == ["sample_id", "species", "strain", "abundance"]
        assert df["sample_id"].nunique() == raw["sample_id"].nunique() == 30
        assert df["abundance"].sum() == raw["abundance"].sum()

    def test_a_tab_separated_table_still_parses(self, tmp_path):
        text = "sample_id\tspecies\tstrain\tabundance\nS01\ts__E\te1\t10\nS02\ts__E\te1\t20\n"
        df = DataParser().parse_strain2bscan(str(_write(tmp_path, "strains.tsv", text)))
        assert len(df) == 2 and df["abundance"].tolist() == [10.0, 20.0]

    def test_a_table_whose_abundance_is_not_numeric_is_refused(self, tmp_path):
        text = "sample_id,species,strain,abundance\nS01,s__E,e1,high\nS02,s__E,e1,low\n"
        with pytest.raises(ValueError, match="holds no numbers"):
            DataParser().parse_strain2bscan(str(_write(tmp_path, "strains.csv", text)))

    def test_a_table_missing_columns_names_them(self, tmp_path):
        text = "sample_id,species,abundance\nS01,s__E,10\n"
        with pytest.raises(ValueError, match="missing required column 'strain'"):
            DataParser().parse_strain2bscan(str(_write(tmp_path, "strains.csv", text)))

    def test_the_ani_example_parses_with_numeric_ani(self):
        df, fmt = parse_data_file(EXAMPLES / "tag2bmap_output.csv", file_type="tag2bmap")
        assert fmt == "tag2bmap" and len(df) > 0
        assert {"ani", "coverage", "abundance"} <= set(df.columns)
        assert df[["ani", "coverage", "abundance"]].notna().all().all()


# ──────────────────────────────────────────────────────────────────────────────
# the upload route
# ──────────────────────────────────────────────────────────────────────────────

class TestUploadRoute:
    def test_the_strain_example_is_described_by_its_samples(self, client):
        session = _new_session(client)
        raw = pd.read_csv(EXAMPLES / "strain2bscan_output.csv")
        resp = _upload(client, session, "strain2bscan_output.csv", "strain")
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["row_count"] == len(raw) and body["sample_count"] == 30
        assert body["sample_names"][:2] == ["S01", "S02"]

    def test_the_mothur_taxonomy_upload_is_recorded_with_its_entries(self, client):
        session = _new_session(client)
        resp = _upload(client, session, "mothur_otu_taxonomy.taxonomy", "taxonomy")
        assert resp.status_code == 201, resp.text
        assert resp.json()["row_count"] == 100

    def test_a_shared_file_labelled_shared_is_described_with_its_samples(self, client):
        session = _new_session(client)
        resp = _upload(client, session, "mothur_otu_table.shared", "shared")
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert (body["sample_count"], body["feature_count"]) == (30, 100)
        assert body["sample_names"][:2] == ["S01", "S02"]

    def test_a_file_that_cannot_be_read_is_refused_and_not_recorded(self, client, db_session):
        session = _new_session(client)
        resp = _upload(client, session, "notes.txt", "microbiome", b"this is not a table at all\n")
        assert resp.status_code == 422, resp.text
        detail = resp.json()["detail"]
        assert "Could not read 'notes.txt'" in detail and "was not added to the session" in detail
        assert _files(client, session) == []
        assert db_session.query(DataFile).filter_by(session_id=session).count() == 0
        assert list((Path(settings.UPLOAD_DIR) / session).glob("*")) == []

    def test_a_table_with_a_header_only_is_refused(self, client, db_session):
        session = _new_session(client)
        resp = _upload(client, session, "metadata.csv", "metadata", b"sample_id,group,age\n")
        assert resp.status_code == 422, resp.text
        assert "0 rows" in resp.json()["detail"]
        assert db_session.query(DataFile).filter_by(session_id=session).count() == 0

    def test_a_refused_file_does_not_count_against_the_quota(self, client, db_session, monkeypatch):
        monkeypatch.setattr(settings, "USER_QUOTA_MB", 1)
        session = _new_session(client)
        assert _upload(client, session, "notes.txt", "microbiome", b"not a table\n").status_code == 422
        # the session is still empty, so a real table fits
        assert _upload(client, session, "2brad_m_species.csv", "microbiome").status_code == 201

    def test_a_good_upload_still_succeeds_after_a_refused_one(self, client):
        session = _new_session(client)
        assert _upload(client, session, "notes.txt", "microbiome", b"not a table\n").status_code == 422
        resp = _upload(client, session, "2brad_m_species.csv", "microbiome")
        assert resp.status_code == 201 and resp.json()["sample_count"] == 30
