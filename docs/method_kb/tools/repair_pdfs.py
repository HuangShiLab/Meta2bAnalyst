"""Repair pass: for oa_link_only entries with a PMCID, retry PDF from all
candidate URLs (EuropePMC styles + Unpaywall), trying each against the
safe-host list until one yields a %PDF >20KB. Fix for merge_hmp_emp.py v1's
ordering bug (a blocked-host europepmc.org URL shadowed publisher URLs)."""
import json
import time
import urllib.request
import urllib.parse
from pathlib import Path

BASE = Path('/Users/macstudio/Downloads/meta2banalyst/docs/method_kb')
EMAIL = 'shihuang@hku.hk'
UA = f'methodkb-repair/1.0 (mailto:{EMAIL})'
PDF_SAFE_HOSTS = ('nature.com', 'journals.plos.org', 'academic.oup.com',
                  'biomedcentral.com', 'elifesciences.org', 'frontiersin.org',
                  'jstatsoft.org', 'arxiv.org', 'genomebiology.biomedcentral.com',
                  'gigascience', 'pnas.org', 'cell.com')


def jget(url, tries=2):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            return json.load(urllib.request.urlopen(req, timeout=45))
        except Exception as e:
            if i == tries - 1:
                return None
            time.sleep(2 ** i)


def dl(url):
    try:
        req = urllib.request.Request(url, headers={'User-Agent': UA,
                                                   'Accept': 'application/pdf'})
        return urllib.request.urlopen(req, timeout=60).read()
    except Exception as e:
        print(f'    dl-fail {url[:70]}: {str(e)[:60]}')
        return None


kb = json.load(open(BASE / 'method_kb.json'))
fixed = 0
for e in kb:
    if e.get('oa_status') != 'oa_link_only' or not e.get('doi'):
        continue
    cands = []
    # EuropePMC URLs (pmid -> fullTextUrlList) + Unpaywall candidates
    if e.get('pmid'):
        r = jget(f'https://www.ebi.ac.uk/europepmc/webservices/rest/search'
                 f'?query=EXT_ID:{e["pmid"]}&resultType=core&format=json')
        for res in (r or {}).get('resultList', {}).get('result', [])[:1]:
            for l in (res.get('fullTextUrlList') or {}).get('fullTextUrl', []):
                if l.get('documentStyle') == 'pdf':
                    cands.append(l.get('url'))
        time.sleep(0.9)
    up = jget(f'https://api.unpaywall.org/v2/{urllib.parse.quote(e["doi"])}?email={EMAIL}')
    if up:
        for loc in ([up.get('best_oa_location')] if up.get('best_oa_location') else []) \
                + (up.get('oa_locations') or []):
            for k in ('url_for_pdf', 'url'):
                u = (loc or {}).get(k)
                if u:
                    cands.append(u)
    seen, tried = set(), 0
    for u in cands:
        if not u or u in seen:
            continue
        seen.add(u)
        host = urllib.parse.urlparse(u).netloc
        if not any(h in host for h in PDF_SAFE_HOSTS):
            continue
        body = dl(u)
        tried += 1
        if body and body[:5] == b'%PDF-' and len(body) > 20480:
            fname = 'pdfs/' + e['doi'].replace('/', '_') + '.pdf'
            (BASE / fname).write_bytes(body)
            e['oa_status'], e['pdf_file'] = 'oa_downloaded', fname
            fixed += 1
            print(f"[fixed] {e['method'][:40]} <- {host} {len(body)//1024}KB")
            break
        if tried >= 3:
            break
    time.sleep(1.0)

json.dump(kb, open(BASE / 'method_kb.json', 'w'), ensure_ascii=False, indent=1)
print(f'\nrepaired {fixed} PDFs')
