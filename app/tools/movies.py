"""Movie tools backed by the TMDB API (themoviedb.org)."""

import functools
import os

import httpx
from loguru import logger
from pipecat.services.llm_service import FunctionCallParams
from pydantic import BaseModel, ValidationError

TMDB_URL = "https://api.themoviedb.org/3"
# The most movies a tool lists at once. Short lists are easier to say aloud.
MAX_MOVIES = 5


# ===== Results =====
# A tool returns a model whose name ends in ToolResult, and `tmdb_tool` converts it to a dict
# for the LLM. The other models are parts of a result or internal helpers.


class MovieMatch(BaseModel):
    id: int
    title: str
    year: int | None


class NotFoundToolResult(BaseModel):
    found: bool = False


class ErrorToolResult(BaseModel):
    error: str


class CastMember(BaseModel):
    name: str
    character: str


class MovieSummary(BaseModel):
    title: str
    year: int | None
    rating: float
    overview: str

    @classmethod
    def from_tmdb(cls, raw: dict) -> "MovieSummary":
        return cls(
            title=raw["title"],
            year=to_year(raw.get("release_date")),
            rating=round(raw["vote_average"], 1),
            overview=raw["overview"],
        )


class MovieDetailsToolResult(BaseModel):
    title: str
    year: int | None
    runtime_minutes: int | None
    rating: float
    genres: list[str]
    overview: str
    directors: list[str]
    cast: list[CastMember]

    @classmethod
    def from_tmdb(cls, raw: dict) -> "MovieDetailsToolResult":
        credits = raw["credits"]
        top_cast = sorted(credits["cast"], key=lambda person: person["order"])[:5]
        return cls(
            title=raw["title"],
            year=to_year(raw.get("release_date")),
            runtime_minutes=raw.get("runtime") or None,
            rating=round(raw["vote_average"], 1),
            genres=[genre["name"] for genre in raw["genres"]],
            overview=raw["overview"],
            directors=[crew["name"] for crew in credits["crew"] if crew["job"] == "Director"],
            cast=[CastMember(name=p["name"], character=p["character"]) for p in top_cast],
        )


class RecommendationsToolResult(BaseModel):
    title: str
    year: int | None
    recommendations: list[MovieSummary]


# ===== TMDB helpers =====


def tmdb_client() -> httpx.AsyncClient:
    """A TMDB client. Use it as `async with tmdb_client() as tmdb:`."""
    return httpx.AsyncClient(
        base_url=TMDB_URL,
        headers={"Authorization": f"Bearer {os.environ['TMDB_API_TOKEN']}"},
        timeout=5,
    )


def tmdb_tool(tool):
    """Send the result a tool returns to the LLM, or an ErrorToolResult if TMDB fails."""

    # functools.wraps is required. Pipecat builds the LLM's tool schema from a function's name,
    # signature and docstring. Without it, every decorated tool would be named "wrapper", take
    # required `args` and `kwargs` parameters, and have no description, so the LLM could not
    # call any of them correctly.
    @functools.wraps(tool)
    async def wrapper(params: FunctionCallParams, *args, **kwargs):
        try:
            result = await tool(params, *args, **kwargs)
        except (httpx.HTTPError, ValidationError) as e:
            logger.warning(f"{tool.__name__} failed: {e!r}")
            result = ErrorToolResult(error="Movie lookup is unavailable right now.")
        await params.result_callback(result.model_dump())

    return wrapper


def to_year(release_date: str | None) -> int | None:
    """TMDB dates look like "2024-03-01" and are sometimes empty."""
    return int(release_date[:4]) if release_date else None


async def resolve_movie(
    tmdb: httpx.AsyncClient, title: str, year: int | None = None
) -> MovieMatch | None:
    """Find the movie the caller means, or None.

    TMDB doesn't document its search order, so choose explicitly: prefer an exact
    title match (ignoring case), otherwise take the most popular result.
    """
    query = {"query": title}
    if year:
        query["primary_release_year"] = year
    response = await tmdb.get("/search/movie", params=query)
    results = response.raise_for_status().json()["results"]
    if not results:
        return None
    exact = [movie for movie in results if movie["title"].lower() == title.lower()]
    best = max(exact or results, key=lambda movie: movie["popularity"])
    return MovieMatch(
        id=best["id"],
        title=best["title"],
        year=to_year(best.get("release_date")),
    )


# ===== Tools =====


@tmdb_tool
async def get_movie_details(
    params: FunctionCallParams, title: str, year: int | None = None
) -> MovieDetailsToolResult | NotFoundToolResult:
    """Get details about a movie: runtime, rating, genres, plot, directors and top cast.

    Args:
        title: The movie title, e.g. "Dune: Part Two".
        year: The release year, to tell apart movies with the same title. Optional.
    """
    async with tmdb_client() as tmdb:
        movie = await resolve_movie(tmdb, title, year)
        if movie is None:
            return NotFoundToolResult()
        response = await tmdb.get(f"/movie/{movie.id}", params={"append_to_response": "credits"})
    return MovieDetailsToolResult.from_tmdb(response.raise_for_status().json())


@tmdb_tool
async def get_recommendations(
    params: FunctionCallParams, title: str, year: int | None = None
) -> RecommendationsToolResult | NotFoundToolResult:
    """
    Recommend up to 5 movies similar to one the caller likes, each with its year, rating and plot.

    Args:
        title: The movie the caller likes, e.g. "Good Will Hunting".
        year: The release year, to tell apart movies with the same title. Optional.
    """
    async with tmdb_client() as tmdb:
        movie = await resolve_movie(tmdb, title, year)
        if movie is None:
            return NotFoundToolResult()
        response = await tmdb.get(f"/movie/{movie.id}/recommendations")
    results = response.raise_for_status().json()["results"][:MAX_MOVIES]
    return RecommendationsToolResult(
        title=movie.title,
        year=movie.year,
        recommendations=[MovieSummary.from_tmdb(result) for result in results],
    )
