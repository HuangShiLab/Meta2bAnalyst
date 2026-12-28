"""plan-from-paper when the LLM is unavailable: known papers get the
platform's saved plan (with its provenance), unknown papers get an
actionable 503 / 429 / 422.  No LLM call is made anywhere in this file."""
import io
import json
from pathlib import Path

import pytest

import app.services.paper_to_plan as p2p
from app.agent.planner import AnalysisPlanner
from app.services import llm_client as lc
from app.services.known_papers import (
    KNOWN_PAPERS_DIR,
    extract_dois,
    list_known_papers,
    load_known_papers,
    match_known_paper,
    normalise_doi,
    saved_plan_result,
)
from app.services.paper_to_plan import PaperPlanError

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "paper_plans"
PAPER_IDS = {"huang2021_mbio", "lloydprice2019_ibd", "shibl2025_oral_obesity",
             "zhang2026_multisite", "zhou2019_prediabetes"}
ZHANG_DOI = "10.1186/s40168-026-02405-w"
PAD = "Plasma metabolites were profiled by untargeted LC-MS/MS. " * 12
# an unknown paper: no known identifier, no known title
UNKNOWN_TEXT = ("We collected saliva samples from 60 participants. " * 5 +
                "Beta diversity was assessed by PCoA on Bray-Curtis distances "
                "and group differences tested with PERMANOVA (999 permutations). " * 3)


def _paper_text(rec, with_doi=True):
    head = f"{rec['title']}\n{rec['authors_short']} {rec['year']}, {rec['journal']}\n"
    if with_doi:
        head += f"https://doi.org/{rec['doi']}\n"
    return head + PAD


def _zhang_text():
    return _paper_text(load_known_papers()["zhang2026_multisite"])


RATE_LIMITED_MSG = ("LLM rate-limited (HTTP 429) after 3 backoff retries (100 s): "
                    "1302 The API rate limit reached")


class _RateLimited:
    """A provider that refused every retry (what KimiLLMClient.chat raises)."""
    available = True
    model = "glm-test"

    def chat(self, *a, **k):
        raise lc.LLMRateLimited(RATE_LIMITED_MSG, status=429, detail="1302 The API rate limit reached",
                                attempts=3, waited=100.0)


class _Empty:
    available = True

    def chat(self, *a, **k):
        return None


class _Garbage:
    available = True

    def chat(self, *a, **k):
        return "I am sorry, I cannot help with that. {{{"


class _NoValidSteps:
    available = True

    def chat(self, *a, **k):
        return json.dumps({"steps": [{"module": "nope"}], "analyses_found": [],
                           "unmatched_analyses": []})


class _ListAnswer:
    """Valid JSON, but not a plan object (no .get on a list)."""
    available = True

    def chat(self, *a, **k):
        return "[{\"module\": \"microbiome_pcoa\"}]"


class _Unconfigured:
    available = False

    def chat(self, *a, **k):  # pragma: no cover - must never be reached
        raise AssertionError("an unconfigured client must not be called")


class _Timeout:
    available = True

    def chat(self, *a, **k):
        raise TimeoutError("timed out")


FAILING_CLIENTS = [_RateLimited(), _Empty(), _Garbage(), _ListAnswer(), _NoValidSteps(),
                   _Unconfigured(), _Timeout()]


def _use(monkeypatch, obj):
    monkeypatch.setattr(lc, "_llm_client", obj)


# ─────────────────────────────── the records

class TestRecords:
    def test_five_papers_with_verified_citations(self):
        recs = load_known_papers()
        assert set(recs) == PAPER_IDS
        for rec in recs.values():
            assert rec["doi"] == rec["doi"].lower() and rec["doi"].startswith("10.")
            assert rec["title"] and rec["authors_short"] and rec["journal"] and rec["year"]
            assert rec["citation_verified"] and rec["saved"] and rec["provenance"]
            assert all(p.parent == KNOWN_PAPERS_DIR for p in KNOWN_PAPERS_DIR.glob("*.json"))

    def test_saved_steps_are_the_regression_fixtures(self):
        for pid, rec in load_known_papers().items():
            fixture = json.loads((FIXTURE_DIR / f"{pid}.json").read_text())
            assert rec["steps"] == fixture["steps"], pid

    def test_every_saved_step_validates(self):
        for pid, rec in load_known_papers().items():
            steps = AnalysisPlanner._validate_llm_steps(rec["steps"])
            assert len(steps) == len(rec["steps"]), pid
            assert steps[0].module == "data_validator"

    def test_listing_hides_steps_and_is_newest_first(self):
        listing = list_known_papers()
        assert [p["id"] for p in listing][0] == "zhang2026_multisite"
        assert all("steps" not in p for p in listing)
        assert all(p["n_steps"] > 1 for p in listing)


# ─────────────────────────────── matching

class TestMatching:
    def test_every_paper_is_matched_by_its_title_and_by_its_doi(self):
        for pid, rec in load_known_papers().items():
            by_title = match_known_paper(_paper_text(rec, with_doi=False))
            assert by_title["id"] == pid and by_title["matched_by"] == "title"
            first_page = f"{rec['journal']} {rec['year']}. https://doi.org/{rec['doi']}\n" + PAD
            by_doi = match_known_paper(first_page)
            assert by_doi["id"] == pid and by_doi["matched_by"] == "doi"

    def test_doi_forms(self):
        rec = load_known_papers()["huang2021_mbio"]
        for form in ("10.1128/mbio.03281-20", "https://doi.org/10.1128/MBIO.03281-20",
                     "doi:10.1128/mbio.03281-20", "(10.1128/mbio.03281-20)."):
            assert match_known_paper(f"mBio 2021. {form} {PAD}")["id"] == rec["id"]

    def test_pmid_and_pmcid_footer(self):
        m = match_known_paper(f"Microbiome article text. PMID: 41952172 PMCID: PMC13181886. {PAD}")
        assert m["id"] == "zhang2026_multisite" and m["matched_by"] == "pmid"

    def test_title_survives_line_breaks_and_case(self):
        m = match_known_paper("CROSS-BODY SITE MICROBIAL INTERACTIONS INFLUENCE THE HUMAN\n"
                              "PLASMA METABOLOME. " + PAD)
        assert m["id"] == "zhang2026_multisite" and m["matched_by"] == "title"

    def test_a_paper_that_cites_a_known_one_is_not_it(self):
        rec = load_known_papers()["zhang2026_multisite"]
        refs = (PAD * 200 + "\nReferences\n1. Zhang et al. " + rec["title"] +
                f" Microbiome 2026. doi:{rec['doi']}")
        assert match_known_paper(refs) is None

    def test_a_citation_on_page_one_does_not_overshadow_the_paper_itself(self):
        rec = load_known_papers()["zhang2026_multisite"]
        other = load_known_papers()["huang2021_mbio"]
        text = (f"{other['title']}\nThis work extends our gingival study (doi:{rec['doi']}).\n"
                f"https://doi.org/{other['doi']}\n" + PAD)
        assert match_known_paper(text)["id"] == "huang2021_mbio"

    def test_unrelated_or_partial_text_matches_nothing(self):
        assert match_known_paper(UNKNOWN_TEXT) is None
        assert match_known_paper("") is None
        assert match_known_paper("Cross-body site microbial interactions " + PAD) is None

    def test_extract_dois_and_normalise(self):
        found = extract_dois(f"see 10.1186/s40168-026-02405-w, and https://doi.org/10.1038/S41586-019-1237-9. p=0.05")
        assert [d for _, d in found] == [ZHANG_DOI, "10.1038/s41586-019-1237-9"]
        assert normalise_doi("https://dx.doi.org/10.1/X;") == "10.1/x"


# ─────────────────────────────── plan_from_text fallback

class TestFallback:
    @pytest.mark.parametrize("failing", FAILING_CLIENTS,
                             ids=["rate-limited", "no-content", "garbage", "list-answer",
                                  "no-valid-steps", "unconfigured", "timeout"])
    def test_known_paper_gets_the_saved_plan_whatever_went_wrong(self, monkeypatch, failing):
        _use(monkeypatch, failing)
        out = p2p.plan_from_text(_zhang_text())
        assert out["plan_provenance"] == "saved_plan"
        assert out["saved_plan"]["id"] == "zhang2026_multisite"
        assert out["saved_plan"]["doi"] == ZHANG_DOI
        assert out["saved_plan"]["reason"]
        plan = out["plan"]
        assert len(plan.steps) == 9
        assert "Zhang et al. 2026" in plan.query and ZHANG_DOI in plan.query
        # the provenance travels with the plan itself, not only in the envelope
        assert any("Saved plan" in n and "NOT re-read" in n for n in plan.notes)
        assert out["unmatched_analyses"]  # what the paper did but the platform cannot
        if isinstance(failing, _RateLimited):
            assert out["saved_plan"]["llm_error"] == RATE_LIMITED_MSG
            assert out["saved_plan"]["reason"] == RATE_LIMITED_MSG

    def test_all_five_papers_fall_back(self, monkeypatch):
        _use(monkeypatch, _RateLimited())
        for pid, rec in load_known_papers().items():
            out = p2p.plan_from_text(_paper_text(rec))
            assert out["saved_plan"]["id"] == pid
            assert len(out["plan"].steps) == len(rec["steps"])
            assert out["plan"].steps[0].module == "data_validator"

    def test_saved_plan_is_a_proposal_not_a_decision(self, monkeypatch):
        _use(monkeypatch, _RateLimited())
        rec = match_known_paper(_zhang_text())
        out = saved_plan_result(rec, "LLM unavailable")
        assert "confirmed" not in out
        assert "Review it" in " ".join(out["plan"].notes)

    def test_fresh_reading_is_preferred_when_the_llm_works(self, monkeypatch):
        class _Fresh:
            available = True

            def chat(self, *a, **k):
                return json.dumps({"analyses_found": ["PERMANOVA"], "unmatched_analyses": [],
                                   "steps": [{"id": "step1_validate", "module": "data_validator"},
                                             {"id": "step2", "module": "microbiome_pcoa"}]})

        _use(monkeypatch, _Fresh())
        out = p2p.plan_from_text(_zhang_text())
        assert out["plan_provenance"] == "llm" and out["saved_plan"] is None
        assert [s.module for s in out["plan"].steps] == ["data_validator", "microbiome_pcoa"]

    @pytest.mark.parametrize("failing", FAILING_CLIENTS,
                             ids=["rate-limited", "no-content", "garbage", "list-answer",
                                  "no-valid-steps", "unconfigured", "timeout"])
    def test_unknown_paper_fails_as_before(self, monkeypatch, failing):
        _use(monkeypatch, failing)
        with pytest.raises(Exception) as ei:
            p2p.plan_from_text(UNKNOWN_TEXT)
        e = ei.value
        if isinstance(failing, _RateLimited):
            assert isinstance(e, lc.LLMRateLimited) and not isinstance(e, ValueError)
        elif isinstance(failing, _Timeout):
            assert isinstance(e, TimeoutError)
        elif isinstance(failing, _Unconfigured):
            assert isinstance(e, PaperPlanError) and e.kind == "unconfigured" and "not configured" in str(e)
        elif isinstance(failing, _Empty):
            assert isinstance(e, PaperPlanError) and e.kind == "unusable" and "no content" in str(e)
        elif isinstance(failing, _Garbage):
            assert isinstance(e, PaperPlanError) and "truncated" in str(e)
        elif isinstance(failing, _ListAnswer):
            assert isinstance(e, PaperPlanError) and "not a plan object" in str(e)
        else:
            assert isinstance(e, PaperPlanError) and "no valid platform steps" in str(e)

    def test_daily_quota_is_named_and_typed(self, monkeypatch):
        monkeypatch.setenv("M2B_LLM_DAILY_QUOTA", "2")
        lc._DAILY_COUNTERS[lc._today_user_key()] = 2
        lc._DAILY_LOADED.add(lc._today_user_key())
        _use(monkeypatch, _Empty())
        with pytest.raises(PaperPlanError) as ei:
            p2p.plan_from_text(UNKNOWN_TEXT)
        assert ei.value.kind == "quota" and "daily LLM quota is used up (2/2 calls today)" in str(ei.value)
        # a known paper is still served, and the reason says why
        out = p2p.plan_from_text(_zhang_text())
        assert "daily LLM quota" in out["saved_plan"]["reason"]

    def test_short_text_is_rejected_even_for_a_known_paper(self, monkeypatch):
        _use(monkeypatch, _RateLimited())
        with pytest.raises(PaperPlanError, match="too short"):
            p2p.plan_from_text(f"https://doi.org/{ZHANG_DOI}")


# ─────────────────────────────── the endpoint

class TestEndpoint:
    def test_known_paper_is_served_during_a_rate_limit(self, client, monkeypatch):
        _use(monkeypatch, _RateLimited())
        resp = client.post("/api/v1/agent/plan-from-paper", data={"paper_text": _zhang_text()})
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert payload["plan_provenance"] == "saved_plan"
        assert payload["saved_plan"]["doi"] == ZHANG_DOI
        assert payload["saved_plan"]["matched_by"] in {"doi", "title"}
        assert payload["plan"]["n_steps"] == 9
        assert payload["confirmed"] is False
        assert payload["source"]["type"] == "text"
        assert any("Saved plan" in n for n in payload["plan"]["notes"])

    def test_known_paper_pdf_upload(self, client, monkeypatch):
        from pypdf import PdfWriter
        buf = io.BytesIO()
        w = PdfWriter()
        w.add_blank_page(width=72, height=72)
        w.write(buf)
        buf.seek(0)
        _use(monkeypatch, _Unconfigured())
        monkeypatch.setattr(p2p, "extract_pdf_text", lambda raw: _zhang_text())
        resp = client.post("/api/v1/agent/plan-from-paper",
                           files={"file": ("s40168-026-02405-w.pdf", buf, "application/pdf")})
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert payload["plan_provenance"] == "saved_plan"
        assert payload["source"]["filename"] == "s40168-026-02405-w.pdf"

    def test_unknown_paper_under_a_rate_limit_is_503_with_retry_after(self, client, monkeypatch):
        _use(monkeypatch, _RateLimited())
        resp = client.post("/api/v1/agent/plan-from-paper", data={"paper_text": UNKNOWN_TEXT})
        assert resp.status_code == 503, resp.text
        assert resp.headers["retry-after"].isdigit()
        detail = resp.json()["detail"]
        assert "rate-limited the request (HTTP 429) after 3 backoff retries (100 s" in detail
        assert "provider said: 1302 The API rate limit reached" in detail
        assert "wait about" in detail and "rule-based planner" in detail
        assert "Zhang et al. 2026 (Microbiome)" in detail
        assert "API key" in detail

    def test_retry_after_header_follows_the_cooldown(self, client, monkeypatch):
        """A second attempt inside the cooldown raises at once (attempts=0);
        the header then comes from the process-wide cooldown."""
        monkeypatch.setenv("LLM_RATE_LIMIT_COOLDOWN", "300")
        lc._RATE_LIMITED_UNTIL = lc.time.monotonic() + 200
        lc._LAST_REFUSAL.update(status=429, detail="1302 busy", attempts=3)

        class _Cooling(_RateLimited):
            def chat(self, *a, **k):
                raise lc.LLMRateLimited("LLM provider still refusing requests (200 s of cooldown left; "
                                        "last error: 1302 busy)", status=429, detail="1302 busy",
                                        retry_after=lc.rate_limit_status()["retry_in"])

        _use(monkeypatch, _Cooling())
        resp = client.post("/api/v1/agent/plan-from-paper", data={"paper_text": UNKNOWN_TEXT})
        assert resp.status_code == 503
        assert 195 <= int(resp.headers["retry-after"]) <= 201

    def test_unknown_paper_with_daily_quota_used_up_is_429(self, client, monkeypatch):
        monkeypatch.setenv("M2B_LLM_DAILY_QUOTA", "2")
        lc._DAILY_COUNTERS[lc._today_user_key()] = 2
        lc._DAILY_LOADED.add(lc._today_user_key())
        _use(monkeypatch, _Empty())
        resp = client.post("/api/v1/agent/plan-from-paper", data={"paper_text": UNKNOWN_TEXT})
        assert resp.status_code == 429
        assert "daily LLM quota is used up (2/2 calls today)" in resp.json()["detail"]

    def test_unconfigured_names_the_papers_that_still_work(self, client, monkeypatch):
        _use(monkeypatch, _Unconfigured())
        resp = client.post("/api/v1/agent/plan-from-paper", data={"paper_text": UNKNOWN_TEXT})
        assert resp.status_code == 422
        detail = resp.json()["detail"]
        assert "not configured" in detail and "Papers with a saved plan" in detail
        assert "Zhang et al. 2026 (Microbiome)" in detail

    def test_transport_error_stays_502(self, client, monkeypatch):
        _use(monkeypatch, _Timeout())
        resp = client.post("/api/v1/agent/plan-from-paper", data={"paper_text": UNKNOWN_TEXT})
        assert resp.status_code == 502
        assert "LLM analysis failed: timed out" in resp.json()["detail"]

    def test_fresh_reading_is_marked_as_such(self, client, monkeypatch):
        class _Fresh:
            available = True

            def chat(self, *a, **k):
                return json.dumps({"steps": [{"id": "step1_validate", "module": "data_validator"},
                                             {"id": "step2", "module": "microbiome_pcoa"}]})

        _use(monkeypatch, _Fresh())
        resp = client.post("/api/v1/agent/plan-from-paper", data={"paper_text": UNKNOWN_TEXT})
        assert resp.status_code == 200, resp.text
        assert resp.json()["plan_provenance"] == "llm" and resp.json()["saved_plan"] is None


class TestBuiltWith:
    """Every paper plan says which model read the paper and over which registry.

    A saved plan predates modules of the current registry; the record is what the
    interface shows beside the plan before the user confirms it.
    """

    def _fresh(self):
        class _Fresh:
            available = True
            model = "some-model-1"
            provider = "some-provider"

            def chat(self, *a, **k):
                return json.dumps({"steps": [{"id": "step1_validate", "module": "data_validator"},
                                             {"id": "step2", "module": "microbiome_pcoa"}]})

        return _Fresh()

    def test_fresh_reading_names_model_date_and_registry(self, monkeypatch):
        from app.agent.module_registry import MODULE_REGISTRY

        _use(monkeypatch, self._fresh())
        out = p2p.plan_from_text(UNKNOWN_TEXT)
        bw = out["built_with"]
        assert bw["kind"] == "fresh reading of the uploaded file"
        assert bw["model"] == "some-model-1" and bw["provider"] == "some-provider"
        assert bw["registry_modules"] == bw["registry_modules_now"] == len(MODULE_REGISTRY)
        assert bw["how_it_was_made"] is None
        assert len(bw["on"]) == 10 and bw["on"][4] == "-"

    def test_fresh_reading_without_model_attributes_still_answers(self, monkeypatch):
        class _Bare:
            available = True

            def chat(self, *a, **k):
                return json.dumps({"steps": [{"id": "step1_validate", "module": "data_validator"},
                                             {"id": "step2", "module": "microbiome_pcoa"}]})

        _use(monkeypatch, _Bare())
        bw = p2p.plan_from_text(UNKNOWN_TEXT)["built_with"]
        assert bw["model"] is None and bw["registry_modules"] > 0

    def test_saved_plan_carries_its_date_its_model_and_the_current_count(self, monkeypatch):
        from app.agent.module_registry import MODULE_REGISTRY
        from app.services.known_papers import load_known_papers

        _use(monkeypatch, _RateLimited())
        out = saved_plan_result(match_known_paper(_zhang_text()), "LLM unavailable")
        bw = out["built_with"]
        assert bw["kind"] == "saved plan" and bw["on"] == "2026-11-30"
        assert bw["registry_modules"] is None                    # not reconstructed
        assert bw["registry_modules_now"] == len(MODULE_REGISTRY)
        assert bw["how_it_was_made"] and "model" not in (bw["model"] or "")
        for rec in load_known_papers().values():
            got = saved_plan_result(rec, "LLM unavailable")["built_with"]
            assert got["on"] == rec["saved"] and got["how_it_was_made"] == rec["provenance"]
            if "(moonshot-v1-8k)" in rec["provenance"]:
                assert got["model"] == "moonshot-v1-8k"
            if "not recorded" in rec["provenance"] or "by hand" in rec["provenance"]:
                assert got["model"] is None

    def test_endpoint_returns_the_record(self, client, monkeypatch):
        _use(monkeypatch, self._fresh())
        resp = client.post("/api/v1/agent/plan-from-paper", data={"paper_text": UNKNOWN_TEXT})
        assert resp.status_code == 200, resp.text
        assert resp.json()["built_with"]["model"] == "some-model-1"
