"""Tests for the movie tools' own logic. TMDB is mocked, so nothing here touches the network."""

from types import SimpleNamespace

import httpx
import pytest

from app.session.tool_deps import create_client_tmdb
from app.tools.movies import (
    MAX_FILMOGRAPHY_MOVIES,
    MAX_MOVIES,
    MIN_RUNTIME_MINUTES,
    FilmographyToolResult,
    discover_movies,
    resolve_movie,
)

TMDB_PAGE_SIZE = 20  # Results per page from TMDB's /discover/movie.
SEARCH_URL = "https://api.themoviedb.org/3/search/movie"
DISCOVER_URL = "https://api.themoviedb.org/3/discover/movie"


@pytest.fixture(autouse=True)
def tmdb_token(monkeypatch):
    monkeypatch.setenv("TMDB_API_TOKEN", "test-token")


class FakeParams:
    """Stands in for Pipecat's FunctionCallParams: captures what a tool sends to the LLM."""

    def __init__(self, tmdb: httpx.AsyncClient):
        # Stands in for ToolDeps, with only the field the movie tools read.
        self.app_resources = SimpleNamespace(client_tmdb=tmdb)

    async def result_callback(self, result: dict) -> None:
        self.result = result


async def run(tool, **arguments) -> dict:
    async with create_client_tmdb() as tmdb:
        params = FakeParams(tmdb)
        await tool(params, **arguments)
    return params.result


# ===== Filmography selection =====
# Guards against duplicates or unreleased films reaching the caller.


def credit(movie_id: int, title: str, votes: int, release_date: str = "2000-01-01", **fields):
    """One credit as TMDB returns it, with only the fields the code reads."""
    return {
        "id": movie_id,
        "title": title,
        "vote_count": votes,
        "vote_average": 7.0,
        "release_date": release_date,
        **fields,
    }


def test_director_credits_are_merged_dated_in_department_and_most_voted_first():
    person = {"name": "Dana Director", "known_for_department": "Directing"}
    credits = {
        "cast": [credit(9, "Cameo", 99999, character="Himself")],  # Ignored: not an actor.
        "crew": [
            credit(1, "Quiet Film", 100, department="Directing", job="Director"),
            credit(2, "Big Film", 5000, department="Directing", job="Director"),
            credit(2, "Big Film", 5000, department="Directing", job="Second Unit Director"),
            credit(3, "Unreleased", 9000, release_date="", department="Directing", job="Director"),
            credit(4, "Score Credit", 8000, department="Sound", job="Composer"),
        ],
    }
    result = FilmographyToolResult.from_tmdb(person, credits)
    assert [(m.title, m.role) for m in result.movies] == [
        ("Big Film", "Director, Second Unit Director"),
        ("Quiet Film", "Director"),
    ]


def test_actor_credits_use_the_character_not_crew_jobs():
    person = {"name": "Alex Actor", "known_for_department": "Acting"}
    credits = {
        "cast": [credit(1, "Lead Role", 500, character="Detective Kane")],
        "crew": [credit(2, "Produced It", 9000, department="Production", job="Producer")],
    }
    result = FilmographyToolResult.from_tmdb(person, credits)
    assert [(m.title, m.role) for m in result.movies] == [("Lead Role", "Detective Kane")]


def test_filmography_keeps_only_the_most_voted_movies():
    person = {"name": "Alex Actor", "known_for_department": "Acting"}
    total = MAX_FILMOGRAPHY_MOVIES + 2
    cast = [credit(n, f"Movie {n}", votes=n, character="X") for n in range(1, total + 1)]
    result = FilmographyToolResult.from_tmdb(person, {"cast": cast, "crew": []})
    most_voted = [f"Movie {n}" for n in range(total, total - MAX_FILMOGRAPHY_MOVIES, -1)]
    assert [m.title for m in result.movies] == most_voted


# ===== resolve_movie tie-breaking =====
# Guards against silently answering about the wrong movie.


def search_result(movie_id: int, title: str, year: int, popularity: float) -> dict:
    return {
        "id": movie_id,
        "title": title,
        "release_date": f"{year}-01-01",
        "popularity": popularity,
    }


DUNES = [
    search_result(1, "Dune", 2021, popularity=47),
    search_result(2, "Dune: Part Two", 2024, popularity=59),  # More popular, but not asked for.
    search_result(3, "Dune", 1984, popularity=15),
]


async def resolve(respx_mock, results: list[dict], title: str, year: int | None = None):
    """Run resolve_movie against a mocked search. Returns the match and the search request."""
    route = respx_mock.get(SEARCH_URL).mock(
        return_value=httpx.Response(200, json={"results": results})
    )
    async with create_client_tmdb() as tmdb:
        match = await resolve_movie(tmdb, title, year)
    return match, route.calls.last.request


async def test_exact_title_beats_a_more_popular_sequel(respx_mock):
    match, _ = await resolve(respx_mock, DUNES, "Dune")
    assert (match.id, match.year) == (1, 2021)  # The most popular of the two exact "Dune"s.


async def test_title_match_ignores_case(respx_mock):
    match, _ = await resolve(respx_mock, DUNES, "dune")
    assert match.id == 1


async def test_without_an_exact_match_the_most_popular_result_wins(respx_mock):
    results = [
        search_result(1, "Obscure Thing", 2001, popularity=3),
        search_result(2, "Famous Thing", 2002, popularity=90),
    ]
    match, _ = await resolve(respx_mock, results, "Thing")
    assert match.id == 2


async def test_release_year_is_sent_to_tmdb(respx_mock):
    _, request = await resolve(respx_mock, DUNES, "Dune", year=1984)
    assert request.url.params["primary_release_year"] == "1984"


async def test_no_results_means_no_match(respx_mock):
    match, _ = await resolve(respx_mock, [], "zzzxqwv")
    assert match is None


# ===== discover_movies paging and filters =====
# Guards against off-by-one paging bugs, which fail quietly.


def mock_discover(respx_mock):
    movies = [
        {"title": f"Movie {n}", "release_date": "1999-01-01", "vote_average": 7.0, "overview": ""}
        for n in range(1, TMDB_PAGE_SIZE + 1)
    ]
    return respx_mock.get(DISCOVER_URL).mock(
        return_value=httpx.Response(200, json={"results": movies})
    )


async def titles(page: int) -> list[str]:
    result = await run(discover_movies, page=page)
    return [movie["title"] for movie in result.get("movies", [])]


async def test_pages_are_consecutive_slices_with_no_gaps_or_overlap(respx_mock):
    mock_discover(respx_mock)
    pages = [await titles(page) for page in range(1, TMDB_PAGE_SIZE // MAX_MOVIES + 1)]
    assert all(len(page) == MAX_MOVIES for page in pages)
    assert sum(pages, []) == [f"Movie {n}" for n in range(1, TMDB_PAGE_SIZE + 1)]


async def test_page_zero_acts_as_page_one_and_past_the_end_finds_nothing(respx_mock):
    mock_discover(respx_mock)
    first_page = await titles(1)
    assert first_page and await titles(0) == first_page
    assert await run(discover_movies, page=TMDB_PAGE_SIZE // MAX_MOVIES + 1) == {"found": False}


async def test_filters_are_sent_to_tmdb_and_genres_match_by_name(respx_mock):
    route = mock_discover(respx_mock)
    await run(
        discover_movies,
        genres=["comedy", "ROMANCE"],
        min_year=1990,
        max_year=1999,
        max_runtime_minutes=120,
    )
    sent = route.calls.last.request.url.params
    assert sent["with_genres"] == "35,10749"  # Comedy AND Romance, whatever the case.
    assert sent["primary_release_date.gte"] == "1990-01-01"
    assert sent["primary_release_date.lte"] == "1999-12-31"
    assert sent["with_runtime.lte"] == "120"
    assert sent["with_runtime.gte"] == str(MIN_RUNTIME_MINUTES)  # Keeps short films out.


async def test_unknown_genre_returns_the_valid_names_without_calling_tmdb(respx_mock):
    result = await run(discover_movies, genres=["Sci-Fi"])
    assert "Science Fiction" in result["error"]
    assert not respx_mock.calls
