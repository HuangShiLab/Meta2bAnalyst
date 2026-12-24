"""Export routes on sessions uploaded the way the Upload page uploads them.

The table export looked up three stored file names only ("feature_table",
"filtered_feature_table", "normalized_relative"). The Upload page stores a
species table as "microbiome" and a normalization as "normalized_tss" and
alikes, so exporting the data answered 404 "No data file found to export" on
every real session, while the existing tests -- which upload the legacy
"feature_table" type -- kept passing.

The download route ignored the export id and answered with the newest file in
the folder: a result downloaded after the PDF report was generated came back
as the report.
"""
import io
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.config import settings
from app.models import DataFile
from app.services.export_service import write_table

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
SPECIES = [("2brad_m_species.csv", "microbiome"), ("metadata_gut.csv", "metadata")]


def _upload(client, session_id, name, file_type, content=None):
    content = content if content is not None else (EXAMPLES / name).read_bytes()
    resp = client.post(f"/api/v1/sessions/{session_id}/upload", data={"file_type": file_type},
                       files={"file": (name, io.BytesIO(content), "application/octet-stream")})
    assert resp.status_code in (200, 201, 202), (name, resp.status_code, resp.text[:300])


def _session(client, files):
    """files: [(name, file_type)] or [(name, file_type, bytes)] on a new session."""
    sid = client.post("/api/v1/sessions", json={"name": "export check"}).json()["id"]
    for name, file_type, *rest in files:
        _upload(client, sid, name, file_type, rest[0] if rest else None)
    return sid


def _export(client, sid, **body):
    return client.post(f"/api/v1/sessions/{sid}/export", json=body)


def _exported_table(client, resp):
    assert resp.status_code == 201, resp.text
    downloaded = client.get(resp.json()["download_url"])
    assert downloaded.status_code == 200, downloaded.text[:200]
    return pd.read_csv(io.BytesIO(downloaded.content), index_col=0)


def _run_alpha(client, sid, indices=None):
    parameters = {"indices": indices} if indices else {}
    resp = client.post(f"/api/v1/sessions/{sid}/analyze/alpha-diversity",
                       json={"group_column": "group", "parameters": parameters})
    assert resp.status_code == 201, resp.text[:300]
    job = resp.json()
    assert job["status"] == "completed", job
    return job["job_id"]


# ──────────────────────────────────────────────────────────────────────────────
# exporting the session's table
# ──────────────────────────────────────────────────────────────────────────────

class TestTableExport:
    @pytest.fixture
    def session(self, client):
        return _session(client, SPECIES)

    def test_a_table_uploaded_through_the_upload_page_exports(self, client, session):
        table = _exported_table(client, _export(client, session))
        assert table.shape == (100, 30) and table.index[0] == "s__Escherichia_coli"
        assert list(table.columns[:2]) == ["S01", "S02"]

    def test_an_empty_body_still_means_the_table_as_csv(self, client, session):
        resp = _export(client, session)
        assert resp.status_code == 201, resp.text
        assert resp.json()["export_type"] == "data" and resp.json()["format"] == "csv"

    @pytest.mark.parametrize("fmt", ["tsv", "txt", "xlsx", "json", "biom"])
    def test_every_table_format_round_trips_the_shape(self, client, session, fmt):
        if fmt == "xlsx":
            pytest.importorskip("openpyxl")
        resp = _export(client, session, format=fmt)
        assert resp.status_code == 201, resp.text
        downloaded = client.get(resp.json()["download_url"])
        assert downloaded.status_code == 200
        assert downloaded.headers["content-disposition"].endswith(f'filename="data_export.{fmt}"')
        content = downloaded.content
        if fmt in ("tsv", "txt"):
            assert pd.read_csv(io.BytesIO(content), sep="\t", index_col=0).shape == (100, 30)
        elif fmt == "xlsx":
            assert pd.read_excel(io.BytesIO(content), index_col=0).shape == (100, 30)
        elif fmt == "json":
            assert len(json.loads(content)) == 100
        else:
            # BIOM: observations in rows, samples in columns
            biom_json = json.loads(content)
            assert len(biom_json["rows"]) == 100 and len(biom_json["columns"]) == 30

    def test_xlsx_without_the_excel_writer_says_what_the_deployment_lacks(self, client, session, monkeypatch):
        def no_writer(self, *args, **kwargs):
            raise ImportError("No module named 'openpyxl'")

        monkeypatch.setattr(pd.DataFrame, "to_excel", no_writer)
        resp = _export(client, session, format="xlsx")
        assert resp.status_code == 500, resp.text
        assert "openpyxl" in resp.json()["detail"] and "requirements.txt" in resp.json()["detail"]

    def test_after_normalization_the_exported_table_is_the_normalized_layer(self, client, session):
        resp = client.post(f"/api/v1/sessions/{session}/normalize", json={"method": "tss"})
        assert resp.status_code == 200, resp.text[:300]
        table = _exported_table(client, _export(client, session))
        assert table.shape == (100, 30)
        assert np.allclose(table.sum(axis=0), 1.0), table.sum(axis=0).describe()

    def test_a_metabolome_only_session_exports_the_metabolites(self, client):
        # a metabolite table with the samples in rows, as metabolomics pipelines export it
        metabolites = pd.DataFrame(
            [[1.5, 2.5, 3.5, 4.5, 5.5], [2.0, 3.0, 4.0, 5.0, 6.0], [1.0, 2.0, 3.0, 4.0, 5.0],
             [3.0, 4.0, 5.0, 6.0, 7.0], [2.5, 3.5, 4.5, 5.5, 6.5], [1.2, 2.2, 3.2, 4.2, 5.2]],
            index=[f"M{i}" for i in range(1, 7)], columns=["glucose", "lactate", "acetate", "butyrate", "propionate"])
        metadata = pd.DataFrame({"group": ["A"] * 3 + ["B"] * 3}, index=metabolites.index)
        session = _session(client, [
            ("metabolites.csv", "metabolome", metabolites.to_csv().encode()),
            ("metadata.csv", "metadata", metadata.to_csv().encode()),
        ])
        table = _exported_table(client, _export(client, session))
        assert table.shape == (5, 6), table.shape
        assert list(table.index) == list(metabolites.columns)

    def test_a_function_only_session_exports_the_pathways(self, client):
        session = _session(client, [("humann3_pathabundance.tsv", "function"),
                                    ("humann3_metadata.tsv", "metadata")])
        table = _exported_table(client, _export(client, session))
        assert table.shape == (15, 20) and "GLYCOLYSIS" in list(table.index)

    def test_a_legacy_feature_table_still_exports(self, client):
        session = _session(client, [("2brad_m_species.csv", "feature_table"), ("metadata_gut.csv", "metadata")])
        assert _exported_table(client, _export(client, session)).shape == (100, 30)

    def test_a_session_without_a_table_says_so(self, client):
        session = _session(client, [("metadata_gut.csv", "metadata")])
        resp = _export(client, session, format="csv")
        assert resp.status_code == 404, resp.text
        assert "No feature table found" in resp.json()["detail"]

    def test_an_unsupported_format_is_a_400_that_names_the_supported_ones(self, client, session):
        resp = _export(client, session, format="pdf")
        assert resp.status_code == 400, resp.text
        assert "'pdf'" in resp.json()["detail"] and "csv" in resp.json()["detail"]

    def test_a_report_in_any_format_but_pdf_is_a_400(self, client, session):
        resp = _export(client, session, export_type="report", format="html")
        assert resp.status_code == 400, resp.text

    def test_file_id_must_belong_to_the_session(self, client, session, db_session):
        other = _session(client, SPECIES)
        foreign = db_session.query(DataFile).filter_by(session_id=other, file_type="microbiome").first()
        resp = _export(client, session, file_id=foreign.id)
        assert resp.status_code == 404, resp.text
        assert str(foreign.id) in resp.json()["detail"]
        own = db_session.query(DataFile).filter_by(session_id=session, file_type="microbiome").first()
        assert _export(client, session, file_id=own.id).status_code == 201

    def test_write_table_refuses_a_format_it_cannot_write(self, tmp_path):
        with pytest.raises(ValueError, match="Unsupported export format"):
            write_table(pd.DataFrame({"a": [1]}), str(tmp_path / "t.pdf"), "pdf")


# ──────────────────────────────────────────────────────────────────────────────
# downloading what was exported
# ──────────────────────────────────────────────────────────────────────────────

class TestDownload:
    @pytest.fixture
    def session(self, client):
        return _session(client, SPECIES)

    def _exported(self, client, session, **body):
        resp = _export(client, session, **body)
        assert resp.status_code == 201, resp.text
        return resp.json()

    def _served_name(self, resp):
        return resp.headers["content-disposition"].split("filename=")[-1]

    def test_a_result_downloaded_after_the_report_is_the_result(self, client, session):
        job_id = _run_alpha(client, session)
        result = self._exported(client, session, export_type="result", format="json", job_id=job_id)
        report = client.post(f"/api/v1/sessions/{session}/export/report")
        assert report.status_code == 200 and report.content[:5] == b"%PDF-", report.text[:200]
        # make the report unambiguously the newest file, whatever the clock resolution
        reports = sorted((Path(settings.UPLOAD_DIR) / session / "exports").glob("*.pdf"))
        assert reports, "the report route wrote no PDF into the exports folder"
        later = reports[-1].stat().st_mtime + 10
        os.utime(reports[-1], (later, later))

        downloaded = client.get(result["download_url"])
        assert downloaded.status_code == 200
        assert self._served_name(downloaded) == f'"result_{job_id}.json"'
        assert isinstance(json.loads(downloaded.content), dict)

        # and the report route's own PDF can be fetched by id as well
        report_by_id = client.get(f"/api/v1/sessions/{session}/export/download?export_id={session}_report_pdf")
        assert report_by_id.status_code == 200 and report_by_id.content[:5] == b"%PDF-"

    def test_the_download_url_names_the_export(self, client, session):
        job_id = _run_alpha(client, session)
        result = self._exported(client, session, export_type="result", format="json", job_id=job_id)
        assert result["export_id"] == f"{session}_result_{job_id}_json"
        assert result["download_url"].endswith(f"?export_id={session}_result_{job_id}_json&file=result_{job_id}.json")

    def test_export_id_alone_names_the_file(self, client, session):
        job_id = _run_alpha(client, session)
        self._exported(client, session, export_type="result", format="json", job_id=job_id)
        self._exported(client, session)
        resp = client.get(f"/api/v1/sessions/{session}/export/download?export_id={session}_result_{job_id}_json")
        assert resp.status_code == 200 and self._served_name(resp) == f'"result_{job_id}.json"'
        # a result id without the job, as older responses built it
        resp = client.get(f"/api/v1/sessions/{session}/export/download?export_id={session}_result_json")
        assert resp.status_code == 200 and self._served_name(resp) == f'"result_{job_id}.json"'
        resp = client.get(f"/api/v1/sessions/{session}/export/download?export_id={session}_data_csv")
        assert resp.status_code == 200 and self._served_name(resp) == '"data_export.csv"'
        assert b"s__Escherichia_coli" in resp.content

    def test_two_results_of_one_session_are_told_apart(self, client, session):
        first = _run_alpha(client, session)
        second = _run_alpha(client, session, indices=["shannon"])
        assert second != first
        self._exported(client, session, export_type="result", format="json", job_id=first)
        self._exported(client, session, export_type="result", format="json", job_id=second)
        resp = client.get(f"/api/v1/sessions/{session}/export/download?export_id={session}_result_{first}_json")
        assert resp.status_code == 200
        assert self._served_name(resp) == f'"result_{first}.json"'

    def test_another_sessions_export_id_is_not_served(self, client, session):
        job_id = _run_alpha(client, session)
        self._exported(client, session, export_type="result", format="json", job_id=job_id)
        stranger = "00000000-0000-0000-0000-000000000000"
        resp = client.get(f"/api/v1/sessions/{session}/export/download?export_id={stranger}_result_{job_id}_json")
        assert resp.status_code == 404, resp.text

    def test_a_file_name_cannot_leave_the_export_folder(self, client, session):
        job_id = _run_alpha(client, session)
        self._exported(client, session, export_type="result", format="json", job_id=job_id)
        for name in ("../../../../etc/passwd", "..%2F..%2F..%2Fetc%2Fpasswd", f"result_{job_id}.json/.."):
            resp = client.get(f"/api/v1/sessions/{session}/export/download?file={name}")
            assert resp.status_code == 404, (name, resp.status_code, resp.text[:120])

    def test_nothing_exported_yet_is_a_404(self, client, session):
        assert client.get(f"/api/v1/sessions/{session}/export/download?export_id={session}_data_csv").status_code == 404
        assert client.get(f"/api/v1/sessions/{session}/export/download").status_code == 404

    def test_an_unknown_export_type_in_the_id_is_a_404(self, client, session):
        self._exported(client, session)
        assert client.get(f"/api/v1/sessions/{session}/export/download?export_id={session}_secret_csv").status_code == 404
