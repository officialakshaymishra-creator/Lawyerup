#!/usr/bin/env python3
"""Refresh news.json from publisher-advertised RSS or Atom feeds."""

from __future__ import annotations

import email.utils
import html
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NEWS_PATH = ROOT / "news.json"
MAX_NEW_PER_RUN = 11
USER_AGENT = "LawyerupLegalNewsBot/1.0 (+https://github.com/officialakshaymishra-creator/Lawyerup)"

SOURCES = (
    ("Supreme Court of India", "https://www.sci.gov.in", "court"),
    ("Delhi High Court", "https://www.delhihighcourt.nic.in", "court"),
    ("Delhi District Courts", "https://delhidistrictcourts.nic.in", "court"),
    ("LiveLaw", "https://www.livelaw.in", "publisher"),
    ("Bar & Bench", "https://www.barandbench.com", "publisher"),
    ("Verdictum", "https://www.verdictum.in", "publisher"),
    ("Legally India", "https://www.legallyindia.com", "publisher"),
    ("Indian Kanoon", "https://indiankanoon.org", "research"),
    ("India Code", "https://www.indiacode.nic.in", "official"),
    ("Ministry of Law & Justice", "https://lawmin.gov.in", "official"),
    ("eGazette of India", "https://egazette.gov.in", "official"),
)

CATEGORY_KEYWORDS = (
    ("NI Act", ("ni act", "negotiable instruments", "cheque dishonour", "cheque bounce")),
    ("Criminal law", ("criminal", "ipc", "bns", "crpc", "bnss", "bail", "accused", "conviction")),
    ("Family law", ("family", "maintenance", "divorce", "matrimonial", "custody")),
    ("Property law", ("property", "land", "tenant", "lease", "ownership", "real estate")),
    ("Arbitration", ("arbitration", "arbitral", "arbitrator")),
    ("Constitutional law", ("constitution", "constitutional", "fundamental rights")),
    ("Commercial law", ("commercial", "company", "corporate", "insolvency", "bankruptcy")),
    ("Civil law", ("civil", "cpc", "plaint", "damages", "contract", "suit")),
)

TRACKING_PARAMETERS = {"fbclid", "gclid", "ref", "source"}
DATE_TAGS = {"pubdate", "published", "updated", "date", "issued", "dc:date"}
JUDGMENT_DATE_TAGS = {"judgmentdate", "decisiondate", "orderdate"}


class FeedLinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.feed_urls: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "link":
            return
        attributes = {key.lower(): value or "" for key, value in attrs}
        rel = set(attributes.get("rel", "").lower().split())
        feed_type = attributes.get("type", "").lower().split(";", 1)[0].strip()
        if "alternate" in rel and feed_type in {
            "application/atom+xml",
            "application/rss+xml",
            "application/rdf+xml",
        }:
            self.feed_urls.append(attributes.get("href", ""))


class SameSiteRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_domain: str) -> None:
        super().__init__()
        self.allowed_domain = allowed_domain

    def redirect_request(self, request, response, code, message, headers, new_url):
        parsed = urllib.parse.urlsplit(new_url)
        hostname = (parsed.hostname or "").lower()
        if parsed.scheme.lower() != "https" or not (
            hostname == self.allowed_domain or hostname.endswith("." + self.allowed_domain)
        ):
            raise urllib.error.HTTPError(
                request.full_url, code, "Refusing redirect outside the source domain", headers, response
            )
        return super().redirect_request(request, response, code, message, headers, new_url)


class TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.ignored_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style"}:
            self.ignored_depth += 1
        elif tag.lower() in {"br", "p", "div", "li"} and not self.ignored_depth:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style"} and self.ignored_depth:
            self.ignored_depth -= 1
        elif tag.lower() in {"p", "div", "li"} and not self.ignored_depth:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self.ignored_depth:
            self.parts.append(data)


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def text_content(element: ET.Element | None) -> str:
    if element is None:
        return ""
    return " ".join(" ".join(element.itertext()).split())


def clean_summary(value: str, limit: int = 450) -> str:
    parser = TextParser()
    parser.feed(value)
    text = " ".join(html.unescape(" ".join(parser.parts)).split())
    if len(text) <= limit:
        return text
    boundary = text.rfind(" ", 0, limit - 2)
    if boundary < limit // 2:
        boundary = limit - 3
    return text[:boundary].rstrip(" ,;:-") + "..."


def parse_date(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = email.utils.parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return ""
    return parsed.date().isoformat()


def first_child_text(element: ET.Element, names: set[str]) -> str:
    for child in element:
        if local_name(child.tag) in names:
            value = text_content(child)
            if value:
                return value
    return ""


def item_link(element: ET.Element) -> str:
    for child in element:
        if local_name(child.tag) == "link":
            relation = child.attrib.get("rel", "alternate").lower()
            if relation != "alternate":
                continue
            href = child.attrib.get("href", "").strip()
            value = href or text_content(child)
            if value:
                return value
    for child in element:
        if local_name(child.tag) in {"guid", "id"}:
            value = text_content(child)
            if value.startswith(("https://", "http://")):
                return value
    return ""


def normalize_url(value: str, base_url: str = "") -> str:
    absolute = urllib.parse.urljoin(base_url, value.strip())
    parsed = urllib.parse.urlsplit(absolute)
    if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username or parsed.password:
        return ""
    query = [
        (key, val)
        for key, val in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if not key.lower().startswith("utm_") and key.lower() not in TRACKING_PARAMETERS
    ]
    return urllib.parse.urlunsplit(
        (parsed.scheme.lower(), parsed.netloc.lower(), parsed.path, urllib.parse.urlencode(query), "")
    )


def discover_feed(homepage: str) -> str:
    homepage_host = urllib.parse.urlsplit(homepage).hostname or ""
    allowed_domain = homepage_host.removeprefix("www.").lower()
    opener = urllib.request.build_opener(SameSiteRedirectHandler(allowed_domain))
    request = urllib.request.Request(homepage, headers={"User-Agent": USER_AGENT})
    with opener.open(request, timeout=20) as response:
        if response.status >= 400:
            raise RuntimeError(f"homepage returned HTTP {response.status}")
        parser = FeedLinkParser()
        parser.feed(response.read(2_000_000).decode("utf-8", errors="replace"))
    for candidate in parser.feed_urls:
        feed_url = normalize_url(candidate, homepage)
        feed_host = urllib.parse.urlsplit(feed_url).hostname or ""
        if feed_url and (feed_host == allowed_domain or feed_host.endswith("." + allowed_domain)):
            return feed_url
    raise RuntimeError("no publisher-advertised RSS or Atom feed link")


def category_for(text: str, feed_categories: list[str]) -> str:
    terms = " ".join(feed_categories).lower()
    for category, keywords in CATEGORY_KEYWORDS:
        if any(keyword in terms for keyword in keywords):
            return category
    searchable = text.lower()
    for category, keywords in CATEGORY_KEYWORDS:
        if any(keyword in searchable for keyword in keywords):
            return category
    return "Legal update"


def court_for(text: str, source_name: str, source_kind: str) -> str:
    searchable = text.lower()
    if "supreme court" in searchable:
        return "Supreme Court of India"
    if "delhi high court" in searchable:
        return "Delhi High Court"
    if "delhi district court" in searchable or "district courts, delhi" in searchable:
        return "Delhi District Courts"
    if source_kind == "court":
        return source_name
    return ""


def parse_feed(
    xml_data: bytes, source_name: str, source_kind: str, base_url: str = ""
) -> list[dict[str, str]]:
    if b"<!DOCTYPE" in xml_data.upper():
        raise ET.ParseError("DOCTYPE declarations are not supported")
    root = ET.fromstring(xml_data)
    elements = [element for element in root.iter() if local_name(element.tag) in {"item", "entry"}]
    output: list[dict[str, str]] = []
    for element in elements:
        title = first_child_text(element, {"title"})
        url = normalize_url(item_link(element), base_url)
        if not title or not url:
            continue
        summary_text = first_child_text(element, {"description", "summary", "content", "encoded"})
        summary = clean_summary(summary_text)
        publication_date = parse_date(first_child_text(element, DATE_TAGS))
        judgment_date = parse_date(first_child_text(element, JUDGMENT_DATE_TAGS))
        feed_categories = [
            text_content(child)
            for child in element
            if local_name(child.tag) == "category"
        ]
        context = " ".join((title, summary))
        output.append(
            {
                "title": title,
                "case_name": "",
                "court": court_for(context, source_name, source_kind),
                "source": source_name,
                "date": publication_date,
                "publication_date": publication_date,
                "judgment_date": judgment_date,
                "category": category_for(context, feed_categories),
                "summary": summary or "No summary provided by publisher.",
                "summary_type": "publisher feed excerpt" if summary else "not provided",
                "url": url,
            }
        )
    return output


def date_sort_value(item: dict[str, object]) -> tuple[int, int]:
    date_text = str(item.get("publication_date") or item.get("date") or "")
    try:
        date_value = date.fromisoformat(date_text).toordinal()
    except ValueError:
        date_value = 0
    court = str(item.get("court", "")).lower()
    priority = 0 if court == "supreme court of india" else 1 if court == "delhi high court" else 2
    return date_value, -priority


def merge_items(existing: list[dict[str, object]], incoming: list[dict[str, str]]) -> list[dict[str, object]]:
    existing_urls = {
        normalize_url(str(item.get("url", ""))) or str(item.get("url", ""))
        for item in existing
    }
    new_by_url: dict[str, dict[str, str]] = {}
    for item in incoming:
        url = normalize_url(str(item.get("url", "")))
        if url and url not in existing_urls:
            new_by_url.setdefault(url, {**item, "url": url})
    new_items = sorted(new_by_url.values(), key=date_sort_value, reverse=True)
    return new_items[:MAX_NEW_PER_RUN] + existing


def update_news() -> int:
    existing = json.loads(NEWS_PATH.read_text(encoding="utf-8"))
    if not isinstance(existing, list) or any(not isinstance(item, dict) for item in existing):
        raise ValueError("news.json must contain an array of article objects")

    incoming: list[dict[str, str]] = []
    available_feeds = 0
    for source_name, homepage, source_kind in SOURCES:
        try:
            feed_url = discover_feed(homepage)
            allowed_domain = (urllib.parse.urlsplit(homepage).hostname or "").removeprefix("www.").lower()
            opener = urllib.request.build_opener(SameSiteRedirectHandler(allowed_domain))
            request = urllib.request.Request(feed_url, headers={"User-Agent": USER_AGENT})
            with opener.open(request, timeout=20) as response:
                feed_items = parse_feed(
                    response.read(5_000_000), source_name, source_kind, feed_url
                )
            available_feeds += 1
            incoming.extend(feed_items)
            print(f"{source_name}: read {len(feed_items)} feed entries")
        except (OSError, RuntimeError, ET.ParseError, urllib.error.URLError) as error:
            print(f"WARNING: {source_name}: {error}", file=sys.stderr)

    if not available_feeds:
        raise RuntimeError("no configured source exposed a readable RSS or Atom feed")

    updated = merge_items(existing, incoming)
    serialized = json.dumps(updated, ensure_ascii=False, indent=2) + "\n"
    if NEWS_PATH.read_text(encoding="utf-8") != serialized:
        NEWS_PATH.write_text(serialized, encoding="utf-8")
        print(f"Updated {NEWS_PATH.name}: {len(updated)} unique items")
        return 0
    print(f"No changes to {NEWS_PATH.name}; {len(updated)} unique items")
    return 0


if __name__ == "__main__":
    raise SystemExit(update_news())
