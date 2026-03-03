"""
epilepsy_fetch.py

Stage 1 prototype: Fetch drug-resistant epilepsy papers from PubMed,
enrich with OpenAlex, apply stub scoring, and write to CSV.

Usage:
    python epilepsy_fetch.py
    python epilepsy_fetch.py --days 14 --max 100 --out results.csv

Dependencies:
    pip install requests
"""

# ---------------------------------------------------------------------------
# Ingest candidates: possible enhancements
# ---------------------------------------------------------------------------
# - Parameterized MeSH/topic scope: expose MeSH sub-terms or topic filters
#   (e.g. all epilepsy vs. drug-resistant vs. genetics) so the user can tune
#   scope without editing the query string.
# - Keyword fallback: for very recent papers that may not yet be MeSH-indexed,
#   run an additional keyword-based query and merge/dedupe with the MeSH
#   result set.
# - Date-chunking for large result sets: ESearch returns at most 10,000 hits
#   per query; for broad or long windows, paginate by splitting the date
#   range into chunks and combining PMIDs.
# - Optional language filter: e.g. restrict to English-only if desired
#   (PubMed indexes many languages).

import argparse
import csv
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, fields
from datetime import date, timedelta
from typing import Optional

import requests

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

NCBI_API_KEY = ""  # Optional — paste your key here once you have it
CONTACT_EMAIL = "you@example.com"  # Used as OpenAlex polite-pool identifier

PUBMED_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
OPENALEX_BASE = "https://api.openalex.org"

# ---------------------------------------------------------------------------
# Stub scoring tables
# ---------------------------------------------------------------------------

# Journal tier: 0–5 points
JOURNAL_TIERS: dict[str, int] = {
    "the lancet neurology": 5,
    "brain": 4,
    "annals of neurology": 4,
    "neurology": 4,
    "jama neurology": 4,
    "epilepsia": 3,
    "epilepsy currents": 3,
    "epilepsia open": 2,
    "epilepsy & behavior": 2,
    "epilepsy research": 2,
}

# Author h-index bands: 0–3 points (last author = PI in biomed)
AUTHOR_H_INDEX_BANDS: list[tuple[int, int]] = [
    (20, 3),
    (10, 2),
    (5, 1),
]  # (min_h_index, score); below 5 -> 0

# Article type tier: 0–3 points
# PubMed publication type strings -> score
ARTICLE_TYPE_SCORES: dict[str, int] = {
    "Randomized Controlled Trial": 3,
    "Systematic Review": 3,
    "Meta-Analysis": 3,
    "Clinical Trial": 2,
    "Multicenter Study": 2,
    "Review": 1,
    "Observational Study": 1,
    "Case Reports": 0,
    "Editorial": 0,
    "Comment": 0,
}


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class Paper:
    pmid: str
    title: str
    abstract: str
    journal: str
    pub_date: str
    article_types: str  # pipe-separated list
    first_author: str
    last_author: str
    doi: str
    # OpenAlex enrichment
    citation_count: Optional[int] = None
    openalex_id: Optional[str] = None
    last_author_openalex_id: Optional[str] = None
    last_author_h_index: Optional[int] = None
    last_author_institution: Optional[str] = None
    # Scoring
    journal_score: int = 0
    article_type_score: int = 0
    author_score: int = 0
    total_score: int = 0


# ---------------------------------------------------------------------------
# PubMed helpers
# ---------------------------------------------------------------------------


def pubmed_esearch(query: str, days: int, max_results: int) -> list[str]:
    """Return a list of PMIDs matching query within the last N days."""
    end = date.today()
    start = end - timedelta(days=days)
    date_filter = f"{start.strftime('%Y/%m/%d')}:{end.strftime('%Y/%m/%d')}[crdt]"
    full_query = f"({query}) AND {date_filter}"

    params = {
        "db": "pubmed",
        "term": full_query,
        "retmax": max_results,
        "retmode": "json",
        "sort": "pub+date",
    }
    if NCBI_API_KEY:
        params["api_key"] = NCBI_API_KEY

    resp = requests.get(f"{PUBMED_BASE}/esearch.fcgi", params=params, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    pmids = data["esearchresult"]["idlist"]
    print(f"[ESearch] Found {len(pmids)} PMIDs for query: {full_query}")
    return pmids


def pubmed_efetch(pmids: list[str]) -> list[Paper]:
    """Fetch full metadata for a list of PMIDs. Batches in groups of 100."""
    papers = []
    batch_size = 100

    for i in range(0, len(pmids), batch_size):
        batch = pmids[i : i + batch_size]
        params = {
            "db": "pubmed",
            "id": ",".join(batch),
            "retmode": "xml",
            "rettype": "abstract",
        }
        if NCBI_API_KEY:
            params["api_key"] = NCBI_API_KEY

        resp = requests.get(f"{PUBMED_BASE}/efetch.fcgi", params=params, timeout=30)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        for article_elem in root.findall(".//PubmedArticle"):
            paper = _parse_article(article_elem)
            if paper:
                papers.append(paper)

        print(f"[EFetch] Parsed batch {i // batch_size + 1}: {len(batch)} records")
        time.sleep(0.4 if not NCBI_API_KEY else 0.15)  # respect rate limits

    return papers


def _parse_article(elem: ET.Element) -> Optional[Paper]:
    """Extract fields from a PubmedArticle XML element."""

    def text(path: str) -> str:
        node = elem.find(path)
        return (node.text or "").strip() if node is not None else ""

    pmid = text(".//PMID")
    if not pmid:
        return None

    title = text(".//ArticleTitle")

    # Abstract may have multiple AbstractText sections
    abstract_parts = [
        (n.get("Label", "") + ": " + (n.text or "")).strip()
        for n in elem.findall(".//AbstractText")
    ]
    abstract = " ".join(abstract_parts).strip()

    journal = text(".//Journal/Title")
    pub_date_year = text(".//PubDate/Year") or text(".//PubDate/MedlineDate")[:4]
    pub_date_month = text(".//PubDate/Month")
    pub_date = f"{pub_date_year}-{pub_date_month}" if pub_date_month else pub_date_year

    # Article types
    article_types = [
        pt.text
        for pt in elem.findall(".//PublicationTypeList/PublicationType")
        if pt.text
    ]
    article_types_str = " | ".join(article_types)

    # Authors: first and last
    authors = elem.findall(".//AuthorList/Author")

    def author_name(a: ET.Element) -> str:
        last_node = a.find("LastName")
        fore_node = a.find("ForeName")
        last = (last_node.text or "").strip() if last_node is not None else ""
        fore = (fore_node.text or "").strip() if fore_node is not None else ""
        return f"{last}, {fore}".strip(", ")

    first_author = author_name(authors[0]) if authors else ""
    last_author = author_name(authors[-1]) if len(authors) > 1 else first_author

    # DOI
    doi = ""
    for id_elem in elem.findall(".//ArticleIdList/ArticleId"):
        if id_elem.get("IdType") == "doi":
            doi = id_elem.text or ""
            break

    return Paper(
        pmid=pmid,
        title=title,
        abstract=abstract,
        journal=journal,
        pub_date=pub_date,
        article_types=article_types_str,
        first_author=first_author,
        last_author=last_author,
        doi=doi,
    )


# ---------------------------------------------------------------------------
# OpenAlex enrichment
# ---------------------------------------------------------------------------


def _openalex_id_short(oid: str) -> str:
    """Normalize OpenAlex ID to short form (e.g. A123)."""
    if not oid:
        return ""
    return oid.replace("https://openalex.org/", "").strip("/")


def _last_authorship_from_work(work: dict) -> tuple[str, str]:
    """
    Extract last author OpenAlex ID and institution from a work's authorships.
    Returns (last_author_openalex_id_short, last_author_institution).
    """
    authorships = work.get("authorships") or []
    if not authorships:
        return ("", "")
    # Prefer authorship with author_position == "last"; else use last in list
    last_authorship = None
    for a in authorships:
        if a.get("author_position") == "last":
            last_authorship = a
            break
    if last_authorship is None:
        last_authorship = authorships[-1]
    author = last_authorship.get("author") or {}
    author_id = author.get("id") or ""
    insts = last_authorship.get("institutions") or []
    institution = insts[0].get("display_name", "").strip() if insts else ""
    return (_openalex_id_short(author_id), institution)


def openalex_enrich(papers: list[Paper]) -> None:
    """
    Enrich papers in-place with citation counts, last-author ID/institution,
    and last-author h-index from OpenAlex.
    Looks up by DOI where available, falls back to PubMed ID.
    Batches up to 25 per request using the filter API.
    """
    batch_size = 25
    doi_map: dict[str, Paper] = {p.doi: p for p in papers if p.doi}
    pmid_map: dict[str, Paper] = {p.pmid: p for p in papers if not p.doi}

    headers = {"User-Agent": f"EpilepsyAgent/0.1 (mailto:{CONTACT_EMAIL})"}

    works_select = "doi,ids,cited_by_count,primary_location,authorships"

    def fetch_works_batch(filter_str: str, lookup: dict[str, Paper]):
        params = {
            "filter": filter_str,
            "select": works_select,
            "per-page": batch_size,
            "mailto": CONTACT_EMAIL,
        }
        try:
            resp = requests.get(
                f"{OPENALEX_BASE}/works",
                params=params,
                headers=headers,
                timeout=15,
            )
            resp.raise_for_status()
            for work in resp.json().get("results", []):
                cited = work.get("cited_by_count")
                oa_id = work.get("id", "")
                last_id, last_inst = _last_authorship_from_work(work)
                # Match back by DOI or PMID
                doi_raw = (
                    (work.get("doi") or "").replace("https://doi.org/", "").lower()
                )
                pmid_raw = (
                    str((work.get("ids") or {}).get("pmid", ""))
                    .replace("https://pubmed.ncbi.nlm.nih.gov/", "")
                    .strip("/")
                )
                matched = lookup.get(doi_raw) or lookup.get(pmid_raw)
                if matched:
                    matched.citation_count = cited
                    matched.openalex_id = oa_id
                    if last_id:
                        matched.last_author_openalex_id = last_id
                    if last_inst:
                        matched.last_author_institution = last_inst
        except Exception as e:
            print(f"[OpenAlex] Warning: {e}")
        time.sleep(0.2)

    # DOI batches
    doi_list = list(doi_map.keys())
    for i in range(0, len(doi_list), batch_size):
        batch = doi_list[i : i + batch_size]
        filter_str = "doi:" + "|".join(batch)
        fetch_works_batch(filter_str, {d.lower(): p for d, p in doi_map.items()})
        print(f"[OpenAlex] Enriched DOI batch {i // batch_size + 1}")

    # PMID batches (fallback)
    pmid_list = list(pmid_map.keys())
    for i in range(0, len(pmid_list), batch_size):
        batch = pmid_list[i : i + batch_size]
        filter_str = "ids.pmid:" + "|".join(batch)
        fetch_works_batch(filter_str, pmid_map)
        print(f"[OpenAlex] Enriched PMID batch {i // batch_size + 1}")

    # Batch-fetch author h-index
    author_ids = list(
        {p.last_author_openalex_id for p in papers if p.last_author_openalex_id}
    )
    if not author_ids:
        return
    for i in range(0, len(author_ids), batch_size):
        batch = author_ids[i : i + batch_size]
        filter_str = "openalex_id:" + "|".join(batch)
        params = {
            "filter": filter_str,
            "select": "id,summary_stats",
            "per-page": batch_size,
            "mailto": CONTACT_EMAIL,
        }
        try:
            resp = requests.get(
                f"{OPENALEX_BASE}/authors",
                params=params,
                headers=headers,
                timeout=15,
            )
            resp.raise_for_status()
            for author in resp.json().get("results", []):
                oid = _openalex_id_short(author.get("id") or "")
                stats = author.get("summary_stats") or {}
                h_index = stats.get("h_index")
                if oid and h_index is not None:
                    for p in papers:
                        if p.last_author_openalex_id == oid:
                            p.last_author_h_index = h_index
        except Exception as e:
            print(f"[OpenAlex] Authors warning: {e}")
        time.sleep(0.2)
        print(f"[OpenAlex] Author batch {i // batch_size + 1}")


# ---------------------------------------------------------------------------
# Stub scorer
# ---------------------------------------------------------------------------


def score_papers(papers: list[Paper]) -> None:
    """Apply stub scoring in-place. Updates journal_score, article_type_score, author_score, total_score."""
    for paper in papers:
        # Journal score
        journal_key = paper.journal.lower()
        j_score = 0
        for journal_name, tier in JOURNAL_TIERS.items():
            if journal_name in journal_key:
                j_score = tier
                break
        paper.journal_score = j_score

        # Article type score — take the highest matching score
        at_score = 0
        for atype in paper.article_types.split(" | "):
            at_score = max(at_score, ARTICLE_TYPE_SCORES.get(atype.strip(), 0))
        paper.article_type_score = at_score

        # Author prior (last author h-index)
        author_score = 0
        h = paper.last_author_h_index
        if h is not None:
            for min_h, points in AUTHOR_H_INDEX_BANDS:
                if h >= min_h:
                    author_score = points
                    break
        paper.author_score = author_score

        paper.total_score = (
            paper.journal_score + paper.article_type_score + paper.author_score
        )


# ---------------------------------------------------------------------------
# CSV output
# ---------------------------------------------------------------------------


def write_csv(papers: list[Paper], filepath: str) -> None:
    """Write sorted papers to CSV."""
    sorted_papers = sorted(papers, key=lambda p: p.total_score, reverse=True)
    fieldnames = [f.name for f in fields(Paper)]

    with open(filepath, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for paper in sorted_papers:
            writer.writerow({f.name: getattr(paper, f.name) for f in fields(Paper)})

    print(f"[Output] Wrote {len(sorted_papers)} papers to {filepath}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

# Drug-resistant epilepsy MeSH term + clinical focus filter
DRE_QUERY = (
    '"Drug Resistant Epilepsy"[MeSH Terms] '
    'AND ("Clinical Trial"[pt] OR "Randomized Controlled Trial"[pt] '
    'OR "Systematic Review"[pt] OR "Meta-Analysis"[pt] '
    'OR "Multicenter Study"[pt] OR "Observational Study"[pt] OR "Review"[pt])'
)


# EPILEPSY_ALL_QUERY = '"Epilepsy"[MeSH Terms]'


def main():
    parser = argparse.ArgumentParser(description="Epilepsy paper curation prototype")
    parser.add_argument(
        "--days", type=int, default=30, help="Look-back window in days (default: 30)"
    )
    parser.add_argument(
        "--max", type=int, default=200, help="Max PMIDs to fetch (default: 200)"
    )
    parser.add_argument(
        "--out", type=str, default="epilepsy_papers.csv", help="Output CSV filename"
    )
    args = parser.parse_args()

    print("\n=== Epilepsy Paper Agent — Stage 1 Prototype ===")
    print("Query scope : Drug-Resistant Epilepsy (clinical, MeSH)")
    # print("Query scope : All Epilepsy (clinical and basic science, MeSH)")
    print(f"Date window : last {args.days} days")
    print(f"Max results : {args.max}")
    print(f"Output file : {args.out}\n")

    # 1. ESearch
    pmids = pubmed_esearch(DRE_QUERY, days=args.days, max_results=args.max)
    if not pmids:
        print("No results found. Try widening the date window with --days.")
        return

    # 2. EFetch
    papers = pubmed_efetch(pmids)
    print(f"\n[EFetch] Total parsed: {len(papers)} papers")

    # 3. OpenAlex enrichment
    print("\n[OpenAlex] Starting enrichment...")
    openalex_enrich(papers)

    # 4. Stub scoring
    score_papers(papers)
    print("[Scorer] Scoring complete")

    # 5. CSV output
    write_csv(papers, args.out)
    print("\nDone.")


if __name__ == "__main__":
    main()
