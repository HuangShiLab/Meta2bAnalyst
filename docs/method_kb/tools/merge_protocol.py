"""Merge the multi-omics protocol round's method additions into method_kb.json.

Same pipeline as merge_hmp_emp.py: CrossRef DOI verify (title / year /
author-team cross-check; DataCite for arXiv DOIs) -> PubMed PMID (esearch by
DOI) -> Europe PMC PMCID + OA flag -> Unpaywall OA -> PDF download attempt
from verified-friendly hosts only.  Dedupes on (module, lowercase DOI), so one
paper can sit under several modules with module-specific notes.

The entry whose module is "@review_platform_modules" is expanded into one
entry per module that the protocol's method table maps to the review
(backend/app/agent/protocols/multiomics_muller2026.json); each note carries a
statement that was checked against the review's text.  Modules the review
does not name are listed in REVIEW_DOES_NOT_NAME and receive no entry.

Usage: python3 docs/method_kb/tools/merge_protocol.py [--dry-run]
"""
import json
import re
import sys
import time
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
BASE = REPO / 'docs' / 'method_kb'
KB = BASE / 'method_kb.json'
PROTOCOL = REPO / 'backend' / 'app' / 'agent' / 'protocols' / 'multiomics_muller2026.json'
EMAIL = 'shihuang@hku.hk'
UA = f'methodkb-merge/1.0 (mailto:{EMAIL})'
PDF_SAFE_HOSTS = ('nature.com', 'journals.plos.org', 'academic.oup.com',
                  'biomedcentral.com', 'bmcgenomics', 'elifesciences.org',
                  'frontiersin.org', 'jstatsoft.org', 'arxiv.org',
                  'link.springer.com')
MAX_PDF_ATTEMPTS = 2
DRY = '--dry-run' in sys.argv
# key order of the entries built by build_kb.py (kept so the file stays uniform)
FIELDS = ('module', 'method', 'type', 'title', 'authors', 'year', 'journal', 'doi', 'pmid', 'pmcid',
          'oa_status', 'pdf_file', 'doi_verified', 'notes')

# Modules in the protocol's platform mapping that the review never names.
REVIEW_DOES_NOT_NAME = {'o2pls', 'icc_stability'}

# Statements checked against the review text (reference numbers as printed there).
REVIEW_STATEMENTS = {
    'mantel_test': "the Mantel test evaluates the correlation between distance values from two "
                   "independent distance matrices with a permutation test (ref. 59).",
    'partial_mantel': "the partial Mantel test compares two distance matrices while controlling for a "
                      "third, and MRM extends this to multiple regression on distance matrices (ref. 61).",
    'procrustes': "Procrustes analysis assesses a global association from a pair of ordinations by "
                  "translation, scaling and rotation, and shows which samples map unusually (ref. 63).",
    'mofa': "MOFA+ extracts low-dimensional representations from several omic profiles, capturing "
            "shared and unique variation without predefined directional relationships (ref. 71).",
    'cross_correlation': "correlation networks are a standard way to find which features are associated "
                         "across omics, but extreme dimensionality and collinearity make them hard to interpret.",
    'adjusted_association': "differential tests should control for confounding variables; a variance "
                            "decomposition attributed about 29% of the variance in 5-ASA-modulated "
                            "metabolites to drug levels and about 19% to microbiome features (ref. 88).",
    'omics_qc': "omic data share high dimensionality, compositionality and sparsity; study design and "
                "processing add batch effects, dependence on pipelines and reference databases, and "
                "sequencing-depth effects on detection limits.",
    'halla': "HAllA clusters datasets hierarchically (handling collinearity) and tests associations "
             "between clusters to identify linear and nonlinear relationships (ref. 85).",
    'wgcna': "WGCNA identifies modules of highly connected nodes in an edge-weighted correlation "
             "network and can be run within each omic before testing associations between modules "
             "across omics (ref. 82).",
    'mmvec': "mmvec is named only in the review's figure overview of methods that determine how "
             "molecular layers interact (Fig. 3).",
    'spls': "the sparse version of PLS is especially suited for high-dimensional data; PLS, CCA and "
            "CIA models are prone to overfitting in small samples, so validation on test data is "
            "recommended.",
    'sparse_cca': "sparse versions of CCA also report the features that contribute most to a global "
                  "association between omics.",
    'melonnpan': "MelonnPan employs elastic net models to predict metabolite levels from taxonomic or "
                 "functional microbial profiles (ref. 86).",
    'mimenet': "MiMeNet is listed among the machine-learning approaches for predicting one omic from "
               "another (Fig. 3).",
    'permanova': "PERMANOVA has been used to estimate which omic profile associates most strongly "
                 "with a phenotype (ref. 17).",
    'permanova_strata': "PERMANOVA has been used to estimate which omic profile associates most "
                        "strongly with a phenotype (ref. 17).",
    'layer_association': "PERMANOVA has been used to estimate which omic profile associates most "
                         "strongly with a phenotype; in iHMP, IBD status was associated with faecal "
                         "metabolomic and colon biopsy RNA-seq profiles but not with faecal "
                         "microbiome profiles (ref. 17).",
    'integration_strategy': "machine-learning integration is classed as early (concatenation), late "
                            "and intermediate; a stacked generalization model outperformed every "
                            "single-omic model in one study (ref. 6), and cooperative learning bridges "
                            "early and late integration (ref. 98).",
    'diablo': "DIABLO is an intermediate-integration method that extends sparse generalized CCA to a "
              "classification framework (ref. 116).",
    'snf': "similarity network fusion builds a sample-similarity network from each omic profile and "
           "fuses them (ref. 130).",
    'icluster': "iCluster is a joint latent variable model capturing shared and unique omic variation "
                "followed by K-means, with the extensions iCluster+ and iClusterBayes (refs. 131, "
                "143, 144).",
    'metabolic_contribution': "MIMOSA computes the potential of a microbial community to produce or "
                              "consume each observed metabolite (ref. 160).",
    'knowledge_linked_association': "the Anansi R package captures cross-omic correlations while "
                                    "constraining the analysis to feature pairs known to be "
                                    "mechanistically linked from biological databases (ref. 162).",
    'pathway_kegg': "over-representation and gene-set enrichment over biological groupings are "
                    "knowledge-based ways to integrate omics (Fig. 6).",
    'metabolite_class_enrichment': "grouping metabolites into chemical classes such as those listed in "
                                   "the Human Metabolome Database is prior knowledge that reduces "
                                   "dimensionality and aids interpretation (ref. 159).",
    'mefisto': "MEFISTO was introduced for the functional integration of spatial and temporal omics "
               "data (ref. 183).",
}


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


def initials(given):
    parts = [p for p in re.split(r'[\s\-\.]+', given or '') if p]
    return ''.join(p[0].upper() for p in parts)


def author_string(crossref_authors, max_n=3):
    names = []
    for a in crossref_authors or []:
        fam = a.get('family') or a.get('name') or ''
        if not fam:
            continue
        ini = initials(a.get('given'))
        names.append(f'{fam} {ini}'.strip())
    if not names:
        return None
    shown = names[:max_n]
    return ', '.join(shown) + (', et al.' if len(names) > max_n else '')


def expand_review(entries):
    """Turn the @review_platform_modules template into one entry per module."""
    protocol = json.load(open(PROTOCOL))
    roles = {}
    for row in protocol['method_table']['rows']:
        for item in row.get('platform', []):
            mod = item.get('module')
            if not mod:
                continue
            label = item['method'] if 'method' in item and item['method'] != mod else None
            roles.setdefault(mod, []).append((row['question_en'], label))
    out = []
    for e in entries:
        if e['module'] != '@review_platform_modules':
            out.append(e)
            continue
        for mod in sorted(roles):
            if mod in REVIEW_DOES_NOT_NAME:
                continue
            rows, labels = [], []
            for q, label in roles[mod]:
                if q not in rows:
                    rows.append(q)
                if label:
                    labels.append(label)
            statement = REVIEW_STATEMENTS[mod]
            what = f"Platform module `{mod}` ({'; '.join(dict.fromkeys(labels))})" if labels \
                else f"Platform module `{mod}`"
            note = (f"[review; protocol source] In the review, {statement} "
                    f"{what} is the platform's entry for the method-table row(s) "
                    f"'{' / '.join(rows)}'. The review organises methods by research question and "
                    f"defines no step-wise protocol; the eight-step order on the platform comes from "
                    f"a reading guide to the review.")
            out.append({**e, 'module': mod, 'notes': note})
    return out


def main():
    kb = json.load(open(KB))
    before = len(kb)
    have = {(e['module'], (e.get('doi') or '').lower()) for e in kb}
    by_doi = {}
    for e in kb:
        if e.get('doi'):
            by_doi.setdefault(e['doi'].lower(), e)
    additions = expand_review(json.load(open(Path(__file__).with_name('protocol_additions.json'))))

    merged, skipped = [], []
    pdf_cache = {}  # doi -> (oa_status, pdf_file)
    for raw in additions:
        e = dict(raw)
        key = (e['module'], e['doi'].lower())
        print(f"[{e['module']}] {e['doi']}")
        if key in have:
            print('    SKIP: already in KB for this module')
            skipped.append((key, 'present'))
            continue
        have.add(key)
        epmc_year = None
        src = by_doi.get(e['doi'].lower())
        for f in ('title', 'authors', 'journal', 'year'):
            if not e.get(f) and src and src.get(f):
                e[f] = src[f]
        if not e.get('expect_author') and e.get('authors'):
            e['expect_author'] = re.split(r'[ ,]', e['authors'].strip())[0].lower()

        if e['doi'].lower().startswith('10.48550/arxiv.'):
            # ---- DataCite-registered arXiv preprint
            data = jget('https://api.datacite.org/dois/' + urllib.parse.quote(e['doi'], safe=''))
            att = ((data or {}).get('data') or {}).get('attributes') or {}
            cr_title = ((att.get('titles') or [{}])[0].get('title')) or ''
            arxiv_id = e['doi'].split('arXiv.')[1]
            xml = b''
            try:
                xml = get(f'https://export.arxiv.org/api/query?id_list={arxiv_id}', timeout=30).read()
            except Exception as err:
                print(f'    arXiv API fail: {err}')
            cr_authors = ''
            year = None
            if xml:
                ns = {'a': 'http://www.w3.org/2005/Atom'}
                entry = ET.fromstring(xml).find('a:entry', ns)
                if entry is not None:
                    names = [' '.join(x.text.split()) for x in entry.findall('a:author/a:name', ns)]
                    given_family = []
                    for n in names:
                        parts = n.split()
                        if len(parts) >= 2:
                            given_family.append(f'{parts[-1]} {initials(" ".join(parts[:-1]))}')
                    if not e.get('authors'):
                        e['authors'] = ', '.join(given_family[:3]) + (', et al.' if len(given_family) > 3 else '')
                    cr_authors = ' '.join(names).lower()
                    published = entry.find('a:published', ns)
                    year = int(published.text[:4]) if published is not None and published.text else None
            if not cr_authors:
                cr_authors = ' '.join(c.get('name', '') for c in att.get('creators') or []).lower()
            sim = similar(cr_title, e['title'])
            ok_author = e['expect_author'].lower() in cr_authors
            ok_year = year is None or abs(year - e['year']) <= 1
            print(f'    datacite/arxiv: year={year} title-sim={sim:.2f} author-team={ok_author}')
            if not (sim >= 0.6 and ok_year and ok_author):
                print('    REJECT: arXiv metadata mismatch')
                skipped.append((key, 'arxiv-mismatch'))
                continue
            e['journal'] = e.get('journal') or att.get('publisher') or 'arXiv'
            e['doi_verified'] = True
            e['pmid'] = e['pmcid'] = None
            is_oa, cands = True, [f'https://arxiv.org/pdf/{arxiv_id}']
            cr_year = year
        else:
            # ---- 1) CrossRef verify + author-team check
            cr = jget(f'https://api.crossref.org/works/{urllib.parse.quote(e["doi"])}?mailto={EMAIL}')
            if not cr or cr.get('status') != 'ok':
                print('    REJECT: crossref not ok')
                skipped.append((key, 'crossref-fail'))
                continue
            msg = cr['message']
            cr_title = (msg.get('title') or [''])[0]
            sim = similar(cr_title, e['title'])
            cr_authors = ' '.join(f"{a.get('family','')} {a.get('given','')}".lower()
                                  for a in msg.get('author', []))
            cr_year = (msg.get('issued', {}).get('date-parts', [[None]])[0][0])
            ok_title = sim >= 0.6
            ok_author = e['expect_author'].lower() in cr_authors
            ok_year = cr_year is not None and abs(cr_year - e['year']) <= 1
            print(f"    crossref: year={cr_year} title-sim={sim:.2f} author-team={ok_author}")
            if not (ok_title and ok_year):
                print('    REJECT: title/year mismatch')
                skipped.append((key, 'mismatch'))
                continue
            if not ok_author:
                print('    REJECT: expected team author absent')
                skipped.append((key, 'author-team-absent'))
                continue
            if not e.get('authors'):
                e['authors'] = author_string(msg.get('author'))
            e['journal'] = (msg.get('container-title') or [e['journal']])[0]
            e['doi_verified'] = True

            # 2) PMID via esearch(DOI)
            q = urllib.parse.quote(e['doi'] + '[DOI]')
            r = jget(f'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed'
                     f'&term={q}&retmode=json&tool=methodkb&email={EMAIL}')
            ids = (r or {}).get('esearchresult', {}).get('idlist', [])
            e['pmid'] = ids[0] if ids else None
            time.sleep(1.1)
            if e['pmid']:
                # a DOI search can return an unrelated record (seen for 10.2307/2413122):
                # keep the PMID only when the PubMed title is the paper's
                r = jget(f'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed'
                         f'&retmode=json&tool=methodkb&email={EMAIL}&id={e["pmid"]}')
                rec = (r or {}).get('result', {}).get(e['pmid']) or {}
                pub_title = re.sub(r'<[^>]+>', '', rec.get('title') or '')
                if similar(pub_title, e['title']) < 0.6:
                    print(f"    PMID {e['pmid']} dropped: PubMed title differs ('{pub_title[:60]}')")
                    e['pmid'] = None
                time.sleep(1.1)

            # 3) Europe PMC: PMCID + OA flag + journal issue year
            e['pmcid'] = None
            oa_pdf, epmc_year = None, None
            r = jget('https://www.ebi.ac.uk/europepmc/webservices/rest/search?query='
                     + urllib.parse.quote(f'DOI:"{e["doi"]}"') + '&resultType=core&format=json')
            for res in (r or {}).get('resultList', {}).get('result', []):
                e['pmcid'] = res.get('pmcid') or None
                try:
                    epmc_year = int(res.get('pubYear'))
                except (TypeError, ValueError):
                    pass
                for l in (res.get('fullTextUrlList') or {}).get('fullTextUrl', []):
                    if l.get('documentStyle') == 'pdf':
                        oa_pdf = l.get('url')
                break
            time.sleep(1.0)

            # 4) Unpaywall best OA pdf
            up = jget(f'https://api.unpaywall.org/v2/{urllib.parse.quote(e["doi"])}?email={EMAIL}')
            # published versions (publisher host first) before repository or preprint copies
            locs = sorted((up or {}).get('oa_locations') or [],
                          key=lambda l: (l.get('version') != 'publishedVersion',
                                         l.get('host_type') != 'publisher'))
            cands = [loc['url_for_pdf'] for loc in locs if loc.get('url_for_pdf')]
            if oa_pdf:
                cands.insert(0, oa_pdf)
            is_oa = bool((up or {}).get('is_oa'))
            if not cands and is_oa and e['doi'].lower().startswith('10.1371/journal.'):
                # canonical PLoS printable URL (as in build_kb.py)
                journal = ('ploscompbiol' if 'pcbi' in e['doi'] else
                           'plosone' if 'pone' in e['doi'] else
                           'plosbiology' if 'pbio' in e['doi'] else 'plos')
                cands.append(f"https://journals.plos.org/{journal}/article/file?id={e['doi']}&type=printable")

        # journal issue year when the curated year is the print year (online-first the year before)
        if epmc_year and epmc_year == e['year'] and cr_year != epmc_year and abs(cr_year - epmc_year) == 1:
            print(f'    year: online {cr_year}, issue {epmc_year} (recorded)')

        # 5) PDF attempt: friendly hosts only, at most two candidate links (one download per DOI)
        e['oa_status'], e['pdf_file'] = 'paywalled_link_only', None
        if e['doi'].lower() in pdf_cache:
            e['oa_status'], e['pdf_file'] = pdf_cache[e['doi'].lower()]
            print(f"    status reused from the first entry of this DOI: {e['oa_status']}")
        elif is_oa or e['pmcid']:
            tried = 0
            for url in cands:
                if tried >= MAX_PDF_ATTEMPTS:
                    break
                if not any(h in urllib.parse.urlparse(url).netloc for h in PDF_SAFE_HOSTS):
                    continue
                tried += 1
                body = dl(url)
                if body and body[:5] == b'%PDF-' and len(body) > 20480:
                    fname = 'pdfs/' + e['doi'].replace('/', '_') + '.pdf'
                    if DRY:
                        print(f"    PDF available {len(body)//1024}KB (dry run: not saved)")
                        e['oa_status'] = 'oa_link_only'
                        break
                    (BASE / fname).write_bytes(body)
                    e['oa_status'], e['pdf_file'] = 'oa_downloaded', fname
                    print(f"    PDF saved {len(body)//1024}KB <- {urllib.parse.urlparse(url).netloc}")
                    break
                print(f"    no PDF from {urllib.parse.urlparse(url).netloc} ({len(body) if body else 0} bytes)")
            if not e['pdf_file']:
                why = 'friendly-host attempts returned no PDF' if tried else 'no friendly-host PDF link'
                print(f'    OA link only ({why})')
                e['oa_status'] = 'oa_link_only'
        else:
            print('    paywalled: metadata only')
        pdf_cache[e['doi'].lower()] = (e['oa_status'], e['pdf_file'])

        merged.append({k: e.get(k) for k in FIELDS})
        time.sleep(1.0)

    print(f'\nmerged {len(merged)} | skipped {len(skipped)} | KB {before} -> {before + len(merged)}')
    for key, why in skipped:
        print('  skip:', key, why)
    if DRY:
        print('dry run: nothing written')
        return
    json.dump(kb + merged, open(KB, 'w'), ensure_ascii=False, indent=1)
    print(f'wrote {KB}')


if __name__ == '__main__':
    main()
