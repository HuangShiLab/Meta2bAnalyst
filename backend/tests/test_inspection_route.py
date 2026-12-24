"""The inspection page's table, the preprocessing pages' orientation, and the
worker's table lookup.

``GET /sessions/{id}/inspect`` had a table lookup of its own that knew neither
metabolome nor functional tables (404 on the Metabolome demo dataset and on
the upload page's HUMAnN3 example) and never resolved orientation, so a
Mothur shared file -- samples in rows -- was reported as 30 features x 100
samples.

The Filter and Normalize pages had the same orientation gap with a worse
outcome: a table stored samples-in-rows was filtered and normalized as if
its samples were features ("keep the 10 most abundant features" kept 10
samples), and the derived table was stored transposed.

The Celery worker, which runs the same analyses for large tables, chose its
table by a type list without "function" / "humann3" and reached a functional
table only through a disk fallback that takes the first parseable
non-metadata file.
"""
import io
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.api.routes.analysis import get_dataframe as pages_table
from app.config import settings

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _upload(client, session_id, name, file_type, content=None):
    content = content if content is not None else (EXAMPLES / name).read_bytes()
    resp = client.post(f"/api/v1/sessions/{session_id}/upload", data={"file_type": file_type},
                       files={"file": (name, io.BytesIO(content), "application/octet-stream")})
    assert resp.status_code in (200, 201, 202), (name, resp.status_code, resp.text[:300])


def _session(client, files):
    """files: [(name, file_type)] or [(name, file_type, bytes)] on a new session."""
    sid = client.post("/api/v1/sessions", json={"name": "inspection check"}).json()["id"]
    for name, file_type, *rest in files:
        _upload(client, sid, name, file_type, rest[0] if rest else None)
    return sid


def _inspect(client, sid):
    return client.get(f"/api/v1/sessions/{sid}/inspect")


def _metabolite_table():
    # a metabolite table with the samples in rows, as metabolomics pipelines export it
    return pd.DataFrame(
        [[1.5, 2.5, 3.5, 4.5, 5.5], [2.0, 3.0, 4.0, 5.0, 6.0], [1.0, 2.0, 3.0, 4.0, 5.0],
         [3.0, 4.0, 5.0, 6.0, 7.0], [2.5, 3.5, 4.5, 5.5, 6.5], [1.2, 2.2, 3.2, 4.2, 5.2]],
        index=[f"M{i}" for i in range(1, 7)], columns=["glucose", "lactate", "acetate", "butyrate", "propionate"])


def _metabolome_session(client):
    metabolites = _metabolite_table()
    metadata = pd.DataFrame({"group": ["A"] * 3 + ["B"] * 3}, index=metabolites.index)
    return _session(client, [
        ("metabolites.csv", "metabolome", metabolites.to_csv().encode()),
        ("metadata.csv", "metadata", metadata.to_csv().encode()),
    ])


# ──────────────────────────────────────────────────────────────────────────────
# inspection
# ──────────────────────────────────────────────────────────────────────────────

class TestInspectionShowsTheAnalysedTable:
    def test_a_metabolome_only_session_is_inspected(self, client):
        resp = _inspect(client, _metabolome_session(client))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert (body["sample_count"], body["feature_count"]) == (6, 5)
        assert body["file_type"] == "metabolome" and body["file_id"] > 0
        assert body["feature_names"][:2] == ["glucose", "lactate"] and len(body["library_sizes"]) == 6

    def test_a_function_only_session_is_inspected(self, client):
        session = _session(client, [("humann3_pathabundance.tsv", "function"),
                                    ("humann3_metadata.tsv", "metadata")])
        resp = _inspect(client, session)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert (body["sample_count"], body["feature_count"]) == (20, 15)
        assert body["file_type"] == "function" and "GLYCOLYSIS" in body["feature_names"]

    def test_a_mothur_shared_file_is_shown_with_its_samples(self, client):
        # samples in rows in the file: 30 samples x 100 OTUs
        session = _session(client, [("mothur_otu_table.shared", "microbiome"),
                                    ("mothur_otu_taxonomy.taxonomy", "taxonomy"),
                                    ("mothur_metadata.csv", "metadata")])
        resp = _inspect(client, session)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert (body["sample_count"], body["feature_count"]) == (30, 100)
        assert body["sample_names"][:2] == ["S01", "S02"] and body["feature_names"][0] == "Otu001"
        assert body["file_type"] == "microbiome" and body["file_id"] > 0
        assert len(body["library_sizes"]) == 30
        assert body["metadata"]["matched_samples"] == 30

    def test_an_uploaded_species_table_is_not_reported_as_unknown(self, client):
        session = _session(client, [("2brad_m_species.csv", "microbiome"), ("metadata_gut.csv", "metadata")])
        body = _inspect(client, session).json()
        assert body["file_type"] == "microbiome" and body["file_id"] > 0
        assert (body["sample_count"], body["feature_count"]) == (30, 100)

    def test_a_strain_only_session_is_told_what_it_holds(self, client):
        session = _session(client, [("strain2bscan_output.csv", "strain"), ("metadata_gut.csv", "metadata")])
        resp = _inspect(client, session)
        assert resp.status_code == 404, resp.text
        assert "this session holds only metadata, strain" in resp.json()["detail"]

    def test_a_session_without_uploads_is_told_so(self, client):
        session = client.post("/api/v1/sessions", json={"name": "empty"}).json()["id"]
        resp = _inspect(client, session)
        assert resp.status_code == 404, resp.text
        assert "this session has no data files" in resp.json()["detail"]


class TestInspectionSummaryScale:
    """The summary says what the numbers are and keeps fractions.

    ``min_reads_per_sample`` / ``max_reads_per_sample`` were cut with
    ``int()``: a relative-abundance table (the saliva/urine demo; any genus
    table exported as proportions) reported 0 for both, and the page called a
    proportion table and a metabolome's intensities "reads".
    """

    @staticmethod
    def _summary(client, frame, file_type="microbiome"):
        # frame: samples x features; uploaded as the platform stores it (features x samples)
        table = frame.T
        metadata = pd.DataFrame({"group": ["A", "B"] * (len(frame) // 2)}, index=frame.index)
        session = _session(client, [("table.tsv", file_type, table.to_csv(sep="\t").encode()),
                                    ("metadata.tsv", "metadata", metadata.to_csv(sep="\t").encode())])
        resp = _inspect(client, session)
        assert resp.status_code == 200, resp.text
        return resp.json()["summary"]

    def test_a_relative_abundance_table_keeps_its_fractions(self, client):
        rng = np.random.default_rng(0)
        values = rng.random((6, 20))
        values = values / values.sum(axis=1, keepdims=True)  # proportions: each sample sums to 1
        values[3] *= 0.6  # one sample whose features add up to 0.6 only
        frame = pd.DataFrame(values, index=[f"S{i}" for i in range(6)], columns=[f"g{j}" for j in range(20)])
        summary = self._summary(client, frame)
        assert summary["value_scale"] == "relative_abundance"
        assert summary["min_reads_per_sample"] == pytest.approx(values.sum(axis=1).min(), abs=1e-9)
        assert summary["max_reads_per_sample"] == pytest.approx(values.sum(axis=1).max(), abs=1e-9)
        assert 0.5 < summary["min_reads_per_sample"] < 0.7
        assert summary["mean_reads_per_sample"] == pytest.approx(values.sum(axis=1).mean())
        assert summary["total_reads"] == pytest.approx(values.sum())

    def test_a_count_table_is_reported_as_counts(self, client):
        values = np.random.default_rng(1).integers(0, 50, (6, 20))
        frame = pd.DataFrame(values, index=[f"S{i}" for i in range(6)], columns=[f"Otu{j:03d}" for j in range(20)])
        summary = self._summary(client, frame)
        assert summary["value_scale"] == "counts"
        assert summary["min_reads_per_sample"] == float(values.sum(axis=1).min())
        assert summary["max_reads_per_sample"] == float(values.sum(axis=1).max())
        assert summary["total_reads"] == pytest.approx(int(values.sum()))

    def test_metabolite_intensities_are_not_counts_or_proportions(self, client):
        summary = _inspect(client, _metabolome_session(client)).json()["summary"]
        assert summary["value_scale"] == "other"
        # the six M rows are the samples (the metadata says so); per-sample sums are row sums
        assert summary["min_reads_per_sample"] == pytest.approx(_metabolite_table().sum(axis=1).min())


# ──────────────────────────────────────────────────────────────────────────────
# filter and normalize pages
# ──────────────────────────────────────────────────────────────────────────────

class TestPreprocessingPages:
    def test_filter_and_normalize_say_why_a_metabolome_only_session_is_not_their_input(self, client):
        session = _metabolome_session(client)
        for path, body in (("filter", {"min_samples": 4}), ("normalize", {"method": "tss"})):
            resp = client.post(f"/api/v1/sessions/{session}/{path}", json=body)
            assert resp.status_code == 404, (path, resp.text)
            detail = resp.json()["detail"]
            assert "holds only metabolome, metadata" in detail and "microbiome feature table" in detail, detail

    def test_a_table_stored_samples_in_rows_is_filtered_on_its_features(self, client, db_session):
        # the 2bRAD-M species table turned on its side: 30 samples in rows x 100 species
        species = pd.read_csv(EXAMPLES / "2brad_m_species.csv", index_col=0)
        session = _session(client, [("species_sideways.csv", "microbiome", species.T.to_csv().encode()),
                                    ("metadata_gut.csv", "metadata")])
        body = _inspect(client, session).json()
        assert (body["sample_count"], body["feature_count"]) == (30, 100)

        resp = client.post(f"/api/v1/sessions/{session}/filter", json={"max_features": 10})
        assert resp.status_code == 200, resp.text
        # ten species kept, all thirty samples still there
        table = pages_table(session, db_session)
        assert table.shape == (10, 30), table.shape
        assert set(table.columns) == set(species.columns)

    def test_a_table_stored_samples_in_rows_is_normalized_per_sample(self, client, db_session):
        species = pd.read_csv(EXAMPLES / "2brad_m_species.csv", index_col=0)
        session = _session(client, [("species_sideways.csv", "microbiome", species.T.to_csv().encode()),
                                    ("metadata_gut.csv", "metadata")])
        resp = client.post(f"/api/v1/sessions/{session}/normalize", json={"method": "tss"})
        assert resp.status_code == 200, resp.text
        table = pages_table(session, db_session)
        assert table.shape == (100, 30)
        assert np.allclose(table.sum(axis=0), 1.0), "samples should sum to 1"
        assert not np.allclose(table.sum(axis=1), 1.0), "features must not be the ones scaled to 1"

    def test_a_species_table_uploaded_the_usual_way_still_filters(self, client, db_session):
        session = _session(client, [("2brad_m_species.csv", "microbiome"), ("metadata_gut.csv", "metadata")])
        resp = client.post(f"/api/v1/sessions/{session}/filter", json={"max_features": 10})
        assert resp.status_code == 200, resp.text
        assert resp.json()["row_count_before"] == 100 and resp.json()["column_count_after"] == 30
        assert pages_table(session, db_session).shape == (10, 30)


# ──────────────────────────────────────────────────────────────────────────────
# the worker's table lookup
# ──────────────────────────────────────────────────────────────────────────────

class TestWorkerTableLookup:
    def test_a_function_only_session_is_read_from_its_table_not_from_the_disk_fallback(self, client, db_session,
                                                                                       monkeypatch, tmp_path):
        from app.tasks import analysis_tasks

        session = _session(client, [("humann3_pathabundance.tsv", "function"),
                                    ("humann3_metadata.tsv", "metadata")])
        monkeypatch.setattr(analysis_tasks, "_db_session", lambda: db_session)
        # nothing for the disk fallback to find: the lookup must know the type
        monkeypatch.setattr(settings, "UPLOAD_DIR", tmp_path)
        table, metadata = analysis_tasks._load_session_data(session)
        assert table is not None and table.shape == (15, 20), table
        assert metadata is not None and metadata.shape == (20, 4)

    def test_the_microbiome_table_still_wins_over_the_metabolome_table(self, client, db_session, monkeypatch):
        from app.tasks import analysis_tasks

        session = _session(client, [("2brad_m_species.csv", "microbiome"),
                                    ("metabolites.csv", "metabolome", _metabolite_table().to_csv().encode())])
        monkeypatch.setattr(analysis_tasks, "_db_session", lambda: db_session)
        table, _ = analysis_tasks._load_session_data(session)
        assert table.shape[0] == 100 and table.index[0] == "s__Escherichia_coli"
