import json
import re
from datetime import datetime
from urllib.parse import quote, urlparse

import feedparser
import requests
from bs4 import BeautifulSoup
import trafilatura

HEADERS = {"User-Agent": "DailyBroadsheet/2.0 (+local-homelab-reader)"}

STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for", "of",
    "with", "by", "from", "as", "is", "are", "was", "were", "be", "been", "has",
    "have", "had", "will", "would", "could", "should", "may", "might", "that",
    "this", "it", "its", "after", "over", "new", "says", "say", "report", "news",
    "how", "why", "what", "when", "where", "who", "into", "out", "up", "down",
}


def clean_html(raw_html: str, max_chars: int = 500) -> str:
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    text = " ".join(soup.get_text(" ", strip=True).split())
    if len(text) <= max_chars:
        return text
    return text[:max_chars].rsplit(" ", 1)[0] + "…"


def tokenize(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9]{3,}", title.lower())
    return {word for word in words if word not in STOPWORDS}


def extract_image(entry) -> str | None:
    for key in ("media_content", "media_thumbnail"):
        media = entry.get(key)
        if isinstance(media, list) and media:
            url = media[0].get("url")
            if url and url.startswith("http"):
                return url

    for enclosure in entry.get("enclosures", []):
        if enclosure.get("type", "").startswith("image/") and enclosure.get("href"):
            return enclosure["href"]

    html_blob = ""
    if entry.get("content"):
        html_blob = entry["content"][0].get("value", "")
    elif entry.get("summary"):
        html_blob = entry["summary"]

    if html_blob:
        soup = BeautifulSoup(html_blob, "html.parser")
        image = soup.find("img")
        if image and image.get("src", "").startswith("http"):
            if image.get("width") not in ("1", "0"):
                return image["src"]
    return None


def fetch_feed_entries(
    source_name: str,
    bias: str,
    url: str,
    *,
    group: str | None = None,
    use_entry_source: bool = False,
) -> list[dict]:
    try:
        response = requests.get(url, headers=HEADERS, timeout=10)
        parsed = feedparser.parse(response.content)
    except Exception as exc:
        print(f"    [!] Feed failed ({source_name}): {exc}")
        return []

    items = []
    for entry in parsed.entries[:10]:
        title = clean_html(entry.get("title", ""), max_chars=200)
        link = entry.get("link", "")
        if not title or not link:
            continue

        raw_description = ""
        if entry.get("content"):
            raw_description = entry["content"][0].get("value", "")
        elif entry.get("summary"):
            raw_description = entry["summary"]

        published_struct = entry.get("published_parsed") or entry.get("updated_parsed")
        published_date = (
            datetime(*published_struct[:6]).date().isoformat()
            if published_struct
            else ""
        )
        entry_source = entry.get("source", {}).get("title", "") if use_entry_source else ""
        items.append(
            {
                "title": title,
                "link": link,
                "source": entry_source or source_name,
                "bias": bias,
                "group": group,
                "domain": urlparse(link).netloc.replace("www.", ""),
                "summary": clean_html(raw_description, max_chars=450),
                "image": extract_image(entry),
                "published": entry.get("published", ""),
                "published_date": published_date,
                "tokens": tokenize(title),
            }
        )
    return items


_GOOGLE_NEWS_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
}


def resolve_google_news_url(url: str, timeout: int = 8) -> str:
    """Resolves a news.google.com RSS article link to the underlying publisher URL."""
    if not url:
        return url
    host = urlparse(url).netloc.casefold()
    if not host.endswith("news.google.com"):
        return url

    path_parts = [part for part in urlparse(url).path.split("/") if part]
    if not path_parts:
        return url
    article_id = path_parts[-1]

    try:
        page_resp = requests.get(
            f"https://news.google.com/articles/{article_id}",
            headers=_GOOGLE_NEWS_HEADERS,
            timeout=timeout,
        )
        page_resp.raise_for_status()
        redirected_host = urlparse(page_resp.url).netloc.casefold()
        if redirected_host and not redirected_host.endswith(("news.google.com", "google.com")):
            return page_resp.url

        soup = BeautifulSoup(page_resp.text, "html.parser")
        node = soup.select_one("[data-n-a-sg][data-n-a-ts]") or soup.select_one("c-wiz > div")
        signature = node.get("data-n-a-sg") if node else None
        timestamp = node.get("data-n-a-ts") if node else None
        if not signature or not timestamp:
            return url

        rpc_inner = json.dumps(
            [
                "garturlreq",
                [
                    ["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None, None, None, 0, 1],
                    "X",
                    "X",
                    1,
                    [1, 1, 1],
                    1,
                    1,
                    None,
                    0,
                    0,
                    None,
                    0,
                ],
                article_id,
                int(timestamp) if str(timestamp).isdigit() else timestamp,
                signature,
            ],
            separators=(",", ":"),
        )
        req_payload = f"f.req={quote(json.dumps([[['Fbv4je', rpc_inner]]], separators=(',', ':')))}"
        rpc_resp = requests.post(
            "https://news.google.com/_/DotsSplashUi/data/batchexecute?rpcids=Fbv4je",
            headers={
                **_GOOGLE_NEWS_HEADERS,
                "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            },
            data=req_payload,
            timeout=timeout,
        )
        rpc_resp.raise_for_status()

        for line in rpc_resp.text.splitlines():
            line = line.strip()
            if not line.startswith("["):
                continue
            outer = json.loads(line)
            if (
                isinstance(outer, list)
                and outer
                and isinstance(outer[0], list)
                and len(outer[0]) > 2
                and outer[0][2]
            ):
                resolved = json.loads(outer[0][2])
                if isinstance(resolved, list) and len(resolved) > 1 and str(resolved[1]).startswith(("http://", "https://")):
                    return resolved[1]
    except Exception:
        return url
    return url


def scrape_article_text(url: str, max_chars: int = 2600) -> str:
    target_url = resolve_google_news_url(url)
    try:
        response = requests.get(target_url, headers=HEADERS, timeout=8)
        response.raise_for_status()
    except requests.RequestException:
        return ""
    text = trafilatura.extract(
        response.text,
        include_comments=False,
        include_tables=False,
        no_fallback=False,
    )
    return text[:max_chars] if text else ""
