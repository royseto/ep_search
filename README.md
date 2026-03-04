# ep_search — Epilepsy Paper Curation Agent (Stage 1 Prototype)

The main script is `epilepsy_fetch.py`. It's a pipeline that fetches recent drug-resistant epilepsy research papers from PubMed, enriches them with citation/author data from OpenAlex, scores them by quality signals, and outputs a ranked CSV.

## Pipeline Flow

```
1. ESearch (PubMed)
        |
2. EFetch (PubMed XML)
        |
3. OpenAlex Enrichment
        |
4. Stub Scoring
        |
5. CSV Output
```

## Components

### Data Model — `Paper` dataclass ([`epilepsy_fetch.py:97`](epilepsy_fetch.py#L97))

A flat dataclass holding all fields for one paper: PMID, title, abstract, journal, pub date, article types, first/last author, DOI, citation count, OpenAlex IDs, h-index, institution, and four score fields.

---

### Stage 1 — PubMed Search

**`pubmed_esearch(query, days, max_results)`** ([`epilepsy_fetch.py:125`](epilepsy_fetch.py#L125))
Calls NCBI ESearch to find PMIDs matching a MeSH-based drug-resistant epilepsy query within a date window. Returns a list of PMIDs.

**`pubmed_efetch(pmids)`** ([`epilepsy_fetch.py:150`](epilepsy_fetch.py#L150))
Fetches full XML metadata for those PMIDs in batches of 100. Calls `_parse_article` on each XML element.

**`_parse_article(elem)`** ([`epilepsy_fetch.py:180`](epilepsy_fetch.py#L180))
Parses a single `<PubmedArticle>` XML element into a `Paper` object — extracting title, abstract sections, journal, date, publication types, first/last author names, and DOI.

---

### Stage 2 — OpenAlex Enrichment

**`openalex_enrich(papers)`** ([`epilepsy_fetch.py:281`](epilepsy_fetch.py#L281))
Looks up each paper in OpenAlex (by DOI first, falling back to PMID) in batches of 25. Populates citation count, OpenAlex work ID, last-author OpenAlex ID, and institution. Then does a second batch call to fetch h-index for all unique last-authors found.

Helper functions:
- `_openalex_id_short(oid)` — strips the URL prefix from OpenAlex IDs
- `_last_authorship_from_work(work)` — finds the last-author entry in a work's authorship list

---

### Stage 3 — Scoring

**`score_papers(papers)`** ([`epilepsy_fetch.py:392`](epilepsy_fetch.py#L392))
Applies three heuristic scores in-place:

| Score | Source | Max Points |
|---|---|---|
| `journal_score` | Journal tier lookup table | 5 |
| `article_type_score` | Article type (RCT, meta-analysis) | 3 |
| `author_score` | Last author h-index bands | 3 |
| `total_score` | Sum of above | 11 |

---

### Stage 4 — Output

**`write_csv(papers, filepath)`** ([`epilepsy_fetch.py:428`](epilepsy_fetch.py#L428))
Sorts papers by `total_score` descending and writes all fields to a CSV file.

---

### Entrypoint

**`main()`** ([`epilepsy_fetch.py:455`](epilepsy_fetch.py#L455))
CLI entry point with `--days` (default 30), `--max` (default 200), and `--out` (default `epilepsy_papers.csv`) arguments. Orchestrates all four stages.

`main.py` — currently just a stub (`print("Hello from ep-search!")`), not yet wired up.

---

## PubMed Query

The active query (`DRE_QUERY`) targets drug-resistant epilepsy with a clinical study filter:

```
"Drug Resistant Epilepsy"[MeSH Terms]
AND (
    "Clinical Trial"[pt]
    OR "Randomized Controlled Trial"[pt]
    OR "Systematic Review"[pt]
    OR "Meta-Analysis"[pt]
    OR "Multicenter Study"[pt]
    OR "Observational Study"[pt]
    OR "Review"[pt]
)
```

A broader alternative (`EPILEPSY_ALL_QUERY`: `"Epilepsy"[MeSH Terms]`) is defined but commented out.

---

## Config

Defined at the top of `epilepsy_fetch.py`:

- `NCBI_API_KEY` — optional NCBI key for higher rate limits
- `CONTACT_EMAIL` — used for OpenAlex "polite pool" access
- Scoring tables: `JOURNAL_TIERS`, `AUTHOR_H_INDEX_BANDS`, `ARTICLE_TYPE_SCORES`
