"""Unit tests for OpenAlex enrichment and author scoring (mocked HTTP)."""

from unittest.mock import patch, MagicMock

from epilepsy_fetch import (
    Paper,
    openalex_enrich,
    score_papers,
    _openalex_id_short,
    _last_authorship_from_work,
    AUTHOR_H_INDEX_BANDS,
)


# ---------------------------------------------------------------------------
# Helpers / parsing
# ---------------------------------------------------------------------------


class TestOpenalexIdShort:
    def test_full_url(self):
        assert _openalex_id_short("https://openalex.org/A5023888391") == "A5023888391"

    def test_empty(self):
        assert _openalex_id_short("") == ""

    def test_trailing_slash(self):
        assert _openalex_id_short("https://openalex.org/A123/") == "A123"


class TestLastAuthorshipFromWork:
    def test_multiple_authors_use_last_in_list(self):
        work = {
            "authorships": [
                {"author": {"id": "https://openalex.org/A1"}, "institutions": []},
                {"author": {"id": "https://openalex.org/A2"}, "institutions": [{"display_name": "University X"}]},
            ]
        }
        id_short, inst = _last_authorship_from_work(work)
        assert id_short == "A2"
        assert inst == "University X"

    def test_author_position_last_preferred(self):
        work = {
            "authorships": [
                {"author": {"id": "https://openalex.org/A1"}, "author_position": "first", "institutions": []},
                {"author": {"id": "https://openalex.org/A2"}, "author_position": "middle", "institutions": []},
                {"author": {"id": "https://openalex.org/A3"}, "author_position": "last", "institutions": [{"display_name": "Lab Y"}]},
            ]
        }
        id_short, inst = _last_authorship_from_work(work)
        assert id_short == "A3"
        assert inst == "Lab Y"

    def test_single_author_treated_as_last(self):
        work = {
            "authorships": [
                {"author": {"id": "https://openalex.org/A99"}, "institutions": [{"display_name": "Solo Inc"}]},
            ]
        }
        id_short, inst = _last_authorship_from_work(work)
        assert id_short == "A99"
        assert inst == "Solo Inc"

    def test_no_authorships_returns_empty(self):
        work = {"authorships": []}
        id_short, inst = _last_authorship_from_work(work)
        assert id_short == ""
        assert inst == ""

    def test_missing_authorships_key_returns_empty(self):
        work = {}
        id_short, inst = _last_authorship_from_work(work)
        assert id_short == ""
        assert inst == ""


# ---------------------------------------------------------------------------
# Works response parsing (mocked)
# ---------------------------------------------------------------------------


def _make_paper(pmid: str = "123", doi: str = "") -> Paper:
    return Paper(
        pmid=pmid,
        title="Test",
        abstract="",
        journal="",
        pub_date="2025-01",
        article_types="",
        first_author="",
        last_author="",
        doi=doi,
    )


def test_openalex_enrich_works_parsing_last_author_and_institution():
    """Works response with authorships sets last_author_openalex_id and last_author_institution."""
    paper = _make_paper(doi="10.1234/foo")
    works_resp = {
        "results": [
            {
                "doi": "https://doi.org/10.1234/foo",
                "ids": {},
                "cited_by_count": 5,
                "id": "https://openalex.org/W1",
                "authorships": [
                    {"author": {"id": "https://openalex.org/A1"}, "institutions": []},
                    {"author": {"id": "https://openalex.org/A2"}, "institutions": [{"display_name": "Harvard"}]},
                ],
            }
        ]
    }
    authors_resp = {"results": []}

    def fake_get(url, params=None, headers=None, timeout=None):
        r = MagicMock()
        r.raise_for_status = MagicMock()
        if "/works" in url:
            r.json.return_value = works_resp
        else:
            r.json.return_value = authors_resp
        return r

    with patch("epilepsy_fetch.requests.get", side_effect=fake_get), patch("epilepsy_fetch.time.sleep"):
        openalex_enrich([paper])

    assert paper.citation_count == 5
    assert paper.openalex_id == "https://openalex.org/W1"
    assert paper.last_author_openalex_id == "A2"
    assert paper.last_author_institution == "Harvard"
    assert paper.last_author_h_index is None  # no author batch returned h_index


def test_openalex_enrich_work_with_no_authorships_leaves_last_author_none():
    """Work with empty authorships does not set last_author_*."""
    paper = _make_paper(doi="10.1234/bar")
    works_resp = {
        "results": [
            {
                "doi": "https://doi.org/10.1234/bar",
                "ids": {},
                "cited_by_count": 0,
                "id": "https://openalex.org/W2",
                "authorships": [],
            }
        ]
    }

    def fake_get(url, params=None, headers=None, timeout=None):
        r = MagicMock()
        r.raise_for_status = MagicMock()
        r.json.return_value = works_resp
        return r

    with patch("epilepsy_fetch.requests.get", side_effect=fake_get), patch("epilepsy_fetch.time.sleep"):
        openalex_enrich([paper])

    assert paper.last_author_openalex_id is None
    assert paper.last_author_institution is None
    assert paper.last_author_h_index is None


def test_openalex_enrich_author_batch_sets_h_index():
    """Authors response with summary_stats.h_index sets last_author_h_index on papers."""
    paper = _make_paper(doi="10.1234/baz")
    paper.last_author_openalex_id = "A42"
    works_resp = {
        "results": [
            {
                "doi": "https://doi.org/10.1234/baz",
                "ids": {},
                "cited_by_count": 0,
                "id": "https://openalex.org/W3",
                "authorships": [{"author": {"id": "https://openalex.org/A42"}, "institutions": []}],
            }
        ]
    }
    authors_resp = {
        "results": [
            {"id": "https://openalex.org/A42", "summary_stats": {"h_index": 12}},
        ]
    }

    call_count = 0

    def fake_get(url, params=None, headers=None, timeout=None):
        nonlocal call_count
        r = MagicMock()
        r.raise_for_status = MagicMock()
        if "/works" in url:
            r.json.return_value = works_resp
        else:
            r.json.return_value = authors_resp
        call_count += 1
        return r

    with patch("epilepsy_fetch.requests.get", side_effect=fake_get), patch("epilepsy_fetch.time.sleep"):
        openalex_enrich([paper])

    assert paper.last_author_h_index == 12


def test_openalex_enrich_author_without_h_index_leaves_none():
    """Author in response but no summary_stats.h_index leaves last_author_h_index None."""
    paper = _make_paper(doi="10.1234/qux")
    paper.last_author_openalex_id = "A7"
    works_resp = {
        "results": [
            {
                "doi": "https://doi.org/10.1234/qux",
                "ids": {},
                "cited_by_count": 0,
                "id": "https://openalex.org/W4",
                "authorships": [{"author": {"id": "https://openalex.org/A7"}, "institutions": []}],
            }
        ]
    }
    authors_resp = {"results": [{"id": "https://openalex.org/A7", "summary_stats": {}}]}

    def fake_get(url, params=None, headers=None, timeout=None):
        r = MagicMock()
        r.raise_for_status = MagicMock()
        if "/works" in url:
            r.json.return_value = works_resp
        else:
            r.json.return_value = authors_resp
        return r

    with patch("epilepsy_fetch.requests.get", side_effect=fake_get), patch("epilepsy_fetch.time.sleep"):
        openalex_enrich([paper])

    assert paper.last_author_h_index is None


def test_openalex_enrich_two_papers_same_last_author_both_get_h_index():
    """Two papers sharing the same last author get the same last_author_h_index."""
    p1 = _make_paper(pmid="1", doi="")
    p2 = _make_paper(pmid="2", doi="")
    works_resp = {
        "results": [
            {
                "ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/1"},
                "doi": None,
                "cited_by_count": 0,
                "id": "https://openalex.org/Wa",
                "authorships": [{"author": {"id": "https://openalex.org/Ashared"}, "institutions": []}],
            },
            {
                "ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/2"},
                "doi": None,
                "cited_by_count": 0,
                "id": "https://openalex.org/Wb",
                "authorships": [{"author": {"id": "https://openalex.org/Ashared"}, "institutions": []}],
            },
        ]
    }
    authors_resp = {
        "results": [{"id": "https://openalex.org/Ashared", "summary_stats": {"h_index": 25}}]
    }

    def fake_get(url, params=None, headers=None, timeout=None):
        r = MagicMock()
        r.raise_for_status = MagicMock()
        if "/works" in url:
            r.json.return_value = works_resp
        else:
            r.json.return_value = authors_resp
        return r

    with patch("epilepsy_fetch.requests.get", side_effect=fake_get), patch("epilepsy_fetch.time.sleep"):
        openalex_enrich([p1, p2])

    assert p1.last_author_openalex_id == "Ashared"
    assert p2.last_author_openalex_id == "Ashared"
    assert p1.last_author_h_index == 25
    assert p2.last_author_h_index == 25


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def test_score_papers_author_bands():
    """author_score follows AUTHOR_H_INDEX_BANDS; None h_index -> 0."""
    # Build papers with fixed journal/article_type so total = 0 + 0 + author_score
    def p(h_index):
        paper = Paper(
            pmid="1", title="", abstract="", journal="Unknown", pub_date="", article_types="",
            first_author="", last_author="", doi="",
            last_author_h_index=h_index,
        )
        return paper

    papers = [p(None), p(3), p(8), p(15), p(25)]
    score_papers(papers)
    # None -> 0, 3 -> 0, 8 -> 1 (>=5), 15 -> 2 (>=10), 25 -> 3 (>=20)
    assert papers[0].author_score == 0
    assert papers[1].author_score == 0
    assert papers[2].author_score == 1
    assert papers[3].author_score == 2
    assert papers[4].author_score == 3

    assert papers[0].total_score == papers[0].journal_score + papers[0].article_type_score + 0
    assert papers[4].total_score == papers[4].journal_score + papers[4].article_type_score + 3


def test_score_papers_total_includes_author_score():
    """total_score = journal_score + article_type_score + author_score."""
    paper = Paper(
        pmid="1", title="", abstract="", journal="Epilepsia", pub_date="", article_types="Meta-Analysis",
        first_author="", last_author="", doi="",
        last_author_h_index=22,
    )
    score_papers([paper])
    # Epilepsia -> 3, Meta-Analysis -> 3, h_index 22 -> 3
    assert paper.journal_score == 3
    assert paper.article_type_score == 3
    assert paper.author_score == 3
    assert paper.total_score == 9
