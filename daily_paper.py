import json
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable
from urllib.parse import urljoin, urlparse

import requests
import trafilatura
from bs4 import BeautifulSoup
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from feed_sources import HEADERS, fetch_feed_entries, resolve_google_news_url
from feedback_store import (
    feedback_rating,
    load_feedback,
    rank_clusters_by_feedback,
    record_feedback,
)
from settings import (
    GEMINI_FAST_MODEL,
    GEMINI_FREE_MODEL_POOL,
    GEMINI_SYNTHESIS_MODEL,
    GEMINI_THINKING_LEVEL,
    MIN_SECONDS_BETWEEN_CALLS,
    create_genai_client,
)
from sports_desk import (
    SPORTS_SECTION,
    build_sports_section,
    fetch_recent_scores,
    format_score,
    refresh_edition_sports_section,
    score_window,
    scorecard_from_event,
)
from weather import LOCATION_NAME, fetch_daily_forecast

EDITIONS_DIR = Path(__file__).parent / "editions"
EDITIONS_DIR.mkdir(exist_ok=True)

# Bias tags:
#   L = Left-leaning | C = Center / Wire | R = Right-leaning | I = Institutional / Trade
SECTIONS = [
    {
        "id": "national",
        "title": "National & Politics",
        "kicker": "THE CAPITOL, COURTS & POLICY",
        "show_bias": True,
        "specialist_beat": "U.S. federal policy, constitutional law, Congress, and national governance",
        "feeds": [
            ("NPR Politics", "L", "https://feeds.npr.org/1014/rss.xml"),
            ("New York Times Politics", "L", "https://rss.nytimes.com/services/xml/rss/nyt/Politics.xml"),
            ("The Guardian US Politics", "L", "https://www.theguardian.com/us-news/us-politics/rss"),
            ("CNN Politics", "L", "https://news.google.com/rss/search?q=site%3Acnn.com%2Fpolitics+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
            ("PBS NewsHour", "C", "https://www.pbs.org/newshour/feeds/rss/politics"),
            ("Associated Press Politics", "C", "https://news.google.com/rss/search?q=site%3Aapnews.com+politics+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
            ("Politico", "C", "https://www.politico.com/rss/politicopicks.xml"),
            ("Axios Politics", "C", "https://www.axios.com/feeds/politics.xml"),
            ("Reuters US Politics", "C", "https://news.google.com/rss/search?q=site%3Areuters.com+US+politics+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
            ("The Hill", "C", "https://thehill.com/feed/"),
            ("Fox News Politics", "R", "https://moxie.foxnews.com/google-publisher/politics.xml"),
            ("National Review", "R", "https://www.nationalreview.com/feed/"),
            ("Washington Examiner", "R", "https://www.washingtonexaminer.com/feed"),
            ("Daily Wire Politics", "R", "https://www.dailywire.com/feeds/rss.xml"),
            ("WSJ Politics", "R", "https://feeds.a.dj.com/rss/RSSOpinion.xml"),
        ],
    },
    {
        "id": "world",
        "title": "World Dispatch",
        "kicker": "FOREIGN AFFAIRS & GEOPOLITICS",
        "show_bias": True,
        "specialist_beat": "international diplomacy, global security, trade, and foreign affairs",
        "feeds": [
            ("BBC World", "C", "https://feeds.bbci.co.uk/news/world/rss.xml"),
            ("The Guardian World", "L", "https://www.theguardian.com/world/rss"),
            ("NPR World", "L", "https://feeds.npr.org/1004/rss.xml"),
            ("Reuters World", "C", "https://news.google.com/rss/search?q=when:24h+allinurl:reuters.com+world&hl=en-US&gl=US&ceid=US:en"),
            ("Fox News World", "R", "https://moxie.foxnews.com/google-publisher/world.xml"),
            ("The Telegraph World", "R", "https://www.telegraph.co.uk/world-news/rss.xml"),
        ],
    },
    {
        "id": "civic",
        "title": "Civic, Rail & Urban Design",
        "kicker": "METROPOLIS, TRANSIT & INFRASTRUCTURE",
        "show_bias": True,
        "specialist_beat": "U.S. public transit systems, passenger rail, urban infrastructure, and municipal planning",
        "feeds": [
            ("Streetsblog USA", "L", "https://usa.streetsblog.org/feed/"),
            ("The Overhead Wire", "C", "https://theoverheadwire.com/feed/"),
            ("Planetizen", "C", "https://www.planetizen.com/feed"),
            ("Mass Transit Mag", "C", "https://www.masstransitmag.com/rss"),
            ("US Transit & Rail News", "C", "https://news.google.com/rss/search?q=(Amtrak+OR+%22public+transit%22+OR+%22light+rail%22+OR+subway+OR+%22commuter+rail%22+OR+%22bus+rapid+transit%22)+US+when%3A7d&hl=en-US&gl=US&ceid=US:en"),
            ("Reason Urban Policy", "R", "https://reason.com/tag/urban-policy/feed/"),
        ],
    },
    {
        "id": "science",
        "title": "Science, Space & Natural World",
        "kicker": "COSMOS, OCEANS & AVIAN LIFE",
        "show_bias": False,
        "specialist_beat": "scientific research, astrophysics, spaceflight, ecology, and wildlife biology",
        "feeds": [
            ("Quanta Magazine", "I", "https://api.quantamagazine.org/feed/"),
            ("NASA Breaking News", "I", "https://www.nasa.gov/rss/dyn/breaking_news.rss"),
            ("Audubon News", "I", "https://www.audubon.org/rss.xml"),
            ("Ars Technica Science", "I", "https://feeds.arstechnica.com/arstechnica/science"),
            ("Nature News", "I", "https://www.nature.com/nature.rss"),
        ],
    },
    {
        "id": "mobility",
        "title": "Tech, EVs & Mobility",
        "kicker": "AUTOMOTIVE, ELECTRIFICATION & ENGINEERING",
        "show_bias": True,
        "specialist_beat": "electric vehicles, battery engineering, automotive manufacturing, and emerging technology",
        "feeds": [
            ("Top Gear", "C", "https://www.topgear.com/feeds/all"),
            ("InsideEVs", "C", "https://insideevs.com/rss/news/all/"),
            ("Ars Technica", "C", "https://feeds.arstechnica.com/arstechnica/index"),
            ("The Verge Tech", "L", "https://www.theverge.com/tech/rss/index.xml"),
            ("TechCrunch", "C", "https://techcrunch.com/feed/"),
            ("Wired", "L", "https://www.wired.com/feed/rss"),
            ("Engadget", "C", "https://www.engadget.com/rss.xml"),
            ("MIT Technology Review", "I", "https://www.technologyreview.com/feed/"),
            ("IEEE Spectrum", "C", "https://spectrum.ieee.org/feeds/feed.rss"),
        ],
    },
    {
        "id": "culture",
        "title": "Fashion & Fine Art",
        "kicker": "DESIGN, EXHIBITIONS & RUNWAY",
        "show_bias": False,
        "specialist_beat": "contemporary art, museum exhibitions, architecture, industrial design, and fashion",
        "feeds": [
            ("ARTnews", "I", "https://www.artnews.com/feed/"),
            ("The Art Newspaper", "I", "https://www.theartnewspaper.com/rss.xml"),
            ("Dezeen Design", "I", "https://www.dezeen.com/feed/"),
            ("Vogue Fashion", "I", "https://www.vogue.com/feed/rss"),
            ("Hyperallergic", "I", "https://hyperallergic.com/feed/"),
        ],
    },
    {
        "id": "music",
        "title": "Music",
        "kicker": "MUSIC NEWS & THIS WEEK'S US ALBUM RELEASES",
        "show_bias": False,
        "filter_mainstream": True,
        "weekly_albums": True,
        "specialist_beat": "recorded music, album releases, artists, and the music industry",
        "feeds": [
            ("Billboard Music", "I", "https://www.billboard.com/c/music/music-news/feed/"),
            ("Variety Music", "I", "https://variety.com/v/music/feed/"),
            ("Consequence News", "I", "https://consequence.net/feed/"),
            ("Rolling Stone Music", "I", "https://www.rollingstone.com/music/feed/"),
        ],
    },
    {
        "id": "pop-culture",
        "title": "Pop Culture",
        "kicker": "FILM, TELEVISION & VIDEO GAMES",
        "show_bias": False,
        "specialist_beat": "cinema, television production, interactive entertainment, and video game design",
        "feeds": [
            ("Variety Film", "I", "https://variety.com/v/film/feed/"),
            ("Deadline Movies", "I", "https://deadline.com/category/film/feed/"),
            ("The Hollywood Reporter Movies", "I", "https://www.hollywoodreporter.com/c/movies/feed/"),
            ("IndieWire", "I", "https://www.indiewire.com/c/film/news/feed/"),
            ("IGN News", "I", "https://feeds.feedburner.com/ign/all"),
            ("Polygon", "I", "https://www.polygon.com/rss/index.xml"),
            ("GameSpot", "I", "https://www.gamespot.com/feeds/news/"),
            ("Eurogamer", "I", "https://www.eurogamer.net/feed"),
        ],
    },
    {
        "id": "local",
        "title": "Local News",
        "kicker": "SAN BERNARDINO • CHAUTAUQUA • CHATTANOOGA",
        "show_bias": False,
        "specialist_beat": "regional civic governance, local economies, infrastructure, and community affairs",
        "feed_groups": [
            (
                "San Bernardino County",
                "https://news.google.com/rss/search?q=San+Bernardino+County+California+news+when%3A7d&hl=en-US&gl=US&ceid=US:en",
            ),
            (
                "Chautauqua County",
                "https://news.google.com/rss/search?q=Chautauqua+County+New+York+news+when%3A7d&hl=en-US&gl=US&ceid=US:en",
            ),
            (
                "Chattanooga",
                "https://news.google.com/rss/search?q=Chattanooga+Tennessee+news+when%3A7d&hl=en-US&gl=US&ceid=US:en",
            ),
        ],
    },
    SPORTS_SECTION,
    {
        "id": "devotional",
        "title": "Morning Devotional & Reflection",
        "kicker": "SCRIPTURE, THEOLOGY & REFLECTION",
        "show_bias": False,
        "specialist_beat": "Christian theology, biblical exposition, church history, and spiritual formation",
        "feeds": [
            ("Our Daily Bread", "I", "https://odb.org/feed/"),
            ("Desiring God", "I", "https://www.desiringgod.org/feed"),
            ("Christianity Today", "I", "https://www.christianitytoday.com/feed/"),
        ],
    },
]

MAINSTREAM_SIGNALS = re.compile(
    r"\b(album|single|announce|release|tour|grammy|billboard|deluxe|lp|ep|"
    r"interscope|republic|columbia|atlantic|capitol|rca|def jam|warner|universal|sony)\b",
    re.IGNORECASE,
)

US_TRANSIT_SIGNALS = re.compile(
    r"\b(amtrak|public transit|mass transit|light rail|commuter rail|subway|metro|"
    r"bus rapid transit|brt|fta|federal transit|dot|mta|bart|wmata|mbta|septa|"
    r"la metro|caltrain|sound transit|rtd|marta|cta|nj transit|high-speed rail|brightline)\b",
    re.IGNORECASE,
)

MAJOR_US_LABELS = re.compile(
    r"\b(interscope|republic|columbia|atlantic|capitol|rca|def jam|warner|universal|"
    r"sony|epic|elektra|island|geffen|virgin|polydor|verve|blue note|nonesuch|"
    r"sub pop|merge|matador|domino|4ad|rhino|concord|fantasy|epitaph|fueled by ramen|"
    r"big machine|nashville|broken bow|roc nation|quality control|pgLang|cactus jack|"
    r"ovo|aftermath|shady|top dawg|dreamville|motown|arista|bmg)\b",
    re.IGNORECASE,
)

LOW_RES_IMAGE_PATTERNS = re.compile(
    r"(?:=s\d{2,3}(?:-|$)|[?&](?:w|width|h|height)=(?:[1-9]\d|[1-3]\d\d)(?:&|$)|"
    r"-\d{2,3}x\d{2,3}\.(?:jpg|jpeg|png|webp)|/thumb/|/thumbnail/|/avatar/|/icon/|logo|placeholder|default-image)",
    re.IGNORECASE,
)

GOOGLE_NEWS_LOGO_PATTERNS = re.compile(
    r"(?:J6_coFbogxhRI9iM864NL_liGXvsQp2AupsKei7z0cNNfDvGUmWUy20nuUhkREQyrpY4bEeIBuc|"
    r"(?:^|//)(?:news|www)\.google\.com/|"
    r"(?:^|//)ssl\.gstatic\.com/gnews/)",
    re.IGNORECASE,
)

VIDEO_GAME_SOURCES = {"IGN News", "Polygon", "GameSpot", "Eurogamer"}
VIDEO_GAME_SIGNALS = re.compile(
    r"\b(video game|games?|gaming|gamer|playstation|ps4|ps5|xbox|nintendo|switch|"
    r"steam|pc gaming|rpg|fps|mmorpg|dlc|expansion|patch|esports|gameplay|console|"
    r"developer|capcom|ubisoft|bethesda|rockstar|fromsoftware|valve|epic games|"
    r"game pass|square enix|bandai namco|sega|ea|activision|blizzard|sony interactive)\b",
    re.IGNORECASE,
)


class ArticleBodySection(BaseModel):
    heading: str = Field(
        description="Informative, broadsheet-style section heading naming the specific angle, mechanism, or development."
    )
    subheading: str = Field(
        default="",
        description="Optional clarifying deck line beneath the heading; leave empty if not needed.",
    )
    paragraphs: list[str] = Field(
        description="2 to 3 detailed, fact-dense paragraphs (4 to 5 sentences each) developing this section with named sources, figures, direct quotes, and concrete context drawn strictly from the provided articles."
    )


class SynthesizedArticle(BaseModel):
    headline: str = Field(description="Crisp, authoritative broadsheet newspaper headline.")
    deck: str = Field(description="Two-sentence standfirst summarizing the core news hook, key figures, and why it matters.")
    body_sections: list[ArticleBodySection] = Field(
        description="4 to 5 structured thematic sections covering the full depth and reporting of the source articles."
    )
    left_framing: str = Field(
        description="2 sentences analyzing what Left-leaning outlets emphasize, cite, or omit—or 'No Left-leaning sources in this cluster.' if none."
    )
    right_framing: str = Field(
        description="2 sentences analyzing what Right-leaning outlets emphasize, cite, or omit—or 'No Right-leaning sources in this cluster.' if none."
    )


def issue_week(target_date: str) -> tuple[date, date]:
    issue_day = date.fromisoformat(target_date)
    week_start = issue_day - timedelta(days=issue_day.weekday())
    return week_start, week_start + timedelta(days=6)


def refresh_edition_scores(edition: dict, target_date: str) -> dict:
    refresh_edition_sports_section(edition, target_date)
    edition["weather"] = fetch_daily_forecast(target_date)
    edition["weather_date"] = target_date
    return edition


def fetch_weekly_albums(target_date: str) -> list[dict]:
    """Fetches the top 5 major US official album releases for the issue week from MusicBrainz."""
    week_start, week_end = issue_week(target_date)
    query = (
        "country:US AND status:official AND primarytype:album AND "
        f"date:[{week_start.isoformat()} TO {week_end.isoformat()}]"
    )
    candidates = []
    seen = set()

    try:
        for page in range(3):
            response = requests.get(
                "https://musicbrainz.org/ws/2/release",
                params={
                    "query": query,
                    "fmt": "json",
                    "limit": 100,
                    "offset": page * 100,
                },
                headers=HEADERS,
                timeout=15,
            )
            response.raise_for_status()
            payload = response.json()
            releases = payload.get("releases", [])

            for rel in releases:
                release_date = rel.get("date", "")
                try:
                    exact_date = date.fromisoformat(release_date)
                except (TypeError, ValueError):
                    continue
                if not week_start <= exact_date <= week_end:
                    continue

                rg = rel.get("release-group") or {}
                secondary_types = {t.casefold() for t in rg.get("secondary-types", [])}
                if secondary_types & {
                    "compilation",
                    "live",
                    "remix",
                    "dj-mix",
                    "mixtape/street",
                    "bootleg",
                    "interview",
                    "audiobook",
                }:
                    continue

                artist = "".join(
                    part
                    if isinstance(part, str)
                    else (part.get("name") or part.get("artist", {}).get("name", "")) + part.get("joinphrase", "")
                    for part in rel.get("artist-credit", [])
                ).strip()
                title = (rg.get("title") or rel.get("title") or "").strip()
                if not artist or not title or artist.casefold() in {"various artists", "[unknown]"}:
                    continue

                key = (artist.casefold(), title.casefold())
                if key in seen:
                    continue
                seen.add(key)

                label_names = " ".join(
                    (li.get("label") or {}).get("name", "")
                    for li in rel.get("label-info", [])
                )
                has_barcode = bool(rel.get("barcode"))
                is_major_label = bool(MAJOR_US_LABELS.search(label_names))
                track_count = int(rel.get("track-count") or 0)

                prominence = (
                    (100 if is_major_label else 0)
                    + (30 if has_barcode else 0)
                    + (15 if track_count >= 7 else 0)
                    + int(rel.get("score", 0))
                )
                rg_id = rg.get("id") or rel.get("id")
                candidates.append(
                    (
                        prominence,
                        {
                            "title": title,
                            "artist": artist,
                            "release_date": release_date,
                            "url": f"https://musicbrainz.org/release-group/{rg_id}",
                        },
                    )
                )

            if not releases or (page + 1) * 100 >= payload.get("count", 0):
                break
            time.sleep(1.1)
    except (requests.RequestException, ValueError, TypeError) as exc:
        print(f"    [!] Weekly US album lookup failed: {exc}")

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in candidates[:5]]


def cluster_stories(items: list[dict]) -> list[list[dict]]:
    """Groups articles covering the same story across different outlets."""
    clusters: list[list[dict]] = []
    for item in items:
        if not item["tokens"]:
            continue
        best_cluster = None
        best_score = 0.0

        for cluster in clusters:
            if any(existing["source"] == item["source"] for existing in cluster):
                continue
            ref_tokens = cluster[0]["tokens"]
            overlap = len(item["tokens"] & ref_tokens)
            union = len(item["tokens"] | ref_tokens)
            jaccard = overlap / union if union else 0.0
            if overlap >= 3 or jaccard >= 0.26:
                if jaccard > best_score:
                    best_score = jaccard
                    best_cluster = cluster

        if best_cluster is not None:
            best_cluster.append(item)
        else:
            clusters.append([item])

    clusters.sort(
        key=lambda c: (
            len(c),
            1 if any(a["image"] for a in c) else 0,
        ),
        reverse=True,
    )
    return clusters


def _is_usable_highres_image(url: str | None) -> bool:
    if not url or not url.startswith(("http://", "https://")):
        return False
    if url.lower().endswith((".svg", ".gif", ".ico")):
        return False
    if LOW_RES_IMAGE_PATTERNS.search(url) or GOOGLE_NEWS_LOGO_PATTERNS.search(url):
        return False
    return True


def _extract_og_image(html: str, base_url: str) -> str | None:
    if not html:
        return None
    base_host = urlparse(base_url).netloc.casefold()
    if base_host.endswith(("news.google.com", "google.com")):
        return None
    soup = BeautifulSoup(html, "html.parser")
    for attr_name, attr_val in [
        ("property", "og:image:secure_url"),
        ("property", "og:image"),
        ("name", "twitter:image:src"),
        ("name", "twitter:image"),
    ]:
        tag = soup.find("meta", attrs={attr_name: attr_val})
        if tag and tag.get("content"):
            candidate = urljoin(base_url, tag["content"].strip())
            if _is_usable_highres_image(candidate):
                return candidate
    return None


def scrape_article_and_image(url: str, max_chars: int = 14000) -> tuple[str, str | None]:
    """Extracts clean body text and a high-resolution OpenGraph/Twitter hero image."""
    target_url = resolve_google_news_url(url)
    if urlparse(target_url).netloc.casefold().endswith("news.google.com"):
        return "", None

    downloaded = None
    final_url = target_url
    try:
        resp = requests.get(target_url, headers=HEADERS, timeout=10)
        if resp.ok and resp.text:
            downloaded = resp.text
            final_url = resp.url or target_url
    except requests.RequestException:
        downloaded = None

    try:
        if not downloaded:
            downloaded = trafilatura.fetch_url(target_url)
        if not downloaded:
            return "", None
        og_image = _extract_og_image(downloaded, final_url)
        text = trafilatura.extract(
            downloaded,
            include_comments=False,
            include_tables=False,
            no_fallback=False,
        )
        return (text[:max_chars] if text else ""), og_image
    except Exception:
        return "", None


def compute_bias_stats(cluster: list[dict]) -> dict:
    counts = {"L": 0, "C": 0, "R": 0, "I": 0}
    for art in cluster:
        b = art.get("bias", "C")
        counts[b] = counts.get(b, 0) + 1

    political_total = counts["L"] + counts["C"] + counts["R"]
    if political_total > 0:
        left_pct = round((counts["L"] / political_total) * 100)
        center_pct = round((counts["C"] / political_total) * 100)
        right_pct = max(0, 100 - left_pct - center_pct)
    else:
        left_pct = center_pct = right_pct = 0

    return {
        "left": counts["L"],
        "center": counts["C"],
        "right": counts["R"],
        "institutional": counts["I"],
        "total_sources": len(cluster),
        "left_pct": left_pct,
        "center_pct": center_pct,
        "right_pct": right_pct,
    }


def _normalize_sections(raw_sections: list[dict]) -> tuple[list[dict], list[str]]:
    normalized = []
    flat_paragraphs = []
    for sec in raw_sections:
        paragraphs = [p.strip() for p in (sec.get("paragraphs") or []) if p and p.strip()]
        if not paragraphs and sec.get("paragraph"):
            paragraphs = [sec["paragraph"].strip()]
        if not paragraphs:
            continue
        normalized.append(
            {
                "heading": (sec.get("heading") or "").strip(),
                "subheading": (sec.get("subheading") or "").strip(),
                "paragraphs": paragraphs,
            }
        )
        flat_paragraphs.extend(paragraphs)
    return normalized, flat_paragraphs


def _pick_model_sequence(story_slot: int) -> list[str]:
    """Rotates across the free-tier Gemini model pool per story to maximize quality and avoid single-model limits."""
    pool = GEMINI_FREE_MODEL_POOL or [GEMINI_SYNTHESIS_MODEL, GEMINI_FAST_MODEL]
    start = story_slot % len(pool)
    rotated = pool[start:] + pool[:start]
    if GEMINI_FAST_MODEL not in rotated:
        rotated.append(GEMINI_FAST_MODEL)
    return rotated


def synthesize_cluster(
    cluster: list[dict],
    section_id: str,
    section_title: str,
    specialist_beat: str,
    is_lead: bool,
    show_bias: bool,
    client: genai.Client | None,
    last_call_ts: float,
    story_slot: int = 0,
) -> tuple[dict, float]:
    """Synthesizes both single-source and multi-source clusters into deep, specialist-written broadsheet reporting."""
    per_source_cap = 18000 if len(cluster) == 1 else 8500

    source_blocks = []
    citations = []
    rss_image = None
    og_hero_image = None

    for idx, art in enumerate(cluster[:7], start=1):
        if not rss_image and _is_usable_highres_image(art.get("image")):
            rss_image = art["image"]

        resolved_url = resolve_google_news_url(art["link"])
        full_body, scraped_og_image = scrape_article_and_image(resolved_url, max_chars=per_source_cap)
        if not og_hero_image and scraped_og_image:
            og_hero_image = scraped_og_image

        body_to_use = full_body if len(full_body) > 250 else art["summary"]
        bias_label = {"L": "Left-Leaning", "C": "Center/Wire", "R": "Right-Leaning"}.get(
            art["bias"], "Institutional"
        )

        source_blocks.append(
            f"SOURCE [{idx}]: {art['source']} ({bias_label})\n"
            f"ORIGINAL HEADLINE: {art['title']}\n"
            f"TEXT:\n{body_to_use}\n"
        )
        citations.append(
            {
                "num": idx,
                "source": art["source"],
                "bias": art["bias"],
                "bias_label": bias_label,
                "title": art["title"],
                "domain": urlparse(resolved_url).netloc.replace("www.", "") or art["domain"],
                "url": resolved_url,
                "published": art["published"] or "Today",
                "full_text_scraped": len(full_body) > 250,
            }
        )

    hero_image = og_hero_image or rss_image

    if client is None:
        sections = []
        for c, block in zip(citations[:4], source_blocks[:4]):
            excerpt = block.split("TEXT:\n", 1)[1].strip()
            paras = [p.strip() for p in re.split(r"\n\s*\n+", excerpt) if p.strip()][:3]
            sections.append(
                {
                    "heading": f"Reporting from {c['source']}",
                    "subheading": c["title"],
                    "paragraphs": paras or [c["title"]],
                }
            )
        body_sections, paragraphs = _normalize_sections(sections)
        return (
            {
                "headline": cluster[0]["title"],
                "deck": cluster[0]["summary"][:240],
                "paragraphs": paragraphs,
                "body_sections": body_sections,
                "left_framing": "Missing GEMINI_API_KEY in environment or .env file.",
                "right_framing": "Missing GEMINI_API_KEY in environment or .env file.",
                "image": hero_image,
                "citations": citations,
            },
            last_call_ts,
        )

    elapsed = time.time() - last_call_ts
    if elapsed < MIN_SECONDS_BETWEEN_CALLS:
        time.sleep(MIN_SECONDS_BETWEEN_CALLS - elapsed)

    civic_transit_directive = ""
    if section_id == "civic" and is_lead:
        civic_transit_directive = (
            "LEAD STORY FOCUS (CIVIC, RAIL & URBAN DESIGN): Focus this primary lead article mainly on "
            "U.S. public transit efforts, funding, operations, infrastructure upgrades, and measurable progress "
            "using the facts and developments reported in the provided sources.\n"
        )

    system_instruction = (
        f"ROLE: Imagine you are a professional journalist with 15 years of beat experience specializing in {specialist_beat}, "
        "writing a flagship feature dispatch for an elite print broadsheet (in the tradition of The New York Times, The Economist, and The Atlantic).\n"
        "CORE GROUNDING RULE: Use ONLY information, facts, statistics, timelines, and direct quotes found in the provided source articles. "
        "Do NOT use outside internet knowledge or add any external facts, background claims, or numbers that are not explicitly in the provided sources. "
        "Cite the exact reporting outlet inline for every claim, figure, and quote (e.g., 'according to Associated Press', 'Streetsblog USA reported').\n\n"
        f"{civic_transit_directive}"
        "DEPTH & STRUCTURE REQUIREMENTS (INCLUDING FOR 1- OR 2-SOURCE STORIES):\n"
        "1. COMPREHENSIVE COVERAGE: Even when only 1 or 2 source articles are provided, unpack every substantive detail, technical mechanism, "
        "stakeholder position, timeline, and direct quote present in the source text—never write a brief summary or skim over details.\n"
        "2. SUBSTANTIAL BROADSHEET LENGTH: Organize the article into 4 to 5 thematic sections, each with:\n"
        "   - `heading`: An informative, specific broadsheet subhead (never generic labels like 'Introduction', 'Overview', or 'Conclusion').\n"
        "   - `subheading`: A concise clarifying deck line beneath the heading.\n"
        "   - `paragraphs`: 2 to 3 substantive paragraphs per section (4 to 5 sentences each), rich with exact names, numbers, and sourced quotes.\n"
        "3. SPECTRUM & FRAMING: Where multiple ideological outlets appear, contrast their emphases in `left_framing` and `right_framing` using only what each outlet actually wrote."
    )

    prompt = (
        f"SECTION: {section_title}\n"
        f"STORY PLACEMENT: {'Primary Lead Feature' if is_lead else 'Secondary Feature'}\n"
        f"POLITICAL SPECTRUM TRACKING: {'Enabled' if show_bias else 'Not applicable (Institutional/Trade section)'}\n"
        f"SOURCE COUNT: {len(source_blocks)} outlet(s)\n\n"
        + "\n---\n".join(source_blocks)
    )

    model_sequence = _pick_model_sequence(story_slot)
    for attempt_idx, candidate_model in enumerate(model_sequence):
        try:
            last_call_ts = time.time()
            response = client.models.generate_content(
                model=candidate_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    thinking_config=types.ThinkingConfig(
                        thinking_level=GEMINI_THINKING_LEVEL
                    ),
                    response_mime_type="application/json",
                    response_schema=SynthesizedArticle,
                ),
            )
            parsed = json.loads(response.text)
            body_sections, paragraphs = _normalize_sections(parsed.get("body_sections", []))
            if not body_sections:
                raise ValueError("Empty body_sections returned")
            parsed["body_sections"] = body_sections
            parsed["paragraphs"] = paragraphs
            parsed["image"] = hero_image
            parsed["citations"] = citations
            parsed["model_used"] = candidate_model
            return parsed, last_call_ts
        except Exception as exc:
            err_text = str(exc)
            next_model = (
                model_sequence[attempt_idx + 1]
                if attempt_idx + 1 < len(model_sequence)
                else None
            )
            if next_model:
                print(
                    f"    [!] {candidate_model} unavailable/limited ({err_text[:90]}...); "
                    f"rotating to {next_model}..."
                )
                time.sleep(2.5)
                continue
            print(f"    [!] All free models paused on this story ({exc}).")

    body_sections, paragraphs = _normalize_sections(
        [
            {
                "heading": citation["source"],
                "subheading": "",
                "paragraphs": [f"Reported by {citation['source']}: {citation['title']}"],
            }
            for citation in citations[:4]
        ]
    )
    return (
        {
            "headline": cluster[0]["title"],
            "deck": cluster[0]["summary"][:220],
            "paragraphs": paragraphs,
            "body_sections": body_sections,
            "left_framing": "Unavailable due to temporary API rate limit.",
            "right_framing": "Unavailable due to temporary API rate limit.",
            "image": hero_image,
            "citations": citations,
        },
        last_call_ts,
    )


def _is_video_game_cluster(cluster: list[dict], *, require_signal: bool = False) -> bool:
    has_game_source = any(art.get("source") in VIDEO_GAME_SOURCES for art in cluster)
    has_game_signal = any(
        VIDEO_GAME_SIGNALS.search(f"{art.get('title', '')} {art.get('summary', '')}")
        for art in cluster
    )
    if require_signal:
        return has_game_source and has_game_signal
    return has_game_source or has_game_signal


def _select_pop_culture_clusters(clusters: list[dict], limit: int = 3) -> list[list[dict]]:
    """Selects Pop Culture clusters while guaranteeing one video-game story when available."""
    if len(clusters) <= 1:
        return clusters[:limit]

    game_pick = next((c for c in clusters if _is_video_game_cluster(c, require_signal=True)), None)
    if game_pick is None:
        game_pick = next((c for c in clusters if _is_video_game_cluster(c, require_signal=False)), None)
    if game_pick is None:
        return clusters[:limit]

    non_game = [c for c in clusters if c is not game_pick and not _is_video_game_cluster(c)]
    selected = non_game[: limit - 1] + [game_pick]
    if len(selected) < limit:
        for c in clusters:
            if c not in selected:
                selected.append(c)
                if len(selected) == limit:
                    break
    return selected[:limit]


def _report_progress(
    callback: Callable[[int, str, str], None] | None,
    percentage: int,
    status: str,
    message: str,
) -> None:
    if callback:
        callback(percentage, status, message)


def build_edition(
    target_date: str | None = None,
    progress_callback: Callable[[int, str, str], None] | None = None,
) -> Path:
    date_str = target_date or datetime.now().strftime("%Y-%m-%d")
    edition_path = EDITIONS_DIR / f"edition_{date_str}.json"

    client = create_genai_client()
    if not client:
        print("[!] GEMINI_API_KEY not found in environment or .env — running in raw multi-source fallback mode.")

    print(
        f"Typesetting Morning Edition for {date_str} "
        f"(free model rotation={GEMINI_FREE_MODEL_POOL})..."
    )
    _report_progress(progress_callback, 0, "Starting", f"Preparing the {date_str} edition.")
    compiled_sections = []
    last_call_ts = 0.0
    story_counter = 0

    section_count = len(SECTIONS)
    for section_index, sec in enumerate(SECTIONS):
        section_progress = 5 + int(section_index / max(section_count, 1) * 75)
        _report_progress(
            progress_callback,
            section_progress,
            f"Working on {sec['title']}",
            f"Loading sources and preparing the {sec['title']} section.",
        )
        print(f"\n=== Section: {sec['title']} ===")
        stories = []
        section_data = {}

        if sec["id"] == "sports":
            sports_model = _pick_model_sequence(story_counter)[0]
            story_counter += 1
            sports_section, last_call_ts = build_sports_section(
                date_str, client, last_call_ts, model=sports_model
            )
            compiled_sections.append(sports_section)
            _report_progress(
                progress_callback,
                5 + int((section_index + 1) / max(section_count, 1) * 75),
                f"Finished {sec['title']}",
                f"Completed the {sec['title']} section.",
            )
            continue

        if sec.get("feed_groups"):
            all_clusters = []
            for group, feed_url in sec["feed_groups"]:
                entries = fetch_feed_entries(
                    group,
                    "I",
                    feed_url,
                    group=group,
                    use_entry_source=True,
                )
                group_clusters = cluster_stories(entries)
                rank_clusters_by_feedback(group_clusters, sec["id"])
                if group_clusters:
                    all_clusters.append(group_clusters[0])
            top_clusters = all_clusters[:3]
        else:
            pool = []
            for source_name, bias, feed_url in sec["feeds"]:
                entries = fetch_feed_entries(source_name, bias, feed_url)
                if sec.get("filter_mainstream"):
                    entries = [
                        e for e in entries
                        if MAINSTREAM_SIGNALS.search(f"{e['title']} {e['summary']}")
                    ]
                pool.extend(entries)

            clusters = cluster_stories(pool)
            rank_clusters_by_feedback(clusters, sec["id"])

            if sec["id"] == "civic" and clusters:
                clusters.sort(
                    key=lambda c: (
                        1 if any(US_TRANSIT_SIGNALS.search(f"{a['title']} {a.get('summary', '')}") for a in c) else 0,
                        len(c),
                    ),
                    reverse=True,
                )

            if sec["id"] == "pop-culture":
                top_clusters = _select_pop_culture_clusters(clusters, limit=3)
            else:
                top_clusters = clusters[:3]

        for rank, cluster in enumerate(top_clusters):
            story_id = f"{sec['id']}-{rank + 1}"
            is_lead = rank == 0
            role = "lead" if is_lead else "secondary"
            bias_stats = compute_bias_stats(cluster)
            assigned_model = _pick_model_sequence(story_counter)[0]
            print(
                f"  [{role.upper()}] ({assigned_model}) {cluster[0]['title'][:60]}... "
                f"({bias_stats['total_sources']} sources: L={bias_stats['left']} C={bias_stats['center']} R={bias_stats['right']})"
            )

            synthesized, last_call_ts = synthesize_cluster(
                cluster=cluster,
                section_id=sec["id"],
                section_title=sec["title"],
                specialist_beat=sec.get("specialist_beat", sec["title"]),
                is_lead=is_lead,
                show_bias=sec["show_bias"],
                client=client,
                last_call_ts=last_call_ts,
                story_slot=story_counter,
            )
            story_counter += 1

            stories.append(
                {
                    "id": story_id,
                    "role": role,
                    "headline": synthesized["headline"],
                    "deck": synthesized["deck"],
                    "paragraphs": synthesized["paragraphs"],
                    "body_sections": synthesized.get("body_sections", []),
                    "left_framing": synthesized["left_framing"],
                    "right_framing": synthesized["right_framing"],
                    "image": synthesized["image"],
                    "bias_stats": bias_stats,
                    "citations": synthesized["citations"],
                    "model_used": synthesized.get("model_used", assigned_model),
                }
            )

        if sec.get("weekly_albums"):
            _report_progress(
                progress_callback,
                section_progress,
                "Finding this week's US albums",
                "Checking MusicBrainz for major US album releases in the issue week.",
            )
            section_data["albums"] = fetch_weekly_albums(date_str)
            _report_progress(
                progress_callback,
                section_progress,
                "US album lookup finished",
                f"Found {len(section_data['albums'])} major US album releases.",
            )

        compiled_sections.append({
            "id": sec["id"],
            "title": sec["title"],
            "kicker": sec["kicker"],
            "show_bias": sec["show_bias"],
            "stories": stories,
            **section_data,
        })
        _report_progress(
            progress_callback,
            5 + int((section_index + 1) / max(section_count, 1) * 75),
            f"Finished {sec['title']}",
            f"Completed the {sec['title']} section.",
        )

    _report_progress(progress_callback, 88, "Fetching weather", "Loading the issue-day forecast.")
    payload = {
        "date": date_str,
        "display_date": datetime.strptime(date_str, "%Y-%m-%d").strftime("%A, %B %d, %Y"),
        "location": LOCATION_NAME,
        "weather": fetch_daily_forecast(date_str),
        "weather_date": date_str,
        "model_used": (
            f"Free Rotation ({', '.join(GEMINI_FREE_MODEL_POOL[:3])}...)"
            if client
            else "Offline Multi-Source Fallback"
        ),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "sections": compiled_sections,
    }

    _report_progress(progress_callback, 96, "Saving edition", "Writing the completed issue to disk.")
    edition_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nDone! Edition saved to {edition_path}")
    _report_progress(progress_callback, 100, "Complete", "The edition is ready to read.")
    return edition_path


if __name__ == "__main__":
    build_edition()