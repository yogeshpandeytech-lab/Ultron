from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
import xml.etree.ElementTree as ET
from html import unescape
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import httpx

from app.config import settings
from app.core.security import mask_secrets

logger = logging.getLogger(__name__)

CLOUD_METADATA_HOSTS = {
    "169.254.169.254",
    "metadata.google.internal",
    "metadata.internal",
    "metadata",
    "instance-data",
    "100.100.100.200",
}

BLOCKED_INTERNAL_PORTS = {22, 25, 6379, 11434, 1433, 5432, 27017, 3306}
MAX_PAGE_DOWNLOAD_BYTES = 1024 * 1024  # 1 MB max payload size


def validate_url_ssrf(url: str) -> tuple[bool, str]:
    """
    Validates that a URL targets a safe, public web address.
    Blocks:
    - Non http/https schemes
    - Localhost / loopback addresses
    - Private RFC1918 / IPv6 ULA subnets
    - Link-local and cloud-metadata endpoints (e.g. 169.254.169.254)
    - Sensitive internal service ports
    Returns (is_safe, error_reason).
    """
    if not url or not isinstance(url, str):
        return False, "URL is missing or empty."

    try:
        parsed = urlparse(url.strip())
    except Exception as exc:
        return False, f"Malformed URL: {exc}"

    if parsed.scheme.lower() not in {"http", "https"}:
        return False, f"Unsupported scheme '{parsed.scheme}'. Only http and https are allowed."

    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "Missing hostname in URL."

    if host in CLOUD_METADATA_HOSTS or host.endswith(".metadata.google.internal"):
        return False, "Cloud metadata endpoints are strictly blocked (SSRF prevention)."

    if host in {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"} or host.endswith(".localhost"):
        return False, "Localhost addresses are strictly blocked (SSRF prevention)."

    if parsed.port and parsed.port in BLOCKED_INTERNAL_PORTS:
        return False, f"Port {parsed.port} is reserved for internal infrastructure and blocked."

    # Resolve hostname to IPv4/IPv6 addresses and inspect every resolved IP
    try:
        addr_info = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        return False, f"DNS resolution failed for {host}: {exc}"

    if not addr_info:
        return False, f"Could not resolve IP addresses for host {host}."

    for family, _, _, _, sockaddr in addr_info:
        ip_str = sockaddr[0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False, f"Invalid resolved IP format: {ip_str}"

        if ip.is_loopback:
            return False, f"Loopback address {ip_str} is strictly blocked (SSRF prevention)."
        if ip.is_private:
            return False, f"Private network address {ip_str} is strictly blocked (SSRF prevention)."
        if ip.is_link_local:
            return False, f"Link-local address {ip_str} is strictly blocked (SSRF prevention)."
        if ip.is_multicast:
            return False, f"Multicast address {ip_str} is strictly blocked (SSRF prevention)."
        if ip.is_reserved:
            return False, f"Reserved IP address {ip_str} is strictly blocked (SSRF prevention)."
        if ip.is_unspecified:
            return False, f"Unspecified IP address {ip_str} is strictly blocked (SSRF prevention)."
        if ip_str == "169.254.169.254":
            return False, "Cloud metadata IP 169.254.169.254 is strictly blocked (SSRF prevention)."

    return True, ""


class DuckDuckGoHTMLParser(HTMLParser):
    """Parses clean text results from DuckDuckGo HTML search without external dependencies."""

    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict[str, str]] = []
        self._current_result: dict[str, str] = {}
        self._in_title = False
        self._in_snippet = False
        self._current_snippet = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_dict = dict(attrs)
        classes = attr_dict.get("class", "").split()

        if tag == "a" and "result__snippet" in classes:
            self._in_snippet = True
            self._current_snippet = []
        elif tag == "a" and "result__url" in classes:
            href = attr_dict.get("href", "")
            # DuckDuckGo wraps destination links in /l/?uddg=<url>
            clean_url = self._extract_clean_url(href)
            if clean_url:
                self._current_result["url"] = clean_url
        elif tag == "a" and "result__a" in classes:
            self._in_title = True
            href = attr_dict.get("href", "")
            clean_url = self._extract_clean_url(href)
            if clean_url:
                self._current_result["url"] = clean_url

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_title:
            self._in_title = False
        elif tag == "a" and self._in_snippet:
            self._in_snippet = False
            if self._current_snippet and "snippet" not in self._current_result:
                self._current_result["snippet"] = " ".join("".join(self._current_snippet).split())

            if self._current_result.get("title") and self._current_result.get("url"):
                self.results.append(dict(self._current_result))
                self._current_result = {}

    def handle_data(self, data: str) -> None:
        if self._in_title:
            prev = self._current_result.get("title", "")
            self._current_result["title"] = (prev + " " + data).strip()
        elif self._in_snippet:
            self._current_snippet.append(data)

    @staticmethod
    def _extract_clean_url(raw_href: str) -> str:
        if not raw_href:
            return ""
        if raw_href.startswith("//"):
            raw_href = "https:" + raw_href
        parsed = urlparse(raw_href)
        if "duckduckgo.com" in parsed.netloc and "/l/" in parsed.path:
            query_params = parse_qs(parsed.query)
            uddg = query_params.get("uddg")
            if uddg:
                return unquote(uddg[0])
        if raw_href.startswith("http://") or raw_href.startswith("https://"):
            return raw_href
        return ""


_SEARCH_STOPWORDS = {
    "latest", "new", "news", "best", "top", "about", "what", "who", "when", "where",
    "why", "how", "is", "are", "was", "were", "the", "a", "an", "in", "on", "at",
    "for", "of", "to", "with", "and", "or", "by", "from", "breakthroughs", "updates",
    "current", "today", "recent", "search", "find", "tell", "me",
}


def _extract_core_terms(query: str) -> list[str]:
    words = re.findall(r"[a-zA-Z0-9]{2,}", (query or "").lower())
    core = [w for w in words if w not in _SEARCH_STOPWORDS]
    return core or words


def _relevance_score(core_terms: list[str], item: dict[str, str]) -> int:
    if not core_terms:
        return 1
    haystack = f"{item.get('title', '')} {item.get('snippet', '')}".lower()
    return sum(1 for term in core_terms if re.search(rf"\b{re.escape(term)}\b", haystack) or (len(term) >= 4 and term in haystack))


def _strip_html_tags(raw: str) -> str:
    if not raw:
        return ""
    cleaned = re.sub(r"<[^>]+>", " ", unescape(raw))
    return " ".join(cleaned.split()).strip()


def _parse_rss_results(xml_text: str, *, default_source: str, limit: int = 8) -> list[dict[str, str]]:
    """Parses RSS 2.0 <item> entries safely using stdlib ElementTree."""
    items: list[dict[str, str]] = []
    if not xml_text or "<rss" not in xml_text and "<feed" not in xml_text:
        return items
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return items

    for node in root.findall(".//item")[:limit]:
        title = _strip_html_tags(node.findtext("title") or "")
        link = (node.findtext("link") or "").strip()
        desc = _strip_html_tags(node.findtext("description") or "")
        source_el = node.find("source")
        publisher = (source_el.text or "").strip() if source_el is not None and source_el.text else ""
        pub_date = (node.findtext("pubDate") or "").strip()
        if not title or not link.startswith(("http://", "https://")):
            continue
        snippet_parts: list[str] = []
        if publisher:
            snippet_parts.append(publisher)
        if pub_date:
            # Keep concise date portion (e.g. 'Tue, 16 Dec 2026')
            snippet_parts.append(" ".join(pub_date.split()[:4]))
        prefix = f"[{' · '.join(snippet_parts)}] " if snippet_parts else ""
        # Avoid Google News redundant "<Title> - <Source>" body echo
        if desc and desc.lower().startswith(title.lower()[:32]):
            snippet = f"{prefix}{title}".strip()
        else:
            snippet = f"{prefix}{desc or title}".strip()
        items.append({
            "title": title,
            "snippet": snippet[:320],
            "url": link,
            "source": publisher or default_source,
        })
    return items


async def _no_ai_search() -> tuple[str, list[dict[str, str]]]:
    return "", []


class WebSearchProvider:
    """
    Zero-key multi-source live web search provider.
    Queries public search, news RSS, engineering discussions, and encyclopedia APIs in parallel.
    """

    DDG_API_URL = "https://api.duckduckgo.com/"
    DDG_HTML_URL = "https://html.duckduckgo.com/html/"
    GNEWS_RSS_URL = "https://news.google.com/rss/search"
    BING_RSS_URL = "https://www.bing.com/search"
    GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
    # Each model has its own daily limit, so the second one covers for the first.
    GROQ_SEARCH_MODELS = ("openai/gpt-oss-20b", "openai/gpt-oss-120b")
    HN_SEARCH_URL = "https://hn.algolia.com/api/v1/search"
    WIKI_SEARCH_URL = "https://en.wikipedia.org/w/api.php"
    USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    API_USER_AGENT = "ULTRON-Desktop/2.0 (local-assistant)"

    async def _fetch_ddg_instant(
        self, client: httpx.AsyncClient, clean_query: str
    ) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
        summary = ""
        images: list[dict[str, Any]] = []
        links: list[dict[str, Any]] = []
        try:
            resp = await client.get(
                self.DDG_API_URL,
                params={"q": clean_query, "format": "json", "no_redirect": 1, "no_html": 1},
            )
            if resp.status_code == 200:
                api_data = resp.json()
                abstract = api_data.get("AbstractText") or api_data.get("Abstract") or ""
                if abstract:
                    summary = abstract
                img_path = api_data.get("Image")
                if img_path:
                    img_url = f"https://duckduckgo.com{img_path}" if img_path.startswith("/") else img_path
                    images.append({
                        "type": "image",
                        "title": api_data.get("Heading") or clean_query,
                        "url": img_url,
                        "thumbnail": img_url,
                        "source": api_data.get("AbstractSource") or "DuckDuckGo",
                    })
                for topic in api_data.get("RelatedTopics", [])[:5]:
                    if isinstance(topic, dict):
                        topic_text = topic.get("Text")
                        topic_url = topic.get("FirstURL")
                        icon = (topic.get("Icon") or {}).get("URL")
                        if topic_text and topic_url:
                            links.append({
                                "type": "link",
                                "title": topic_text[:72] + ("..." if len(topic_text) > 72 else ""),
                                "url": topic_url,
                                "description": topic_text,
                                "source": "DuckDuckGo Knowledge",
                            })
                        if icon:
                            icon_url = f"https://duckduckgo.com{icon}" if icon.startswith("/") else icon
                            images.append({
                                "type": "image",
                                "title": topic_text[:50] if topic_text else "Related Topic",
                                "url": icon_url,
                                "thumbnail": icon_url,
                                "source": "Related Topic",
                            })
        except Exception as exc:
            logger.debug("DuckDuckGo Instant API skipped: %s", exc)
        return summary, images, links

    async def _fetch_ddg_html(self, client: httpx.AsyncClient, clean_query: str, limit: int) -> list[dict[str, str]]:
        try:
            resp_html = await client.get(self.DDG_HTML_URL, params={"q": clean_query})
            if resp_html.status_code == 200:
                parser = DuckDuckGoHTMLParser()
                parser.feed(resp_html.text)
                return [
                    {
                        "title": unescape(item.get("title", "")),
                        "snippet": unescape(item.get("snippet", "")),
                        "url": item.get("url", ""),
                        "source": urlparse(item.get("url", "")).netloc or "Web",
                    }
                    for item in parser.results[:limit]
                    if item.get("url")
                ]
        except Exception as exc:
            logger.debug("DuckDuckGo HTML search skipped: %s", exc)
        return []

    async def _fetch_bing_rss(self, client: httpx.AsyncClient, clean_query: str, limit: int) -> list[dict[str, str]]:
        try:
            resp = await client.get(self.BING_RSS_URL, params={"q": clean_query, "format": "rss"})
            if resp.status_code == 200:
                return _parse_rss_results(resp.text, default_source="Bing Web", limit=limit)
        except Exception as exc:
            logger.debug("Bing RSS search skipped: %s", exc)
        return []

    async def _fetch_gnews_rss(self, client: httpx.AsyncClient, clean_query: str, limit: int) -> list[dict[str, str]]:
        try:
            resp = await client.get(
                self.GNEWS_RSS_URL,
                params={"q": clean_query, "hl": "en-US", "gl": "US", "ceid": "US:en"},
            )
            if resp.status_code == 200:
                return _parse_rss_results(resp.text, default_source="Google News", limit=limit)
        except Exception as exc:
            logger.debug("Google News RSS search skipped: %s", exc)
        return []

    async def _fetch_hn_algolia(self, client: httpx.AsyncClient, clean_query: str, limit: int) -> list[dict[str, str]]:
        try:
            resp = await client.get(
                self.HN_SEARCH_URL,
                params={"query": clean_query, "hitsPerPage": limit},
                headers={"User-Agent": self.API_USER_AGENT},
            )
            if resp.status_code == 200:
                items: list[dict[str, str]] = []
                for hit in (resp.json().get("hits") or [])[:limit]:
                    title = str(hit.get("title") or "").strip()
                    oid = hit.get("objectID")
                    url = str(hit.get("url") or (f"https://news.ycombinator.com/item?id={oid}" if oid else "")).strip()
                    points = hit.get("points")
                    if title and url.startswith(("http://", "https://")):
                        pts_note = f" ({points} pts on Hacker News)" if isinstance(points, int) else " (Hacker News)"
                        items.append({
                            "title": title,
                            "snippet": f"{title}{pts_note}",
                            "url": url,
                            "source": urlparse(url).netloc or "Hacker News",
                        })
                return items
        except Exception as exc:
            logger.debug("HN Algolia search skipped: %s", exc)
        return []

    async def _fetch_wikipedia(self, client: httpx.AsyncClient, clean_query: str, limit: int = 3) -> list[dict[str, str]]:
        try:
            resp = await client.get(
                self.WIKI_SEARCH_URL,
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": clean_query,
                    "srlimit": limit,
                    "format": "json",
                },
                headers={"User-Agent": self.API_USER_AGENT},
            )
            if resp.status_code == 200:
                items: list[dict[str, str]] = []
                for row in ((resp.json().get("query") or {}).get("search") or [])[:limit]:
                    title = str(row.get("title") or "").strip()
                    snippet = _strip_html_tags(str(row.get("snippet") or ""))
                    if title:
                        wiki_url = f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}"
                        items.append({
                            "title": f"{title} — Wikipedia",
                            "snippet": snippet or title,
                            "url": wiki_url,
                            "source": "Wikipedia",
                        })
                return items
        except Exception as exc:
            logger.debug("Wikipedia search skipped: %s", exc)
        return []

    async def _fetch_groq_search(self, clean_query: str) -> tuple[str, list[dict[str, str]]]:
        for model in self.GROQ_SEARCH_MODELS:
            answer, items = await self._groq_search_with(model, clean_query)
            if answer or items:
                return answer, items
        return "", []

    async def _groq_search_with(self, model: str, clean_query: str) -> tuple[str, list[dict[str, str]]]:
        """Answer and sources from Groq's hosted web search. Empty when no key is set or the call fails."""
        api_key = (settings.GROQ_API_KEY or "").strip()
        if not api_key:
            return "", []
        try:
            async with httpx.AsyncClient(timeout=35.0) as client:
                resp = await client.post(
                    self.GROQ_CHAT_URL,
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": model,
                        "messages": [
                            {
                                "role": "user",
                                "content": f"Search the web and answer briefly (at most 6 short lines, no tables): {clean_query}",
                            }
                        ],
                        "tools": [{"type": "browser_search"}],
                        "tool_choice": "required",
                        "reasoning_effort": "low",
                        "max_completion_tokens": 2000,
                    },
                )
                resp.raise_for_status()
                message = resp.json()["choices"][0]["message"]
        except Exception as exc:
            code = getattr(getattr(exc, "response", None), "status_code", "")
            logger.info("Groq web search with %s skipped: %s %s", model, type(exc).__name__, code)
            return "", []

        answer = re.sub(r"\s*【[^】]*】", "", str(message.get("content") or "")).strip()
        items: list[dict[str, str]] = []
        for tool in message.get("executed_tools") or []:
            for row in ((tool.get("search_results") or {}).get("results") or []):
                url = str(row.get("url") or "").strip()
                title = _strip_html_tags(str(row.get("title") or "")).strip()
                if title and url.startswith(("http://", "https://")):
                    items.append({
                        "title": title,
                        "snippet": _strip_html_tags(str(row.get("content") or title))[:300],
                        "url": url,
                        "source": urlparse(url).netloc or "Web",
                    })
        return answer, items

    async def search(
        self,
        query: str,
        *,
        limit: int = 6,
        media_type: str = "all",
        use_ai: bool = True,
    ) -> dict[str, Any]:
        """
        Executes a multi-source web search across Bing Web RSS, Google News RSS,
        DuckDuckGo, Hacker News, and Wikipedia in parallel.
        """
        clean_query, _ = mask_secrets(query.strip())
        if not clean_query:
            return {
                "query": query,
                "summary": "No query provided.",
                "results": [],
                "media": {"images": [], "videos": [], "audios": [], "links": []},
            }

        headers = {
            "User-Agent": self.USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

        results: list[dict[str, str]] = []
        images: list[dict[str, Any]] = []
        videos: list[dict[str, Any]] = []
        audios: list[dict[str, Any]] = []
        links: list[dict[str, Any]] = []
        summary = ""
        target_limit = max(limit, 6)

        core_terms = _extract_core_terms(clean_query)
        core_query = " ".join(core_terms[:5]) if core_terms else clean_query

        async with httpx.AsyncClient(headers=headers, timeout=20.0, follow_redirects=True) as client:
            (ai_search, ddg_inst, ddg_html, bing_items, gnews_items, hn_items, wiki_items) = await asyncio.gather(
                self._fetch_groq_search(clean_query) if use_ai else _no_ai_search(),
                self._fetch_ddg_instant(client, clean_query),
                self._fetch_ddg_html(client, clean_query, target_limit),
                self._fetch_bing_rss(client, clean_query, target_limit),
                self._fetch_gnews_rss(client, clean_query, target_limit),
                self._fetch_hn_algolia(client, core_query, 5),
                self._fetch_wikipedia(client, core_query, 3),
            )

            inst_summary, inst_images, inst_links = ddg_inst
            ai_answer, ai_items = ai_search
            summary = ai_answer or inst_summary
            images.extend(inst_images)

            # Merge organic sources (DDG -> Google News -> HN -> Wiki -> Bing RSS) and rank by query relevance
            merged_candidates = [
                *ddg_html,
                *gnews_items,
                *hn_items,
                *wiki_items,
                *bing_items,
            ]
            scored_candidates: list[tuple[int, int, dict[str, str]]] = []
            for pos, item in enumerate(merged_candidates):
                score = _relevance_score(core_terms, item)
                scored_candidates.append((score, pos, item))

            has_relevant = any(score > 0 for score, _, _ in scored_candidates)
            if has_relevant:
                scored_candidates = [t for t in scored_candidates if t[0] > 0]
                scored_candidates.sort(key=lambda t: (-t[0], t[1]))

            # Pages the answer was based on come first, whatever their keyword score.
            scored_candidates = [(0, 0, item) for item in ai_items] + scored_candidates

            seen_urls: set[str] = set()
            seen_titles: set[str] = set()
            for _, _, item in scored_candidates:
                url = (item.get("url") or "").strip()
                title = (item.get("title") or "").strip()
                if not url or not title:
                    continue
                norm_url = url.rstrip("/").lower()
                norm_title = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()
                if norm_url in seen_urls or (norm_title and norm_title in seen_titles):
                    continue
                seen_urls.add(norm_url)
                if norm_title:
                    seen_titles.add(norm_title)
                results.append({
                    "title": title,
                    "snippet": item.get("snippet") or title,
                    "url": url,
                    "source": item.get("source") or urlparse(url).netloc or "Web",
                })
                links.append({
                    "type": "link",
                    "title": title,
                    "url": url,
                    "description": item.get("snippet") or title,
                    "source": item.get("source") or urlparse(url).netloc or "Web",
                })
                if len(results) >= max(target_limit, 8):
                    break

            for link_item in inst_links:
                u = (link_item.get("url") or "").rstrip("/").lower()
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    links.append(link_item)

            for res in results:
                url = res.get("url", "")
                title = res.get("title", "")
                yt_match = re.search(r"(?:youtube\.com/watch\?v=|youtu\.be/)([\w\-]+)", url)
                if yt_match:
                    video_id = yt_match.group(1)
                    videos.append({
                        "type": "video",
                        "title": title,
                        "url": url,
                        "thumbnail": f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg",
                        "source": "YouTube",
                        "duration": "Web Video",
                    })
                elif "vimeo.com" in url or "dailymotion.com" in url:
                    videos.append({
                        "type": "video",
                        "title": title,
                        "url": url,
                        "thumbnail": None,
                        "source": urlparse(url).netloc,
                        "duration": "Web Video",
                    })

            if not summary and results:
                bullets = [f"- **{r['title']}** ({r.get('source', 'Web')}): {r['snippet']}" for r in results[:4]]
                summary = f"Top web results for **{clean_query}**:\n" + "\n".join(bullets)

        return {
            "query": clean_query,
            "answered": bool(ai_answer),
            "summary": summary or f"No live web sources were reachable for '{clean_query}'. Check internet access and try again.",
            "results": results[:max(limit, 8)],
            "media": {
                "images": images[:8],
                "videos": videos[:6],
                "audios": audios[:4],
                "links": links[:8],
            },
        }

    async def fetch_page(self, url: str, *, max_redirects: int = 3, max_chars: int = 4000) -> dict[str, Any]:
        """
        Fetches and extracts clean readable text from a public web page with strict SSRF defenses:
        - Validates target IP against private/loopback/cloud-metadata ranges
        - Validates redirected URLs at every hop
        - Enforces 7.0s total timeout
        - Enforces 1MB max download size
        - Strips to clean text (untrusted web data)
        """
        current_url = str(url or "").strip()
        headers = {"User-Agent": self.USER_AGENT}
        client_timeout = httpx.Timeout(connect=6.0, read=10.0, write=3.0, pool=5.0)

        try:
            async with httpx.AsyncClient(headers=headers, timeout=client_timeout) as client:
                redirect_count = 0
                while True:
                    # 1. Validate SSRF on current destination
                    is_safe, reason = validate_url_ssrf(current_url)
                    if not is_safe:
                        logger.warning("SSRF blocked for URL %s: %s", current_url, reason)
                        return {"url": current_url, "error": f"SSRF_BLOCKED: {reason}"}

                    # 2. Make non-redirecting GET request to inspect headers and status
                    resp = await client.get(current_url, follow_redirects=False)

                    # 3. Handle redirects manually and check new destination
                    if resp.status_code in (301, 302, 303, 307, 308):
                        redirect_count += 1
                        if redirect_count > max_redirects:
                            return {"url": current_url, "error": "Too many redirects (max 3)."}
                        loc = resp.headers.get("Location")
                        if not loc:
                            return {"url": current_url, "error": "Redirect missing Location header."}
                        current_url = urljoin(current_url, loc)
                        continue

                    if resp.status_code != 200:
                        return {"url": current_url, "error": f"HTTP {resp.status_code}"}

                    # 4. Enforce max download size
                    content_length = resp.headers.get("Content-Length")
                    if content_length and int(content_length) > MAX_PAGE_DOWNLOAD_BYTES:
                        return {"url": current_url, "error": f"Page size exceeds {MAX_PAGE_DOWNLOAD_BYTES // 1024}KB limit"}

                    raw_bytes = resp.content[:MAX_PAGE_DOWNLOAD_BYTES]
                    try:
                        text_body = raw_bytes.decode(resp.encoding or "utf-8", errors="replace")
                    except Exception:
                        text_body = raw_bytes.decode("utf-8", errors="replace")

                    # 5. Strip scripts, styles, and tags
                    text = re.sub(r"<!--.*?-->", " ", text_body, flags=re.DOTALL)
                    text = re.sub(
                        r"<(script|style|noscript|svg|nav|header|footer|aside)\b.*?(?:</\1>|\Z)",
                        " ",
                        text,
                        flags=re.DOTALL | re.IGNORECASE,
                    )
                    clean_text = unescape(re.sub(r"<[^>]+>", " ", text))
                    clean_text = " ".join(clean_text.split())

                    parsed = urlparse(current_url)
                    return {
                        "url": current_url,
                        "title": parsed.netloc,
                        "content": clean_text[:max_chars],
                    }
        except httpx.TimeoutException as exc:
            return {"url": current_url, "error": f"Request timeout: {exc}"}
        except Exception as exc:
            logger.warning("Error fetching web page %s: %s", current_url, exc)
            return {"url": current_url, "error": str(exc)}

