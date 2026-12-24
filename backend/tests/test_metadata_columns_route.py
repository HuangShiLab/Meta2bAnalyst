"""/sessions/{id}/metadata/columns lists every metadata file of a multi-site session.

A multi-site session carries one metadata file per body site. The endpoint read
the newest file only, so the site column (``Position``: S in saliva, U in urine)
showed a single level, the page's selectors dropped it, and the Multi-site page
took ``Gender`` -- the categorical column with the fewest levels -- as the site.
"""
import io

import pandas as pd


def _upload(client, sid, name, ftype, content):
    resp = client.post(f"/api/v1/sessions/{sid}/upload", data={"file_type": ftype},
                       files={"file": (name, io.BytesIO(content.encode()), "application/octet-stream")})
    assert resp.status_code in (200, 201, 202), resp.text[:300]


def _frame(group, position, index):
    return pd.DataFrame({"Group": group, "Gender": ["F", "M"] * (len(index) // 2), "Position": position}, index=index)


def _columns(client, sid):
    resp = client.get(f"/api/v1/sessions/{sid}/metadata/columns")
    assert resp.status_code == 200, resp.text[:300]
    body = resp.json()
    return body, {c["name"]: c for c in body["columns"]}


class TestMultiSiteMetadata:
    def test_the_site_column_is_seen_with_both_levels(self, client):
        sid = client.post("/api/v1/sessions", json={"name": "multi-site metadata"}).json()["id"]
        saliva = _frame(["a"] * 6, "S", [f"s{i}" for i in range(6)])
        urine = _frame(["b"] * 6, "U", [f"u{i}" for i in range(6)])
        _upload(client, sid, "urine.tsv", "metadata", urine.to_csv(sep="\t"))
        body, cols = _columns(client, sid)
        assert body["n_samples"] == 6 and cols["Position"]["n_levels"] == 1
        _upload(client, sid, "saliva.tsv", "metadata", saliva.to_csv(sep="\t"))
        body, cols = _columns(client, sid)
        assert body["n_samples"] == 12 and set(body["sample_ids"]) == set(saliva.index) | set(urine.index)
        assert cols["Position"]["values"] == ["S", "U"] and cols["Position"]["is_categorical"]
        assert cols["Group"]["values"] == ["a", "b"]

    def test_a_reuploaded_metadata_still_wins_for_its_samples(self, client):
        # the usual "upload the corrected metadata again": newest wins, as get_metadata_df does
        sid = client.post("/api/v1/sessions", json={"name": "metadata twice"}).json()["id"]
        index = [f"s{i}" for i in range(6)]
        _upload(client, sid, "old.tsv", "metadata", _frame(["x"] * 6, "S", index).to_csv(sep="\t"))
        _upload(client, sid, "new.tsv", "metadata", _frame(["y"] * 6, "S", index).to_csv(sep="\t"))
        body, cols = _columns(client, sid)
        assert body["n_samples"] == 6 and cols["Group"]["values"] == ["y"]
