# Research Paper Curation Agent (Epilepsy-first) — Consolidated Design Doc

## Goal
Build an automated agent that, given a topic (starting with **epilepsy**) and a lookback
window of the last **N days**, continuously discovers new papers, filters to "good" papers
using transparent quality criteria (venue, authors, study type, etc.), and publishes a
running curated list to a website (plus optional RSS/email).

## Non-goals (initially)
- Replacing systematic reviews or clinical guidelines.
- Making clinical recommendations.
- Full-text paywalled ingestion (start with metadata + abstracts; enrich later).

## Key Design Constraints
- "Published in the last N days" is ambiguous across sources (submission date vs online
  publication date vs indexing date). For biomed, prefer **PubMed entry date /
  indexing-oriented dates** for freshness; for OpenAlex, publication date exists but is
  not the best proxy for "recently added/updated." OpenAlex explicitly notes publication
  date is not reliable for retrieving recently created/updated works; their
  "created/updated" freshness filters require Premium.
- New papers have near-zero citations, so **citation-based quality** is weak for the
  newest items; rely more on venue tier, article type, and author/institution signals.

---

## Epilepsy Impact: Sources & APIs

### Primary discovery: PubMed (NCBI E-utilities)
Epilepsy is predominantly biomedical/clinical research, so PubMed is the natural primary
index. NCBI provides **E-utilities** as a public API for Entrez databases (including
PubMed) with endpoints for search and retrieval (ESearch, EFetch, ESummary, ELink).

Freshness and scale:
- ESearch returns IDs matching a query; EFetch returns full records.
- Rate limiting: ~3 req/sec without a key; ~10 req/sec with a free API key.

Relevance precision:
- Use **MeSH** as the backbone for epilepsy topic definition. The MeSH descriptor
  **Epilepsy** (D004827) includes a tree structure with narrower concepts: Drug Resistant
  Epilepsy, Partial Epilepsies, Generalized Epilepsy, Status Epilepticus, etc.
- MeSH lets you define sub-feeds using narrower headings (e.g., *Epilepsy, Temporal Lobe*
  D004833).

### Secondary enrichment: OpenAlex
OpenAlex is valuable for enriching PubMed-discovered papers with:
- Citation counts, author stats, affiliations, and source metadata.
- Flexible filtering: `from_publication_date` / `to_publication_date` and many
  bibliometric fields.

Caveat:
- OpenAlex warns that filtering by **publication_date** is not a reliable way to retrieve
  recently updated/created works. The best freshness filters (`from_created_date`,
  `from_updated_date`) require Premium.

### Optional preprints: bioRxiv / medRxiv API
Preprints matter less for clinical workflows, but provide early visibility (flag as not
peer-reviewed).
- The API supports "most recent N days" via the `Nd` interval and pagination (100 articles
  per call, cursor-based).
  Example: `https://api.biorxiv.org/pubs/medrxiv/7d/0`

### Optional enrichment: Semantic Scholar
Useful for:
- `citationCount` and `influentialCitationCount` fields.
- Semantic similarity / recommendations for expanding beyond keyword matches.
- Treat as enrichment, not primary discovery, for epilepsy.

### Takeaway (epilepsy-first)
**Discovery** should be PubMed-first (MeSH-driven). **Quality enrichment** can be
OpenAlex + Semantic Scholar. **Preprints** are a separate, labeled stream.

---

## Topic Modeling: What "epilepsy" means operationally

### Topic definition strategy
Support a topic spec expressed as:
- **MeSH descriptors** (primary): `Epilepsy` [D004827] plus optional narrower terms.
- **Keyword query** (fallback): for very new records before MeSH indexing stabilizes
  (there is a delay of days to weeks before indexers apply MeSH terms).
- **Exclusions**: optional MeSH terms or keywords to filter out irrelevant adjacent areas.

### Subtopics / feeds
Epilepsy is broad; make subtopics first-class:
- Clinical trials / therapy
- Surgery / neuromodulation
- Genetics
- Pediatric epilepsy
- EEG / biomarkers
- Comorbidities (psychiatry, sleep, cognition)

---

## "Good paper" rubric (biomed-aware)

### Quality signals (metadata-first)
Because "last N days" implies sparse citations, emphasize signals available at
publication time:

1. **Venue / source tier**
   - Maintain a curated allowlist with weights. Example tier structure:

   | Tier | Example journals | Weight |
   |------|-----------------|--------|
   | 1 | Lancet Neurology, NEJM, Nature Medicine | 5 |
   | 2 | Brain, Annals of Neurology, Epilepsia | 4 |
   | 3 | Epilepsia Open, Epilepsy & Behavior | 3 |
   | 4 | Epilepsy Research, other Q2–Q3 neurology | 2 |
   | 5 | Unknown / not in allowlist | 0–1 |

2. **Article type / study design** (strong biomed signal)
   Priority order:
   - Systematic reviews and meta-analyses
   - Randomized controlled trials (RCTs)
   - Other clinical trials / prospective studies
   - Observational studies (cohort, case-control)
   - Case reports, editorials, letters (lowest)

3. **Author / institution reputation**
   - Author-level metrics (h-index, citation count) from OpenAlex / Semantic Scholar.
   - Institution signals: major epilepsy centers, academic hospitals as a soft prior.
   - Biomedical convention: **last author = PI**; weight last/corresponding author more
     than first.

4. **Retraction / correction flag**
   - Downrank or exclude retracted papers.

5. **Recency**
   - Affects ordering within the curated list, not "quality" per se.

### LLM-assisted signals (optional)
After deterministic filtering:
- Abstract-based relevance scoring (topic alignment).
- Methods sanity check (clinical trial vs. narrative review signal).
- Short, non-hallucinatory summary for the website.

**Design principle: metadata filter → LLM rerank/summarize**, not the reverse, to keep
cost and variance low.

---

## Agent Architecture

### High-level pipeline

```
1. Ingest candidates (PubMed ESearch)
   Query: MeSH term + date window → list of PMIDs

2. Fetch details (PubMed EFetch / ESummary)
   Fields: title, authors, abstract, journal, publication types, PMID/DOI

3. Normalize & deduplicate
   Match on DOI, PMID/PMCID, fuzzy title across all sources

4. Enrich (OpenAlex + Semantic Scholar)
   Lookup by DOI/PMID → citation counts, author h-index, institutional affiliations

5. Score & curate
   Apply rubric weights; threshold; keep top K per run

6. LLM pass (optional)
   Re-rank borderline papers; generate 2–3 sentence summaries; tag subtopics

7. Publish
   Write versioned data.json + static pages; update running list
```

### Scheduling
- **Nightly cron / GitHub Actions** is sufficient for epilepsy (volume is manageable).
- **Backfill mode** for initial bootstrap (e.g., last 90 days) with rate-limit-aware
  batching.

### Storage model
- `papers` table (or JSON store): canonical ID, all source identifiers
  (PMID/DOI/OpenAlex ID/S2 ID), metadata, enrichment, scores, timestamps.
- `runs` table: log what changed per run to support "new since last run" views and
  reproducibility.

---

## Scoring Model (initial, transparent)

Weighted additive model — example weights to calibrate against a labeled set:

| Signal | Range | Notes |
|--------|-------|-------|
| Venue tier | 0–5 | Based on allowlist above |
| Article type (evidence level) | 0–4 | RCTs/meta-analyses highest |
| Author / institution prior | 0–3 | h-index of last author, known center |
| Open access / abstract available | 0–1 | Enables LLM pass |
| LLM relevance (optional) | 0–3 | Abstract-based topic alignment |

**Calibration**: manually label ~200 papers (include/exclude) to tune thresholds before
going live.

---

## Website Output Contract

### Data schema (per paper, JSON)
```json
{
  "pmid": "...",
  "doi": "...",
  "openalex_id": "...",
  "title": "...",
  "authors": ["Last A", "Last B"],
  "corresponding_author": "...",
  "journal": "...",
  "venue_tier": 2,
  "publication_date": "YYYY-MM-DD",
  "article_types": ["Randomized Controlled Trial"],
  "abstract": "...",
  "llm_summary": "...",
  "subtopic_tags": ["genetics", "pediatric"],
  "is_preprint": false,
  "score": 11.5,
  "score_breakdown": {
    "venue": 4,
    "article_type": 3,
    "author_prior": 3,
    "open_access": 1,
    "llm_relevance": 0.5
  },
  "included_in_run": "2026-02-27",
  "links": {
    "pubmed": "https://pubmed.ncbi.nlm.nih.gov/...",
    "doi": "https://doi.org/..."
  }
}
```

### Presentation
- Default view: "Top epilepsy papers (last N days)"
- Filters: subtopics, article type, venue tier, preprint toggle
- "Why included" tooltip: show rubric score components per paper (transparency)

### Optional outputs
- RSS feed for new curated papers
- Email digest (weekly summary)

---

## Operational & Policy Considerations

- **Rate limits**: comply with NCBI request limits; use API keys for both NCBI and
  Semantic Scholar to get higher limits.
- **Reproducibility**: store raw query strings, API responses, and run timestamps;
  keep snapshots so any curation run can be re-derived.
- **Bias and fairness**: venue/author reputation can reinforce existing inequities;
  include a "topic-first mode" (lower weight on prestige) as an option.
- **Medical safety**: include disclaimers on all pages; summaries must avoid clinical
  advice; use hedged, factual language.

---

## Implementation Plan (phased)

### Phase 0 — Prototype (1–2 weeks)
- PubMed discovery + EFetch + static JSON output.
- Deterministic scoring: venue allowlist + article type + abstract presence.

### Phase 1 — Enrichment & deduplication (1–2 weeks)
- Add OpenAlex lookup via DOI/PMID.
- Add Semantic Scholar for `citationCount` / `influentialCitationCount`.
- DOI/PMID-based deduplication logic.

### Phase 2 — LLM layer (1–2 weeks)
- Abstract-based relevance scoring via LLM.
- Short summary generation per paper.
- Subtopic tagging.

### Phase 3 — Website & automation (1–2 weeks)
- Static site build pipeline (e.g., GitHub Actions → GitHub Pages or Netlify).
- Publishes `data.json` + rendered HTML nightly.
- RSS feed and optional email digest.

---

## API Quick Reference

| API | Endpoint pattern | Key use | Rate limit |
|-----|-----------------|---------|------------|
| NCBI E-utilities (PubMed) | `eutils.ncbi.nlm.nih.gov/entrez/eutils/` | Discovery, metadata | 10 req/sec with key |
| OpenAlex | `api.openalex.org/works?filter=...` | Enrichment, author metrics | Generous; free tier |
| Semantic Scholar | `api.semanticscholar.org/graph/v1/paper/` | Citation metrics, embeddings | ~100 req/sec with key |
| bioRxiv/medRxiv | `api.biorxiv.org/pubs/{server}/{interval}/{cursor}` | Preprint stream | Moderate |

---

## Open Questions (to resolve before Phase 0)

1. **Sub-topic scope** — all epilepsy, or specific subtopics only?
2. **Clinical vs. basic science** — drug trials only, or include ion channel / animal
   model research?
3. **Article type filter** — include case reports and editorials, or original research
   and reviews only?
4. **Language** — English-only, or multilingual (PubMed indexes many languages)?
5. **Audience** — researchers, clinicians, patients, or all three? Affects summary tone
   and quality signal weights.
6. **Target list size** — how many papers per update (top 10, 25, 50)?
7. **Preprints** — optional labeled stream, or excluded by default?
