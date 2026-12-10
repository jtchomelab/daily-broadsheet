import json
import re
import time
from datetime import date, timedelta
from urllib.parse import urlparse

import requests
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from feed_sources import HEADERS, fetch_feed_entries, scrape_article_text
from feedback_store import rank_items_by_feedback
from settings import (
    GEMINI_SYNTHESIS_MODEL,
    GEMINI_THINKING_LEVEL,
    MIN_SECONDS_BETWEEN_CALLS,
    THESPORTSDB_API_KEY,
    create_genai_client,
)

SPORTS_DESK_VERSION = 9
SCORE_REPORT_GROUPS = {"Chattanooga Lookouts Results"}
THESPORTSDB_SUPER_RUGBY_LEAGUE_ID = "4551"
THESPORTSDB_RUGBY_TARGETS = (
    ("All Blacks", re.compile(r"\b(?:new zealand|all blacks)\b", re.IGNORECASE)),
    ("South Africa", re.compile(r"\b(?:south africa|springboks)\b", re.IGNORECASE)),
    ("Italy", re.compile(r"\bitaly\b", re.IGNORECASE)),
)
THESPORTSDB_INCOMPLETE_STATUSES = {
    "NS", "1H", "HT", "2H", "ET", "POST", "CANC", "ABD", "SUSP", "PST", "TBD"
}
INJURY_SIGNALS = re.compile(
    r"\b(injur(?:y|ies|ed)|torn|tear|fractur(?:e|ed)|concussion|surgery|"
    r"surgical|illness|injured reserve|return to play|questionable|doubtful|"
    r"out for the season|day-to-day|ruled out|will miss|placed on (?:the )?ir)\b",
    re.IGNORECASE,
)
SCORE_RECAP_SIGNALS = re.compile(
    r"\b(?:game recap|match recap|postgame|box score|final score)\b|"
    r"\b(?:beat|beats|defeat|defeated|won)\b[^.]{0,80}\b\d{1,3}\s*[-–]\s*\d{1,3}\b|"
    r"\b\d{1,3}\s*[-–]\s*\d{1,3}\b",
    re.IGNORECASE,
)

SPORTS_SECTION = {
    "id": "sports",
    "title": "Sports Desk",
    "kicker": "Your teams, leagues & stories",
    "show_bias": False,
    "digest": True,
    "feeds": [
        ("NBA & Knicks", "S", "https://news.google.com/rss/search?q=NBA+New+York+Knicks+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("NBA League Headlines", "S", "https://news.google.com/rss/search?q=NBA+league+players+trade+news+-score+-recap+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("Bills, Vikings & Seahawks", "S", "https://news.google.com/rss/search?q=(%22Buffalo+Bills%22+OR+%22Minnesota+Vikings%22+OR+%22Seattle+Seahawks%22)+NFL+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("NFL League Headlines", "S", "https://news.google.com/rss/search?q=NFL+league+players+news+-score+-recap+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("Penn State & Syracuse Football", "S", "https://news.google.com/rss/search?q=(%22Penn+State%22+OR+%22Syracuse%22)+college+football+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("Buffalo, Chattanooga & Texas Football", "S", "https://news.google.com/rss/search?q=(%22Buffalo+Bulls%22+OR+%22Chattanooga+Mocs%22+OR+%22Texas+Longhorns%22)+football+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("Sabres & Ducks", "S", "https://news.google.com/rss/search?q=(%22Buffalo+Sabres%22+OR+%22Anaheim+Ducks%22)+NHL+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("Nashville Predators", "S", "https://news.google.com/rss/search?q=Nashville+Predators+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("NHL League Headlines", "S", "https://news.google.com/rss/search?q=NHL+league+players+news+-score+-recap+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("College Football Headlines", "S", "https://news.google.com/rss/search?q=college+football+major+news+-score+-recap+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("All Blacks & Springboks Rugby", "S", "https://news.google.com/rss/search?q=(%22All+Blacks%22+OR+%22Springboks%22+OR+%22Italy+rugby%22)+rugby+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("Super Rugby Pacific", "S", "https://news.google.com/rss/search?q=%22Super+Rugby+Pacific%22+rugby+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("Chattanooga Lookouts Results", "S", "https://news.google.com/rss/search?q=Chattanooga+Lookouts+baseball+score+when%3A14d&hl=en-US&gl=US&ceid=US:en"),
        ("Inter & Fiorentina Serie A", "S", "https://news.google.com/rss/search?q=(%22Inter+Milan%22+OR+Fiorentina)+Serie+A+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("Man City & Bayern Munich", "S", "https://news.google.com/rss/search?q=(%22Manchester+City%22+OR+%22Bayern+Munich%22)+football+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("Nashville SC MLS", "S", "https://news.google.com/rss/search?q=Nashville+SC+MLS+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("Global Soccer Headlines", "S", "https://news.google.com/rss/search?q=international+soccer+football+major+news+-score+-recap+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
    ],
    "injury_feeds": [
        ("Injury Watch: Knicks", "New York Knicks", "https://news.google.com/rss/search?q=New+York+Knicks+(injury+OR+injured+OR+availability)+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("Injury Watch: NFL teams", "Bills, Vikings & Seahawks", "https://news.google.com/rss/search?q=(%22Buffalo+Bills%22+OR+%22Minnesota+Vikings%22+OR+%22Seattle+Seahawks%22)+(injury+OR+injured+OR+availability)+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("Injury Watch: College Football", "Buffalo, Chattanooga, Penn State, Syracuse & Texas", "https://news.google.com/rss/search?q=(%22Penn+State%22+OR+%22Syracuse%22+OR+%22Texas+Longhorns%22+OR+%22Buffalo+Bulls%22+OR+%22Chattanooga+Mocs%22)+football+(injury+OR+injured+OR+availability)+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("Injury Watch: NHL teams", "Sabres, Ducks & Predators", "https://news.google.com/rss/search?q=(Sabres+OR+Ducks+OR+Predators)+NHL+(injury+OR+injured+OR+availability)+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("Injury Watch: European Soccer", "Man City, Inter, Fiorentina & Bayern", "https://news.google.com/rss/search?q=(%22Manchester+City%22+OR+%22Inter+Milan%22+OR+Fiorentina+OR+%22Bayern+Munich%22)+(injury+OR+injured+OR+availability)+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("Injury Watch: Nashville SC", "Nashville SC", "https://news.google.com/rss/search?q=Nashville+SC+(injury+OR+injured+OR+availability)+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
        ("Injury Watch: Rugby", "All Blacks, South Africa, Italy & Super Rugby Pacific", "https://news.google.com/rss/search?q=(%22All+Blacks%22+OR+Springboks+OR+%22Italy+rugby%22+OR+%22Super+Rugby+Pacific%22)+(injury+OR+injured+OR+availability)+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
    ],
}

SPORTS_SCOREBOARDS = {
    "NBA": {
        "filter": "nba",
        "path": "basketball/nba",
        "teams": {"Knicks": ("ny", ("new york knicks", "nyk", "ny"))},
    },
    "NFL": {
        "filter": "nfl",
        "path": "football/nfl",
        "teams": {
            "Bills": ("buf", ("buffalo bills", "buf")),
            "Vikings": ("min", ("minnesota vikings", "min")),
            "Seahawks": ("sea", ("seattle seahawks", "sea")),
        },
    },
    "College Football": {
        "filter": "college-football",
        "path": "football/college-football",
        "teams": {
            "Buffalo": ("2084", ("buffalo bulls", "buffalo")),
            "Chattanooga Mocs": ("236", ("chattanooga mocs", "chattanooga")),
            "Penn State": ("213", ("penn state",)),
            "Syracuse": ("183", ("syracuse",)),
            "Texas Longhorns": ("251", ("texas longhorns", "texas")),
        },
    },
    "NHL": {
        "filter": "nhl",
        "path": "hockey/nhl",
        "teams": {
            "Sabres": ("buf", ("buffalo sabres", "buf")),
            "Predators": ("nsh", ("nashville predators", "nsh")),
            "Ducks": ("ana", ("anaheim ducks", "ana")),
        },
    },
    "MLS": {
        "filter": "mls",
        "path": "soccer/usa.1",
        "teams": {"Nashville SC": ("18986", ("nashville sc", "nsh"))},
    },
    "Premier League": {
        "filter": "premier-league",
        "path": "soccer/eng.1",
        "teams": {"Man City": ("382", ("manchester city", "man city", "mci"))},
    },
    "Serie A": {
        "filter": "serie-a",
        "path": "soccer/ita.1",
        "teams": {
            "Inter": ("110", ("inter milan", "internazionale", "inter")),
            "Fiorentina": ("109", ("fiorentina", "fio")),
        },
    },
    "Bundesliga": {
        "filter": "bundesliga",
        "path": "soccer/ger.1",
        "teams": {"Bayern Munich": ("132", ("bayern munich", "fc bayern"))},
    },
}


class SportsArticleSection(BaseModel):
    heading: str = Field(description="Informative, specific subheading for this beat or storyline.")
    subheading: str = Field(
        default="",
        description="Optional clarifying deck line beneath the heading; leave empty if unnecessary.",
    )
    paragraphs: list[str] = Field(
        description="2 to 3 crisp, fact-dense paragraphs (4 to 5 sentences each) developing this storyline with named players, figures, and cited outlets."
    )


class SportsDigest(BaseModel):
    headline: str = Field(description="Crisp broadsheet sports headline capturing the week's defining storylines.")
    deck: str = Field(description="Two-sentence standfirst summarizing the major team and league developments.")
    body_sections: list[SportsArticleSection] = Field(
        description="4 to 6 structured thematic sections organized logically by league, team, or major injury/transaction arc."
    )


def score_window(target_date: str) -> tuple[date, date]:
    issue_day = date.fromisoformat(target_date)
    return issue_day - timedelta(days=6), issue_day


def format_score(value) -> str:
    if isinstance(value, dict):
        return str(value.get("displayValue") or value.get("value") or "")
    return str(value) if value is not None else ""


def scorecard_from_event(
    event: dict,
    league: str,
    sport_filter: str,
    label: str,
) -> dict | None:
    competitions = event.get("competitions", [])
    if not competitions:
        return None

    competition = competitions[0]
    competitors = competition.get("competitors", [])
    if len(competitors) < 2:
        return None

    teams = []
    for competitor in sorted(
        competitors, key=lambda item: item.get("homeAway") != "away"
    ):
        team = competitor.get("team", {})
        logos = team.get("logos", [])
        score_data = competitor.get("score")
        logo = team.get("logo") or (
            logos[0].get("href") if logos and isinstance(logos[0], dict) else None
        )
        teams.append(
            {
                "name": team.get("displayName", "Unknown"),
                "short_name": team.get("shortDisplayName")
                or team.get("abbreviation", ""),
                "score": format_score(score_data),
                "logo": logo,
                "winner": competitor.get("winner")
                or (score_data.get("winner") if isinstance(score_data, dict) else False),
            }
        )

    matchup = " vs. ".join(f"{team['name']} {team['score']}".strip() for team in teams)
    return {
        "label": label,
        "league": league,
        "sport_filter": sport_filter,
        "matchup": matchup,
        "date": event.get("date", "")[:10],
        "status": "Final",
        "teams": teams,
        "card_available": all(team["logo"] and team["score"] for team in teams),
    }


def _thesportsdb_get(endpoint: str, params: dict) -> dict | None:
    try:
        response = requests.get(
            endpoint,
            params=params,
            headers=HEADERS,
            timeout=12,
        )
        if response.status_code == 429:
            print("    [!] TheSportsDB rate limit reached (429); pausing further rugby lookups.")
            return {"_rate_limited": True}
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError) as exc:
        print(f"    [!] TheSportsDB lookup failed ({endpoint}): {exc}")
        return None


def _lookup_thesportsdb_team_badge(
    team_id: str | None, badge_cache: dict[str, str | None]
) -> str | None:
    if not team_id:
        return None
    key = str(team_id)
    if key in badge_cache:
        return badge_cache[key]

    badge = None
    endpoint = f"https://www.thesportsdb.com/api/v1/json/{THESPORTSDB_API_KEY}/lookupteam.php"
    payload = _thesportsdb_get(endpoint, {"id": key})
    if payload and not payload.get("_rate_limited"):
        teams = payload.get("teams") or []
        if teams and isinstance(teams[0], dict):
            badge = teams[0].get("strBadge") or teams[0].get("strTeamBadge")
        time.sleep(0.65)

    badge_cache[key] = badge
    return badge


def _match_thesportsdb_rugby_label(event: dict) -> str | None:
    league_id = str(event.get("idLeague") or "")
    league_name = (event.get("strLeague") or "").casefold()
    home_name = event.get("strHomeTeam") or ""
    away_name = event.get("strAwayTeam") or ""
    teams_text = f"{home_name} {away_name}"

    for label, pattern in THESPORTSDB_RUGBY_TARGETS:
        if pattern.search(teams_text):
            return label
    if league_id == THESPORTSDB_SUPER_RUGBY_LEAGUE_ID or "super rugby" in league_name:
        return "Super Rugby Pacific"
    return None


def _short_rugby_name(name: str) -> str:
    cleaned = re.sub(r"\s+Super Rugby$", "", (name or "").strip(), flags=re.IGNORECASE)
    return cleaned or "Unknown"


def fetch_thesportsdb_rugby_scores(target_date: str) -> list[dict]:
    window_start, window_end = score_window(target_date)
    raw_events: list[dict] = []
    rate_limited = False

    for offset in range(7):
        day = window_end - timedelta(days=offset)
        endpoint = f"https://www.thesportsdb.com/api/v1/json/{THESPORTSDB_API_KEY}/eventsday.php"
        payload = _thesportsdb_get(endpoint, {"d": day.isoformat(), "s": "Rugby"})
        if payload and payload.get("_rate_limited"):
            rate_limited = True
            break
        events = (payload or {}).get("events") or []
        if isinstance(events, list):
            raw_events.extend(events)
        if offset < 6:
            time.sleep(0.65)

    if not rate_limited:
        time.sleep(0.65)
        league_endpoint = (
            f"https://www.thesportsdb.com/api/v1/json/{THESPORTSDB_API_KEY}/eventspastleague.php"
        )
        payload = _thesportsdb_get(league_endpoint, {"id": THESPORTSDB_SUPER_RUGBY_LEAGUE_ID})
        events = (payload or {}).get("events") or []
        if isinstance(events, list):
            raw_events.extend(events)

    badge_cache: dict[str, str | None] = {}
    seen_ids: set[str] = set()
    scorecards: list[dict] = []

    for event in sorted(
        raw_events, key=lambda item: str(item.get("dateEvent") or ""), reverse=True
    ):
        if not isinstance(event, dict):
            continue
        event_date = str(event.get("dateEvent") or "")[:10]
        try:
            game_day = date.fromisoformat(event_date)
        except ValueError:
            continue
        if not window_start <= game_day <= window_end:
            continue

        status_raw = str(event.get("strStatus") or "").strip().upper()
        if status_raw in THESPORTSDB_INCOMPLETE_STATUSES:
            continue

        try:
            home_int = int(str(event.get("intHomeScore")))
            away_int = int(str(event.get("intAwayScore")))
        except (TypeError, ValueError):
            continue

        label = _match_thesportsdb_rugby_label(event)
        if not label:
            continue

        home_name = (event.get("strHomeTeam") or "Unknown").strip()
        away_name = (event.get("strAwayTeam") or "Unknown").strip()
        event_key = str(event.get("idEvent") or f"{event_date}:{away_name}:{home_name}")
        if event_key in seen_ids:
            continue
        seen_ids.add(event_key)

        away_logo = event.get("strAwayTeamBadge") or _lookup_thesportsdb_team_badge(
            event.get("idAwayTeam"), badge_cache
        )
        home_logo = event.get("strHomeTeamBadge") or _lookup_thesportsdb_team_badge(
            event.get("idHomeTeam"), badge_cache
        )
        away_score = str(away_int)
        home_score = str(home_int)
        teams = [
            {
                "name": away_name,
                "short_name": _short_rugby_name(away_name),
                "score": away_score,
                "logo": away_logo,
                "winner": away_int > home_int,
            },
            {
                "name": home_name,
                "short_name": _short_rugby_name(home_name),
                "score": home_score,
                "logo": home_logo,
                "winner": home_int > away_int,
            },
        ]
        scorecards.append(
            {
                "label": label,
                "league": event.get("strLeague") or "Rugby",
                "sport_filter": "rugby",
                "matchup": f"{away_name} {away_score} vs. {home_name} {home_score}",
                "date": event_date,
                "status": "Final",
                "teams": teams,
                "card_available": bool(away_logo and home_logo),
            }
        )

    return scorecards


def fetch_recent_scores(
    target_date: str, sports_items: list[dict] | None = None
) -> list[dict]:
    window_start, window_end = score_window(target_date)
    results = []
    seen_espn_games: set[tuple[str, str, str]] = set()
    for league, config in SPORTS_SCOREBOARDS.items():
        if not config["teams"]:
            continue
        for label, (team_slug, aliases) in config["teams"].items():
            endpoint = (
                f"https://site.api.espn.com/apis/site/v2/sports/{config['path']}"
                f"/teams/{team_slug}/schedule"
            )
            try:
                response = requests.get(endpoint, headers=HEADERS, timeout=12)
                response.raise_for_status()
                events = response.json().get("events", [])
            except (requests.RequestException, ValueError) as exc:
                print(f"    [!] {label} schedule lookup failed: {exc}")
                continue

            for event in sorted(
                events, key=lambda item: item.get("date", ""), reverse=True
            ):
                event_date = event.get("date", "")[:10]
                if not event_date:
                    continue
                game_day = date.fromisoformat(event_date)
                if not window_start <= game_day <= window_end:
                    continue
                competitions = event.get("competitions", [])
                if not competitions:
                    continue
                competition = competitions[0]
                if not competition.get("status", {}).get("type", {}).get("completed"):
                    continue
                competitors = competition.get("competitors", [])
                if len(competitors) < 2:
                    continue
                if not any(
                    str(competitor.get("team", {}).get("id", "")) == team_slug
                    or any(
                        (
                            alias in competitor.get("team", {}).get("displayName", "").casefold()
                            if len(alias) > 3
                            else alias == competitor.get("team", {}).get("abbreviation", "").casefold()
                        )
                        for alias in aliases
                    )
                    for competitor in competitors
                ):
                    continue
                scorecard = scorecard_from_event(
                    event, league, config["filter"], label
                )
                if scorecard:
                    dedup_key = (
                        league,
                        scorecard["date"],
                        scorecard["matchup"],
                    )
                    if dedup_key not in seen_espn_games:
                        seen_espn_games.add(dedup_key)
                        results.append(scorecard)

    results.extend(fetch_thesportsdb_rugby_scores(target_date))

    report_settings = {
        "Chattanooga Lookouts Results": ("Lookouts", "MiLB", "milb"),
    }
    report_pattern = re.compile(
        r"\b(?:\d{1,2}\s*[-–]\s*\d{1,2}|beat|beats|defeat|defeated|win|wins|won|draw|score|final)\b",
        re.IGNORECASE,
    )
    for item in sports_items or []:
        settings = report_settings.get(item.get("group"))
        published_day = item.get("published_date")
        if (
            not settings
            or not published_day
            or not window_start <= date.fromisoformat(published_day) <= window_end
            or not report_pattern.search(f"{item['title']} {item.get('summary', '')}")
        ):
            continue
        label, league, sport_filter = settings
        results.append(
            {
                "label": label,
                "league": league,
                "sport_filter": sport_filter,
                "matchup": item["title"],
                "date": item["published"] or published_day,
                "url": item["link"],
                "source": item["source"],
                "card_available": False,
            }
        )
    return results


def _within_issue_window(item: dict, target_date: str) -> bool:
    published = item.get("published_date", "")
    if not published:
        return False
    start_date, end_date = score_window(target_date)
    published_day = date.fromisoformat(published)
    return start_date <= published_day <= end_date


def _fetch_sports_items(target_date: str) -> list[dict]:
    items = []
    for source_name, bias, url in SPORTS_SECTION["feeds"]:
        items.extend(
            fetch_feed_entries(
                source_name,
                bias,
                url,
                group=source_name,
                use_entry_source=True,
            )
        )

    for group, team, url in SPORTS_SECTION["injury_feeds"]:
        reports = fetch_feed_entries(group, "S", url, group=group, use_entry_source=True)
        for item in reports:
            if not _within_issue_window(item, target_date):
                continue
            if not INJURY_SIGNALS.search(f"{item['title']} {item.get('summary', '')}"):
                continue
            item["team"] = team
            items.append(item)
    return items


def _select_digest_items(items: list[dict]) -> list[dict]:
    grouped = {}
    seen_links = set()
    prioritized_items = sorted(
        items,
        key=lambda item: not str(item.get("group", "")).startswith("Injury Watch:"),
    )
    for item in prioritized_items:
        group = item.get("group") or item.get("source") or "Sports"
        if group in SCORE_REPORT_GROUPS:
            continue
        if (
            not group.startswith("Injury Watch:")
            and SCORE_RECAP_SIGNALS.search(item.get("title", ""))
        ):
            continue
        if item.get("link") in seen_links:
            continue
        seen_links.add(item.get("link"))
        grouped.setdefault(group, [])
        grouped[group].append(item)

    prioritized_groups = sorted(
        grouped,
        key=lambda group: (not group.startswith("Injury Watch:"), group.casefold()),
    )
    selected = []
    for group in prioritized_groups:
        if grouped[group]:
            selected.append(grouped[group][0])
    for group in prioritized_groups:
        if len(selected) >= 28:
            break
        if len(grouped[group]) > 1:
            selected.append(grouped[group][1])
    return selected[:28]


def synthesize_sports_digest(
    items: list[dict],
    client: genai.Client | None,
    last_call_ts: float,
    model: str,
    min_seconds_between_calls: float,
) -> tuple[dict, float]:
    selected = _select_digest_items(items)
    if not selected:
        return {
            "headline": "Your Sports Desk",
            "deck": "Team and player developments from the issue week.",
            "paragraphs": ["No team or player news sources were available for this issue."],
            "body_sections": [
                {
                    "heading": "Coverage",
                    "subheading": "",
                    "paragraphs": ["No team or player news sources were available for this issue."],
                }
            ],
        }, last_call_ts

    source_blocks = []
    for item in selected:
        article_text = scrape_article_text(item["link"], max_chars=4500)
        item["article_text"] = article_text or item.get("summary") or "No article summary supplied."
        source_blocks.append(
            f"TEAM / TOPIC: {item.get('team') or item.get('group')}\n"
            f"HEADLINE: {item['title']}\n"
            f"OUTLET: {item['source']}\n"
            f"DATE: {item.get('published_date') or item.get('published') or 'not supplied'}\n"
            f"REPORT: {item['article_text']}\n"
            f"URL: {item['link']}"
        )
    source_text = "\n\n".join(source_blocks)

    story = None
    if client:
        try:
            elapsed = time.time() - last_call_ts
            if last_call_ts and elapsed < min_seconds_between_calls:
                time.sleep(min_seconds_between_calls - elapsed)
            response = client.models.generate_content(
                model=model,
                contents=(
                    "ROLE: Imagine you are a professional sports journalist with 15 years of beat experience covering the NBA, NFL, "
                    "college football, NHL, international and club rugby, global soccer, and minor league baseball for a flagship print broadsheet.\n"
                    "AUDIENCE: A dedicated follower of the New York Knicks (NBA); Buffalo Bills, Minnesota Vikings, and Seattle Seahawks (NFL); "
                    "Buffalo Bulls, Chattanooga Mocs, Penn State, Syracuse, and Texas Longhorns (college football); "
                    "Buffalo Sabres, Nashville Predators, and Anaheim Ducks (NHL); Manchester City (Premier League), "
                    "Inter Milan and Fiorentina (Serie A), Bayern Munich (Bundesliga), and Nashville SC (MLS); "
                    "New Zealand All Blacks, South Africa Springboks, Italy, and Super Rugby Pacific (rugby); "
                    "and the Chattanooga Lookouts (MiLB).\n\n"
                    "EDITORIAL CONSTRAINTS:\n"
                    "1. STRICT SOURCE GROUNDING: Use ONLY information, figures, timelines, and quotes found in the provided sources. "
                    "Do NOT use outside internet knowledge or add any uncited facts.\n"
                    "2. NAMED PLAYERS & SPECIFICS: Whenever the source articles identify specific players, coaches, executives, "
                    "statistics, or transaction/injury details, explicitly name those players and their specific roles or updates "
                    "rather than using vague generalizations (never write 'a player' or 'a starter' when the source names them).\n"
                    "3. NO BOX-SCORE RECAPS: Recent Scores is rendered separately; never write game-score recaps or invent results.\n"
                    "4. HIGH-SIGNAL BEAT REPORTING: Focus on front-office transactions, coaching adjustments, contract moves, "
                    "league-wide policy/standings shifts, and confirmed injury/availability updates.\n"
                    "5. STRICT MEDICAL DISCIPLINE: Never infer diagnoses or return dates not stated in the sources, "
                    "and never claim a roster is injury-free simply because no injury report appears.\n"
                    "6. INLINE OUTLET CITATION: Cite the reporting outlet inline for every claim, quote, or timeline.\n"
                    "7. STRUCTURED ARCHITECTURE: Organize the column into 4 to 6 thematic sections with sharp `heading` titles "
                    "and clarifying `subheading` lines. Write 2 to 3 crisp, fact-dense paragraphs per section "
                    "(4–5 sentences each) with zero filler.\n\n"
                    f"SOURCES:\n{source_text}"
                ),
                config=types.GenerateContentConfig(
                    thinking_config=types.ThinkingConfig(
                        thinking_level=GEMINI_THINKING_LEVEL
                    ),
                    response_mime_type="application/json",
                    response_schema=SportsDigest,
                ),
            )
            story = json.loads(response.text)
            last_call_ts = time.time()
        except Exception as exc:
            print(f"    [!] Sports digest generation failed: {exc}")

    if not story:
        story = {
            "headline": "Your Teams: Key Stories",
            "deck": "The latest reported team and player developments from the issue week.",
            "body_sections": [],
        }

    raw_sections = story.get("body_sections") or []
    body_sections = []
    paragraphs = []
    for section in raw_sections:
        sec_paras = [p.strip() for p in (section.get("paragraphs") or []) if p and p.strip()]
        if not sec_paras and section.get("paragraph"):
            sec_paras = [section["paragraph"].strip()]
        if not sec_paras:
            continue
        body_sections.append(
            {
                "heading": (section.get("heading") or "").strip(),
                "subheading": (section.get("subheading") or "").strip(),
                "paragraphs": sec_paras,
            }
        )
        paragraphs.extend(sec_paras)

    if not body_sections:
        for item in selected[:4]:
            text = (item.get("summary") or item.get("article_text") or "").strip()
            body_sections.append(
                {
                    "heading": item.get("team") or item.get("group") or "League Dispatch",
                    "subheading": item["title"],
                    "paragraphs": [f"{text} ({item['source']})"],
                }
            )
            paragraphs.append(f"{text} ({item['source']})")

    story["body_sections"] = body_sections
    story["paragraphs"] = paragraphs

    citations = []
    for index, item in enumerate(selected, start=1):
        citations.append(
            {
                "num": index,
                "title": item["title"],
                "url": item["link"],
                "source": item["source"],
                "domain": item.get("domain")
                or urlparse(item["link"]).netloc.replace("www.", ""),
                "bias": "S",
                "bias_label": "Sports Desk",
                "published": item.get("published") or item.get("published_date") or "Recently",
                "full_text_scraped": False,
            }
        )
    return {
        **story,
        "citations": citations,
        "image": next((item.get("image") for item in selected if item.get("image")), None),
        "source_count": len(citations),
    }, last_call_ts


def build_sports_section(
    target_date: str,
    client: genai.Client | None,
    last_call_ts: float,
    model: str = GEMINI_SYNTHESIS_MODEL,
    min_seconds_between_calls: float = MIN_SECONDS_BETWEEN_CALLS,
) -> tuple[dict, float]:
    items = _fetch_sports_items(target_date)
    rank_items_by_feedback(items, "sports")
    digest, last_call_ts = synthesize_sports_digest(
        items, client, last_call_ts, model, min_seconds_between_calls
    )
    story = {
        "id": "sports-1",
        "role": "lead",
        "headline": digest["headline"],
        "deck": digest["deck"],
        "paragraphs": digest["paragraphs"],
        "body_sections": digest["body_sections"],
        "left_framing": "",
        "right_framing": "",
        "image": digest.get("image"),
        "citations": digest.get("citations", []),
        "bias_stats": {"total_sources": digest.get("source_count", 0)},
    }
    return (
        {
            "id": SPORTS_SECTION["id"],
            "title": SPORTS_SECTION["title"],
            "kicker": SPORTS_SECTION["kicker"],
            "show_bias": SPORTS_SECTION["show_bias"],
            "stories": [story],
            "scores": fetch_recent_scores(target_date, items),
            "score_window": {
                "start": score_window(target_date)[0].isoformat(),
                "end": score_window(target_date)[1].isoformat(),
            },
            "sports_desk_version": SPORTS_DESK_VERSION,
        },
        last_call_ts,
    )


def refresh_edition_sports_section(edition: dict, target_date: str) -> dict:
    client = create_genai_client()
    sports_section, _ = build_sports_section(
        target_date,
        client=client,
        last_call_ts=0,
        model=GEMINI_SYNTHESIS_MODEL,
    )
    sections = edition.setdefault("sections", [])
    for index, section in enumerate(sections):
        if section.get("id") == "sports":
            sections[index] = sports_section
            break
    else:
        sections.append(sports_section)
    return edition