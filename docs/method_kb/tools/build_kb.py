#!/usr/bin/env python3
"""
build_kb.py - verify, enrich and download PDFs for the Meta2bAnalyst method knowledge base.

Pipeline per curated entry:
  1. DOI verification (CrossRef; DataCite fallback for arXiv 10.48550 DOIs;
     bibliographic search fallback when the guess 404s or doi is null).
  2. Metadata backfill from CrossRef (title/year/journal/first author).
  3. PMID/PMCID/OA lookup via Europe PMC REST (www.ebi.ac.uk) + PubMed esearch fallback.
  4. Unpaywall OA check (email: shihuang@hku.hk).
  5. OA PDF download attempt (serial, >=1s per host, max 2 candidates, denylisted
     hosts skipped, %PDF magic + >20 KB validation).
  6. Write method_kb.json + failures.json + stats.json.

Legal constraints honoured: OA links only, no credentials, no paywall scraping.
Pacing: serial requests, >=1s between calls to the same host, <=2 retries with
exponential backoff.
"""
import html
import json
import os
import re
import sys
import time
import urllib.parse

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
KB = os.path.dirname(HERE)                    # docs/method_kb
REPO = os.path.dirname(os.path.dirname(KB))   # repo root
CURATED = os.path.join(HERE, "curated_entries.json")
OVERRIDES = os.path.join(HERE, "overrides.json")
CACHE = os.path.join(HERE, "cache.json")
OUT_JSON = os.path.join(KB, "method_kb.json")
OUT_FAILURES = os.path.join(HERE, "failures.json")
OUT_STATS = os.path.join(HERE, "stats.json")
PDF_DIR = os.path.join(KB, "pdfs")
REGISTRY = os.path.join(REPO, "backend", "app", "agent", "module_registry.py")

EMAIL = "shihuang@hku.hk"
NCBI_TOOL = "meta2banalyst-methodkb"

MIN_HOST_GAP = 1.0
MAX_RETRIES = 2
PDF_MIN_BYTES = 20 * 1024

# Hosts verified (2026-11-29 egress test) to refuse/soft-block bot PDF GETs.
PDF_HOST_DENYLIST = {
    "pmc.ncbi.nlm.nih.gov",     # reCAPTCHA
    "europepmc.org",            # network-level 403
    "www.ebi.ac.uk",            # API host; PDF render endpoint not a plain GET target here
    "www.biorxiv.org",          # WAF 429
    "www.medrxiv.org",          # same WAF family
}

S = requests.Session()
S.headers.update({
    "User-Agent": "meta2banalyst-methodkb/1.0 (mailto:%s)" % EMAIL,
    "Accept": "application/json,text/plain,*/*",
})

_last_ts = {}


def host_of(url):
    m = re.match(r"https?://([^/]+)", url)
    return m.group(1).lower() if m else ""


def throttle(url):
    h = host_of(url)
    now = time.time()
    gap = MIN_HOST_GAP - (now - _last_ts.get(h, 0.0))
    if gap > 0:
        time.sleep(gap)
    _last_ts[h] = time.time()


def get(url, params=None, timeout=30, stream=False):
    """GET with pacing + max 2 retries with exponential backoff on 429/5xx/timeout."""
    attempt = 0
    while True:
        throttle(url)
        try:
            r = S.get(url, params=params, timeout=timeout, stream=stream)
            if r.status_code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES:
                attempt += 1
                time.sleep(1.5 * (2 ** attempt))
                continue
            return r
        except requests.RequestException:
            if attempt < MAX_RETRIES:
                attempt += 1
                time.sleep(1.5 * (2 ** attempt))
                continue
            return None


def jget(url, params=None):
    r = get(url, params=params)
    if r is None:
        return None, "network_error"
    if r.status_code != 200:
        return None, "http_%d" % r.status_code
    try:
        return r.json(), None
    except ValueError:
        return None, "bad_json"


# ---------------------------------------------------------------- CrossRef ---
def crossref_work(doi):
    url = "https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="")
    r = get(url, params={"mailto": EMAIL})
    if r is None:
        return None, "network_error"
    if r.status_code == 404:
        return None, "404"
    if r.status_code != 200:
        return None, "http_%d" % r.status_code
    try:
        msg = r.json().get("message", {})
    except ValueError:
        return None, "bad_json"
    year = None
    for key in ("issued", "published-print", "published-online"):
        dp = msg.get(key, {}).get("date-parts", [[None]])
        if dp and dp[0] and dp[0][0]:
            year = dp[0][0]
            break
    authors = msg.get("author") or []
    first = None
    if authors:
        first = authors[0].get("family") or authors[0].get("name")
    return {
        "doi": msg.get("DOI", doi).lower(),
        "title": (msg.get("title") or [None])[0],
        "year": year,
        "journal": (msg.get("container-title") or [None])[0],
        "first_author": first,
        "n_authors": len(authors),
        "type": msg.get("type"),
        "publisher": msg.get("publisher"),
    }, None


def crossref_search(q, rows=5):
    data, err = jget(
        "https://api.crossref.org/works",
        params={"query.bibliographic": q, "rows": rows, "mailto": EMAIL},
    )
    if err:
        return []
    out = []
    for it in data.get("message", {}).get("items", []):
        year = None
        dp = it.get("issued", {}).get("date-parts", [[None]])
        if dp and dp[0] and dp[0][0]:
            year = dp[0][0]
        authors = it.get("author") or []
        first = authors[0].get("family") if authors else None
        out.append({
            "doi": it.get("DOI"),
            "title": (it.get("title") or [""])[0],
            "year": year,
            "journal": (it.get("container-title") or [""])[0] or None,
            "first_author": first,
            "type": it.get("type"),
        })
    return out


def datacite_work(doi):
    data, err = jget("https://api.datacite.org/dois/" + urllib.parse.quote(doi, safe=""))
    if err:
        return None, err
    att = data.get("data", {}).get("attributes", {})
    titles = att.get("titles") or [{}]
    year = att.get("publicationYear")
    cr = {
        "doi": att.get("doi", doi).lower(),
        "title": titles[0].get("title"),
        "year": year,
        "journal": att.get("publisher"),
        "first_author": None,
        "n_authors": 0,
        "type": "arXiv/" + (att.get("publisher") or "DataCite"),
    }
    return cr, None


# ------------------------------------------------------------------- EuropePMC
def epmc_lookup(doi=None, pmid=None, title=None):
    if doi and not doi.startswith("10.48550"):
        q = 'DOI:"%s"' % doi
    elif title:
        q = 'TITLE:"%s"' % title[:200]
    elif pmid:
        q = "EXT_ID:%s AND SRC:MED" % pmid
    else:
        return {}, None
    data, err = jget(
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
        params={"query": q, "format": "json", "pageSize": "3", "email": EMAIL},
    )
    if err:
        return {}, err
    res = (data.get("resultList", {}).get("result") or [])
    if not res:
        return {}, "empty"
    hit = res[0]
    urls = []
    for u in hit.get("fullTextUrlList", {}).get("fullTextUrlList", []) or []:
        if u.get("documentStyle") == "pdf" or (u.get("url") or "").lower().endswith(".pdf"):
            urls.append(u.get("url"))
    return {
        "pmid": hit.get("pmid"),
        "pmcid": hit.get("pmcid") or hit.get("id") if hit.get("source") == "PMC" else hit.get("pmcid"),
        "is_oa": hit.get("isOpenAccess") == "Y",
        "pdf_urls": urls,
    }, None


def pubmed_esearch(term):
    data, err = jget(
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
        params={"db": "pubmed", "term": term, "retmode": "json",
                "tool": NCBI_TOOL, "email": EMAIL, "retmax": "3"},
    )
    if err:
        return None, err
    ids = data.get("esearchresult", {}).get("idlist", [])
    return ids or None, None


# ----------------------------------------------------------------- Unpaywall --
def unpaywall(doi):
    data, err = jget(
        "https://api.unpaywall.org/v2/" + urllib.parse.quote(doi, safe=""),
        params={"email": EMAIL},
    )
    if err:
        return {}, err
    locs = data.get("oa_locations") or []
    pdf_urls = []
    for loc in locs:
        u = loc.get("url_for_pdf")
        if u:
            pdf_urls.append(u)
    best = data.get("best_oa_location") or {}
    if best.get("url_for_pdf") and best["url_for_pdf"] not in pdf_urls:
        pdf_urls.insert(0, best["url_for_pdf"])
    return {
        "is_oa": bool(data.get("is_oa")),
        "pdf_urls": pdf_urls,
        "oa_urls_nopdf": [l.get("url") for l in locs if l.get("url")][:2],
    }, None


# -------------------------------------------------------------- PDF download --
def pdf_safe_name(doi):
    return doi.replace("/", "_").replace("(", "_").replace(")", "_") + ".pdf"


def try_download(doi, candidates):
    tried = 0
    for url in candidates:
        host = host_of(url)
        if not host or host in PDF_HOST_DENYLIST:
            continue
        if tried >= 2:
            break
        tried += 1
        r = get(url, timeout=60, stream=True)
        if r is None or r.status_code != 200:
            continue
        ctype = (r.headers.get("Content-Type") or "").lower()
        if "application/pdf" not in ctype and "application/octet-stream" not in ctype:
            r.close()
            continue
        content = b""
        if hasattr(r, "content") and r.content:
            content = r.content
        else:
            try:
                content = r.raw.read(10 * 1024 * 1024)
            except Exception:
                content = b""
        if hasattr(r, "close"):
            try:
                r.close()
            except Exception:
                pass
        if not isinstance(content, (bytes, bytearray)) or len(content) <= PDF_MIN_BYTES:
            continue
        if content[:5] != b"%PDF-":
            continue
        name = pdf_safe_name(doi)
        path = os.path.join(PDF_DIR, name)
        with open(path, "wb") as fh:
            fh.write(content)
        return name, len(content)
    return None, 0


# --------------------------------------------------------------------- cache --
def load_cache():
    if os.path.exists(CACHE):
        with open(CACHE) as fh:
            return json.load(fh)
    return {}


def save_cache(cache):
    with open(CACHE, "w") as fh:
        json.dump(cache, fh, indent=1, sort_keys=True)


def norm_tokens(s):
    return set(re.findall(r"[a-z0-9]+", (s or "").lower()))


def clean_title(s):
    """Strip HTML tags/entities and collapse whitespace in CrossRef titles."""
    if not s:
        return s
    s = html.unescape(html.unescape(s or ""))
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def title_matches(expect, title):
    if not expect:
        return False
    toks = norm_tokens(expect)
    tt = norm_tokens(title)
    return bool(toks) and toks.issubset(tt)


# ---------------------------------------------------------------------- main --
def main():
    limit = None
    only = None
    args = sys.argv[1:]
    if "--limit" in args:
        limit = int(args[args.index("--limit") + 1])
    if "--only" in args:
        only = set(args[args.index("--only") + 1:])

    with open(CURATED) as fh:
        curated = json.load(fh)["entries"]
    overrides = {}
    if os.path.exists(OVERRIDES):
        with open(OVERRIDES) as fh:
            overrides = json.load(fh)
    cache = load_cache()
    os.makedirs(PDF_DIR, exist_ok=True)

    registry_modules = []
    with open(REGISTRY) as fh:
        for m in re.finditer(r'"([a-z0-9_]+)":\s*ModuleSpec\(', fh.read()):
            if m.group(1) not in registry_modules:
                registry_modules.append(m.group(1))

    included, failures, search_log = [], [], []
    n = 0
    for e in curated:
        eid = e["id"]
        if only and eid not in only:
            continue
        ov = overrides.get(eid, {})
        if ov.get("drop"):
            failures.append({"id": eid, "reason": "dropped_by_override"})
            continue
        doi = ov.get("doi", e.get("doi"))
        n += 1
        if ov.get("no_doi"):
            doi = None
        ckey = eid + "|" + str(doi)
        c = cache.get(ckey, {})

        # ---- stage 1: resolve + verify DOI
        doi_verified = False
        cr = None
        resolved_by = None
        if doi:
            if "crossref" not in c:
                c["crossref"], c["crossref_err"] = (crossref_work(doi) if not doi.startswith("10.48550")
                                                    else datacite_work(doi))
            cr, cerr = c.get("crossref"), c.get("crossref_err")
            if cr:
                doi_verified = True
            else:
                # DOI guess failed -> try bibliographic search if hint present
                q = ov.get("q") or e.get("q")
                if q:
                    if "search" not in c:
                        c["search"] = crossref_search(q)
                    cands = c.get("search") or []
                    expect = ov.get("expect") or e.get("expect")
                    pick = next((x for x in cands if title_matches(expect, x["title"])), None)
                    if pick and pick.get("doi"):
                        doi = pick["doi"]
                        if not str(doi).startswith("10.48550"):
                            cr, cerr = crossref_work(doi)
                        else:
                            cr, cerr = datacite_work(doi)
                        if cr:
                            c["crossref"], c["crossref_err"] = cr, cerr
                            doi_verified = True
                            resolved_by = "search"
                    c["search_picked"] = pick
        else:
            q = (ov.get("q") or e.get("q")) if not ov.get("no_doi") else None
            if q:
                if "search" not in c:
                    c["search"] = crossref_search(q)
                cands = c.get("search") or []
                expect = ov.get("expect") or e.get("expect")
                pick = next((x for x in cands if title_matches(expect, x["title"])), None)
                if pick and pick.get("doi"):
                    doi = pick["doi"]
                    if not str(doi).startswith("10.48550"):
                        cr, cerr = crossref_work(doi)
                    else:
                        cr, cerr = datacite_work(doi)
                    if cr:
                        c["crossref"], c["crossref_err"] = cr, cerr
                        doi_verified = True
                        resolved_by = "search"
                c["search_picked"] = pick

        # zenodo special (R packages)
        if not doi and (ov.get("zenodo_query") or e.get("zenodo_query")):
            zq = ov.get("zenodo_query") or e.get("zenodo_query")
            if "zenodo" not in c:
                data, err = jget("https://zenodo.org/api/records",
                                 params={"q": zq, "size": 3, "sort": "mostrecent"})
                hits = []
                if data:
                    for h in data.get("hits", {}).get("hits", []):
                        md = h.get("metadata", {})
                        hits.append({
                            "doi": h.get("doi"),
                            "title": (md.get("title") or ""),
                            "year": (md.get("publication_date") or "")[:4] or None,
                            "conceptdoi": h.get("conceptdoi"),
                        })
                c["zenodo"] = hits
            hits = c.get("zenodo") or []
            pick = next((x for x in hits if (x.get("doi") or "").startswith("10.5281/zenodo")), None)
            if pick:
                c["search_picked"] = pick
                search_log.append({"id": eid, "source": "zenodo", "hits": hits})
                # record as link-only software entry, verified via DataCite
                dd, derr = datacite_work(pick["doi"])
                if dd:
                    cr, doi_verified = dd, True
                    doi = pick["doi"]
                    c["crossref"], c["crossref_err"] = dd, derr

        pmid = ov.get("pmid", e.get("pmid"))
        if not doi_verified:
            # unverifiable: keep only if pmid exists (e.g., Mantel 1967) or no_doi forced
            if pmid:
                included.append(make_entry(e, ov, doi=None, pmid=str(pmid), pmcid=None,
                                           doi_verified=False, oa_status="no_fulltext",
                                           pdf_file=None, cr=None, resolved_by=None))
                cache[ckey] = c
                continue
            if (ov.get("q") or e.get("q")) and c.get("search"):
                search_log.append({"id": eid, "source": "crossref", "hits": c["search"]})
                if not (ov.get("expect") or e.get("expect")):
                    failures.append({"id": eid, "reason": "needs_manual_pick",
                                     "stage": "doi", "candidates": c["search"][:5]})
                else:
                    failures.append({"id": eid, "reason": "doi_unresolved_expect_mismatch",
                                     "stage": "doi", "candidates": c["search"][:5]})
            else:
                failures.append({"id": eid, "reason": "doi_verify_failed",
                                 "stage": "doi", "detail": (c.get("crossref_err") or "no_doi_no_query")})
            cache[ckey] = c
            continue

        # ---- stage 2: PMID / PMCID via Europe PMC, fallback PubMed
        title = (cr or {}).get("title") or e.get("title")
        if "epmc" not in c:
            c["epmc"], _ = epmc_lookup(doi=doi, title=title)
        ep = c.get("epmc") or {}
        pmid = ep.get("pmid") or pmid
        pmcid = ep.get("pmcid")
        if not pmid and not doi.startswith("10.48550"):
            if "esearch" not in c:
                ids, _ = pubmed_esearch('"%s"[Title]' % (title or "")[:250])
                c["esearch"] = ids
            ids = c.get("esearch")
            if ids and len(ids) == 1:
                pmid = str(ids[0])

        # ---- stage 3: Unpaywall
        if "unpaywall" not in c and not doi.startswith("10.48550"):
            c["unpaywall"], _ = unpaywall(doi)
        up = c.get("unpaywall") or {}
        is_oa = bool(up.get("is_oa")) or bool(ep.get("is_oa"))
        if doi.startswith("10.48550"):
            is_oa = True  # arXiv

        # ---- stage 4: PDF attempt
        pdf_file = None
        cands = list(up.get("pdf_urls") or []) + list(ep.get("pdf_urls") or [])
        if doi.startswith("10.48550/arXiv."):
            cands.insert(0, "https://arxiv.org/pdf/" + doi.split("arXiv.")[1])
        if pmcid and (ep.get("is_oa") or is_oa):
            cands.append("https://www.ebi.ac.uk/europepmc/webservices/rest/%s/fullTextPDF" % pmcid)
        # canonical PLoS printable URL when the DOI is PLoS and unpaywall had nothing
        if not cands and doi.startswith("10.1371/journal."):
            cands.append("https://journals.plos.org/%s/article/file?id=%s&type=printable"
                         % ("ploscompbiol" if "pcbi" in doi else
                            "plosone" if "pone" in doi else "plosbiology" if "pbio" in doi else "plos",
                            doi))
        if is_oa and cands:
            key = "pdf_" + pdf_safe_name(doi)
            if key in c and c[key].get("file"):
                pdf_file, _ = c[key]["file"], c[key]["bytes"]
            else:
                fname, nbytes = try_download(doi, cands)
                c[key] = {"file": fname, "bytes": nbytes, "tried": [u for u in cands
                           if host_of(u) not in PDF_HOST_DENYLIST][:2]}
                pdf_file = fname
        else:
            c["pdf_skip"] = "not_oa" if not is_oa else "no_candidates"

        if pdf_file:
            oa_status = "oa_downloaded"
        elif is_oa:
            oa_status = "oa_link_only"
        elif doi:
            oa_status = "paywalled_link_only"
        else:
            oa_status = "no_fulltext"

        included.append(make_entry(e, ov, doi=doi, pmid=(str(pmid) if pmid else None),
                                   pmcid=(pmcid if pmcid else None),
                                   doi_verified=doi_verified, oa_status=oa_status,
                                   pdf_file=("pdfs/" + pdf_file) if pdf_file else None,
                                   cr=cr, resolved_by=resolved_by))
        cache[ckey] = c
        if limit and n >= limit:
            break

    save_cache(cache)
    with open(OUT_JSON, "w") as fh:
        json.dump([{k: v for k, v in x.items() if not k.startswith("_")} for x in included],
                  fh, indent=1, ensure_ascii=False)
    with open(OUT_FAILURES, "w") as fh:
        json.dump(failures, fh, indent=1, ensure_ascii=False)
    if search_log:
        with open(os.path.join(HERE, "search_log.json"), "w") as fh:
            json.dump(search_log, fh, indent=1, ensure_ascii=False)

    # ---------------- summary ----------------
    n_entries = len(included)
    n_doi = sum(1 for x in included if x["doi"])
    n_ver = sum(1 for x in included if x["doi"] and x["doi_verified"])
    cov = {}
    for x in included:
        cov.setdefault(x["module"], []).append(x["type"])
    missing = [m for m in registry_modules if m not in cov
               or not any(t in ("original", "software") for t in cov[m])]
    oa = {}
    for x in included:
        oa[x["oa_status"]] = oa.get(x["oa_status"], 0) + 1
    fam = {}
    for x in included:
        f = x.get("_family")
        if f:
            fam.setdefault((x["module"], f), set()).add(x["type"])
    fam_bad = ["%s/%s" % k for k, v in fam.items()
               if not ("original" in v and "application" in v)]
    stats = {
        "entries": n_entries,
        "registry_modules": len(registry_modules),
        "modules_covered": len([m for m in registry_modules if m in cov]),
        "modules_missing_original_or_software": missing,
        "entries_with_doi": n_doi,
        "doi_verified": n_ver,
        "doi_verification_rate": round(n_ver / n_doi, 4) if n_doi else None,
        "oa_status": oa,
        "c_section_families_missing_pair": fam_bad,
        "failures": len(failures),
    }
    with open(OUT_STATS, "w") as fh:
        json.dump(stats, fh, indent=1, ensure_ascii=False)
    print(json.dumps(stats, indent=1))


def make_entry(e, ov, doi, pmid, pmcid, doi_verified, oa_status, pdf_file, cr, resolved_by):
    entry = {
        "module": e["module"],
        "method": e["method"],
        "type": e["type"],
        "title": clean_title((cr or {}).get("title")) or ov.get("title") or e.get("title"),
        "authors": ov.get("authors") or e.get("authors"),
        "year": (cr or {}).get("year") or ov.get("year") or e.get("year"),
        "journal": (cr or {}).get("journal") or ov.get("journal") or e.get("journal"),
        "doi": doi,
        "pmid": pmid,
        "pmcid": pmcid,
        "oa_status": oa_status,
        "pdf_file": pdf_file,
        "doi_verified": doi_verified,
        "notes": e.get("notes"),
    }
    if (cr or {}).get("first_author"):
        fa = cr["first_author"]
        entry["authors"] = fa + (" et al." if cr.get("n_authors", 0) > 1 else "")
    if resolved_by:
        entry["notes"] = (entry["notes"] or "") + " [DOI resolved via bibliographic search.]"
    if e.get("family"):
        entry["_family"] = e["family"]
    return entry


if __name__ == "__main__":
    main()
