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
# A filmography gets a longer list, since callers ask "what else has she been in?".
MAX_FILMOGRAPHY_MOVIES = 8
# Where-to-watch answers are for this country.
WATCH_REGION = "US"
# Movies shorter than this are short films, which discover_movies skips.
MIN_RUNTIME_MINUTES = 60
# TMDB's movie genres, from GET /genre/movie/list. Keep in sync with the list in the
# discover_movies docstring, which the LLM reads.
GENRE_IDS = {
    "Action": 28,
    "Adventure": 12,
    "Animation": 16,
    "Comedy": 35,
    "Crime": 80,
    "Documentary": 99,
    "Drama": 18,
    "Family": 10751,
    "Fantasy": 14,
    "History": 36,
    "Horror": 27,
    "Music": 10402,
    "Mystery": 9648,
    "Romance": 10749,
    "Science Fiction": 878,
    "TV Movie": 10770,
    "Thriller": 53,
    "War": 10752,
    "Western": 37,
}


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


class FilmographyEntry(BaseModel):
    title: str
    year: int | None
    rating: float
    role: str

    @classmethod
    def from_tmdb(cls, raw: dict, role: str) -> "FilmographyEntry":
        return cls(
            title=raw["title"],
            year=to_year(raw.get("release_date")),
            rating=round(raw["vote_average"], 1),
            role=role,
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


class WatchOptionsToolResult(BaseModel):
    title: str
    year: int | None
    stream: list[str]
    free_with_ads: list[str]
    free: list[str]
    rent: list[str]
    buy: list[str]

    @classmethod
    def from_tmdb(cls, movie: MovieMatch, raw: dict) -> "WatchOptionsToolResult":
        region = raw["results"].get(WATCH_REGION, {})

        def provider_names(category: str) -> list[str]:
            providers = sorted(region.get(category, []), key=lambda p: p["display_priority"])
            return [provider["provider_name"] for provider in providers]

        return cls(
            title=movie.title,
            year=movie.year,
            stream=provider_names("flatrate"),
            free_with_ads=provider_names("ads"),
            free=provider_names("free"),
            rent=provider_names("rent"),
            buy=provider_names("buy"),
        )


class DiscoverMoviesToolResult(BaseModel):
    movies: list[MovieSummary]


class FilmographyToolResult(BaseModel):
    name: str
    known_for: str
    movies: list[FilmographyEntry]

    @classmethod
    def from_tmdb(cls, person: dict, credits: dict) -> "FilmographyToolResult":
        department = person["known_for_department"]
        if department == "Acting":
            credited = [(movie, movie["character"]) for movie in credits["cast"]]
        else:
            crew = [movie for movie in credits["crew"] if movie["department"] == department]
            credited = [(movie, movie["job"]) for movie in crew]

        # A movie can be credited more than once (e.g. two crew jobs), and unreleased
        # movies have no release date. Keep one entry per released movie.
        roles_by_movie: dict[int, tuple[dict, list[str]]] = {}
        for movie, role in credited:
            if movie.get("release_date"):
                _, roles = roles_by_movie.setdefault(movie["id"], (movie, []))
                if role not in roles:
                    roles.append(role)

        best_known = sorted(
            roles_by_movie.values(), key=lambda item: item[0]["vote_count"], reverse=True
        )
        return cls(
            name=person["name"],
            known_for=department,
            movies=[
                FilmographyEntry.from_tmdb(movie, ", ".join(roles))
                for movie, roles in best_known[:MAX_FILMOGRAPHY_MOVIES]
            ],
        )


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
    """Recommend movies similar to one the caller likes, each with its year, rating and plot.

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


@tmdb_tool
async def get_watch_options(
    params: FunctionCallParams, title: str, year: int | None = None
) -> WatchOptionsToolResult | NotFoundToolResult:
    """Find where a movie can be watched: streaming, free, rent or buy.

    Args:
        title: The movie title, e.g. "Arrival".
        year: The release year, to tell apart movies with the same title. Optional.
    """
    async with tmdb_client() as tmdb:
        movie = await resolve_movie(tmdb, title, year)
        if movie is None:
            return NotFoundToolResult()
        response = await tmdb.get(f"/movie/{movie.id}/watch/providers")
    return WatchOptionsToolResult.from_tmdb(movie, response.raise_for_status().json())


@tmdb_tool
async def discover_movies(
    params: FunctionCallParams,
    genres: list[str] | None = None,
    min_year: int | None = None,
    max_year: int | None = None,
    max_runtime_minutes: int | None = None,
    page: int = 1,
) -> DiscoverMoviesToolResult | NotFoundToolResult | ErrorToolResult:
    """Find top-rated movies by genre, release years and maximum length.

    Use this when the caller describes what they want but does not name a movie they like.
    If they name a movie and want similar ones, use get_recommendations instead.

    Args:
        genres: Genre names. Each name MUST exactly match one of the values listed here. Any
            other value, including synonyms such as "Sci-Fi" or "Rom-Com", is rejected. A movie
            must match all the genres you list. The values are: Action, Adventure, Animation,
            Comedy, Crime, Documentary, Drama, Family, Fantasy, History, Horror, Music, Mystery,
            Romance, Science Fiction, TV Movie, Thriller, War, Western.
        min_year: The earliest release year, e.g. 1990. Optional.
        max_year: The latest release year, e.g. 1999. Optional.
        max_runtime_minutes: The longest runtime in minutes. Optional.
        page: Which page of results to return, starting at 1. Ask for the next page for more.
    """
    # Sorting by rating alone would put films with a handful of votes on top.
    query = {
        "sort_by": "vote_average.desc",
        "vote_count.gte": 500,
        "with_runtime.gte": MIN_RUNTIME_MINUTES,
    }
    if genres:
        ids = {name.lower(): genre_id for name, genre_id in GENRE_IDS.items()}
        unknown = [name for name in genres if name.lower() not in ids]
        if unknown:
            valid = ", ".join(GENRE_IDS)
            return ErrorToolResult(error=f"Unknown genres: {unknown}. Valid genres: {valid}.")
        # A comma between genre IDs means AND.
        query["with_genres"] = ",".join(str(ids[name.lower()]) for name in genres)
    if min_year:
        query["primary_release_date.gte"] = f"{min_year}-01-01"
    if max_year:
        query["primary_release_date.lte"] = f"{max_year}-12-31"
    if max_runtime_minutes:
        query["with_runtime.lte"] = max_runtime_minutes

    async with tmdb_client() as tmdb:
        response = await tmdb.get("/discover/movie", params=query)
    # We page through TMDB's first 20 results. Pages past those come back empty.
    first = (max(page, 1) - 1) * MAX_MOVIES
    results = response.raise_for_status().json()["results"][first : first + MAX_MOVIES]
    if not results:
        return NotFoundToolResult()
    return DiscoverMoviesToolResult(movies=[MovieSummary.from_tmdb(result) for result in results])


@tmdb_tool
async def get_filmography(
    params: FunctionCallParams, name: str
) -> FilmographyToolResult | NotFoundToolResult:
    """List the best-known movies of an actor or director.

    Each movie includes the character they played or the job they did.

    Args:
        name: The person's name, e.g. "Denis Villeneuve".
    """
    async with tmdb_client() as tmdb:
        response = await tmdb.get("/search/person", params={"query": name})
        people = response.raise_for_status().json()["results"]
        if not people:
            return NotFoundToolResult()
        person = max(people, key=lambda p: p["popularity"])
        response = await tmdb.get(f"/person/{person['id']}/movie_credits")
    return FilmographyToolResult.from_tmdb(person, response.raise_for_status().json())
