"""Merge HMP/EMP-team methodology additions into method_kb.json.

Per entry: CrossRef DOI verify (title/year/author-team cross-check) ->
PubMed PMID (esearch by DOI) -> Europe PMC PMCID + OA flag -> Unpaywall OA ->
PDF download attempt from verified-friendly hosts only. Dedupes against
existing entries by lowercase DOI and by normalized-title similarity.
Zero retries beyond the task-file allowance (2, exponential backoff).
"""
import json
import re
import time
import urllib.request
import urllib.parse
from pathlib import Path

BASE = Path('/Users/macstudio/Downloads/meta2banalyst/docs/method_kb')
KB = BASE / 'method_kb.json'
EMAIL = 'shihuang@hku.hk'
UA = f'methodkb-merge/1.0 (mailto:{EMAIL})'
PDF_SAFE_HOSTS = ('nature.com', 'journals.plos.org', 'academic.oup.com',
                  'biomedcentral.com', 'bmcgenomics', 'elifesciences.org',
                  'frontiersin.org', 'jstatsoft.org', 'arxiv.org')


def get(url, headers=None, timeout=45):
    req = urllib.request.Request(url, headers={'User-Agent': UA, **(headers or {})})
    return urllib.request.urlopen(req, timeout=timeout)


def jget(url, tries=3):
    for i in range(tries):
        try:
            return json.load(get(url))
        except Exception as e:
            if i == tries - 1:
                print(f'    GET fail {url[:70]}: {e}')
                return None
            time.sleep(2 ** i)
    return None


def dl(url, tries=2):
    for i in range(tries):
        try:
            r = get(url, headers={'Accept': 'application/pdf'})
            return r.read()
        except Exception as e:
            if i == tries - 1:
                print(f'    DL fail {url[:70]}: {e}')
                return None
            time.sleep(2 ** i)
    return None


def norm_title(t):
    return re.sub(r'[^a-z0-9 ]', '', (t or '').lower()).strip()


def similar(a, b):
    a, b = set(norm_title(a).split()), set(norm_title(b).split())
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


kb = json.load(open(KB))
existing_dois = {(e.get('doi') or '').lower() for e in kb}
additions = json.load(open(BASE / 'tools' / 'hmp_emp_additions.json'))

merged, skipped = [], []
for e in additions:
    print(f"[{e['doi']}] {e['method']}")
    if e['doi'].lower() in existing_dois:
        print('    SKIP: doi already in KB'); skipped.append((e['doi'], 'dup-doi')); continue
    dup = next((k for k in kb if similar(k.get('title'), e['title']) >= 0.9), None)
    if dup:
        print(f"    SKIP: title~existing '{dup['doi']}'"); skipped.append((e['doi'], f"dup-title:{dup['doi']}")); continue

    # 1) CrossRef verify + author-team check
    cr = jget(f'https://api.crossref.org/works/{urllib.parse.quote(e["doi"])}'
              f'?mailto={EMAIL}')
    if not cr or cr.get('status') != 'ok':
        print('    REJECT: crossref not ok'); skipped.append((e['doi'], 'crossref-fail')); continue
    msg = cr['message']
    cr_title = (msg.get('title') or [''])[0]
    sim = similar(cr_title, e['title'])
    cr_authors = ' '.join(f"{a.get('family','')} {a.get('given','')}".lower()
                          for a in msg.get('author', []))
    cr_year = (msg.get('issued', {}).get('date-parts', [[None]])[0][0])
    ok_title = sim >= 0.6
    ok_author = e['expect_author'].lower() in cr_authors
    ok_year = abs((cr_year or e['year']) - e['year']) <= 1
    print(f"    crossref: year={cr_year} title-sim={sim:.2f} author-team={ok_author}")
    if not (ok_title and ok_year):
        print('    REJECT: title/year mismatch'); skipped.append((e['doi'], 'mismatch')); continue
    if not ok_author:
        print('    REJECT: expected team author absent'); skipped.append((e['doi'], 'author-team-absent')); continue

    # enrich with CrossRef canonical metadata
    e['journal'] = (msg.get('container-title') or [e['journal']])[0]
    e['year'] = cr_year or e['year']
    e['doi_verified'] = True

    # 2) PMID via esearch(DOI)
    q = urllib.parse.quote(e['doi'] + '[DOI]')
    r = jget(f'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed'
             f'&term={q}&retmode=json&tool=methodkb&email={EMAIL}')
    ids = (r or {}).get('esearchresult', {}).get('idlist', [])
    e['pmid'] = ids[0] if ids else None
    time.sleep(1.1)

    # 3) Europe PMC: PMCID + full-text OA link
    e['pmcid'] = None
    oa_pdf = None
    if e['pmid']:
        r = jget(f'https://www.ebi.ac.uk/europepmc/webservices/rest/search'
                 f'?query=EXT_ID:{e["pmid"]}&resultType=core&format=json')
        for res in (r or {}).get('resultList', {}).get('result', []):
            if res.get('pmcid'):
                e['pmcid'] = res['pmcid']
            for l in (res.get('fullTextUrlList') or {}).get('fullTextUrl', []):
                if l.get('documentStyle') == 'pdf':
                    oa_pdf = l.get('url')
            break
        time.sleep(1.0)

    # 4) Unpaywall best OA pdf
    up = jget(f'https://api.unpaywall.org/v2/{urllib.parse.quote(e["doi"])}?email={EMAIL}')
    best = (up or {}).get('best_oa_location') or {}
    if not oa_pdf:
        oa_pdf = best.get('url_for_pdf') or best.get('url')
    is_oa = bool((up or {}).get('is_oa'))

    # 5) PDF attempt only on friendly hosts
    e['oa_status'], e['pdf_file'] = 'paywalled_link_only', None
    if is_oa or e['pmcid']:
        host_ok = oa_pdf and any(h in urllib.parse.urlparse(oa_pdf).netloc
                                 for h in PDF_SAFE_HOSTS)
        if host_ok:
            body = dl(oa_pdf)
            if body and body[:5] == b'%PDF-' and len(body) > 20480:
                fname = 'pdfs/' + e['doi'].replace('/', '_') + '.pdf'
                (BASE / fname).write_bytes(body)
                e['oa_status'], e['pdf_file'] = 'oa_downloaded', fname
                print(f"    PDF saved {len(body)//1024}KB <- {urllib.parse.urlparse(oa_pdf).netloc}")
            else:
                e['oa_status'] = 'oa_link_only'
        else:
            e['oa_status'] = 'oa_link_only'
    existing_dois.add(e['doi'].lower())
    merged.append(e)
    time.sleep(1.0)

kb.extend(merged)
json.dump(kb, open(KB, 'w'), ensure_ascii=False, indent=1)
print(f'\nmerged {len(merged)} | skipped {len(skipped)} | total {len(kb)}')
for doi, why in skipped:
    print('  skip:', doi, why)
