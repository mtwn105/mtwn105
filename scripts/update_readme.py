#!/usr/bin/env python3
"""
Update README.md with the latest Medium, Dev.to, blog and YouTube content.

Design notes:
- A failed/empty feed NEVER wipes a section. Existing content is kept and a
  warning is printed instead. This prevents the README from being blanked out
  when a provider is temporarily down or blocks the request.
- All content is sorted by publish date (newest first) and HTML-escaped.
- README.md is only written when something actually changed.
"""

import html
import os
import re
import sys
import time
from datetime import timezone

import feedparser
import requests
from dateutil import parser as date_parser

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
MEDIUM_RSS_URL = "https://medium.com/feed/@mtwn105"
DEVTO_RSS_URL = "https://dev.to/feed/mtwn105"
BLOG_RSS_URL = "https://blog.amitwani.dev/rss.xml"

YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "").strip()
# Accept both secret names so existing setups keep working.
YOUTUBE_CHANNEL_ID = (
    os.getenv("YOUTUBE_CHANNEL_ID", "").strip()
    or os.getenv("CHANNEL_ID", "").strip()
)
YOUTUBE_HANDLE = os.getenv("YOUTUBE_HANDLE", "AmitWani").lstrip("@")

# Resolved from https://www.youtube.com/@AmitWani
# (the old hard-coded ID was UCl_1O6Y6LCkdYLm9EZEHdcg, which returns 404).
DEFAULT_YOUTUBE_CHANNEL_ID = "UCPV2VEOaixGCyYIthfjtMOg"

MAX_POSTS = int(os.getenv("MAX_POSTS", "5"))
REQUEST_TIMEOUT = int(os.getenv("REQUEST_TIMEOUT", "25"))
REQUEST_RETRIES = 3

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
}

MARKERS = {
    "medium": ("<!-- MEDIUM-BLOG-LIST:START -->", "<!-- MEDIUM-BLOG-LIST:END -->"),
    "devto": ("<!-- DEVTO-BLOG-LIST:START -->", "<!-- DEVTO-BLOG-LIST:END -->"),
    "blog": ("<!-- BLOG-LIST:START -->", "<!-- BLOG-LIST:END -->"),
    "youtube": ("<!-- YOUTUBE-BLOG-LIST:START -->", "<!-- YOUTUBE-BLOG-LIST:END -->"),
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _parse_date(value):
    """Parse a feed date into an aware datetime, or None when unavailable."""
    if not value:
        return None
    try:
        parsed = date_parser.parse(value)
    except (ValueError, TypeError, OverflowError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _fetch_feed(url, label):
    """Download and parse a feed with retries. Raises RuntimeError on failure."""
    last_error = None
    for attempt in range(1, REQUEST_RETRIES + 1):
        try:
            response = requests.get(url, headers=REQUEST_HEADERS, timeout=REQUEST_TIMEOUT)
            response.raise_for_status()
            feed = feedparser.parse(response.content)
            if feed.bozo:
                print(f"[{label}] Feed reported a parse warning: {feed.bozo_exception}")
            if not feed.entries:
                raise RuntimeError("feed contains no entries")
            return feed
        except (requests.RequestException, RuntimeError) as exc:
            last_error = exc
            print(f"[{label}] Attempt {attempt}/{REQUEST_RETRIES} failed: {exc}")
            if attempt < REQUEST_RETRIES:
                time.sleep(2 * attempt)
    raise RuntimeError(f"could not fetch {label} feed: {last_error}")


def _entries_to_posts(entries, label):
    """Convert feed entries to post dicts sorted newest first."""
    posts = []
    for entry in entries:
        title = (entry.get("title") or "").strip()
        link = (entry.get("link") or "").strip()
        if not title or not link:
            continue
        published = _parse_date(
            entry.get("published")
            or entry.get("updated")
            or entry.get("pubDate")
            or entry.get("date")
        )
        posts.append(
            {
                "title": title,
                "link": link,
                "date": published.strftime("%b %d, %Y") if published else "",
                "_sort": published.timestamp() if published else 0,
            }
        )

    posts.sort(key=lambda post: post["_sort"], reverse=True)
    if not posts:
        raise RuntimeError(f"{label} feed had no usable entries")
    return posts[:MAX_POSTS]


def _safe_text(value):
    """
    Escape text for use inside an HTML element (keeps quotes readable).

    Unescape first so feeds that already return HTML entities (e.g. "&amp;")
    and feeds that return decoded text ("&") both end up as a single "&amp;"
    instead of a double-escaped "&amp;amp;".
    """
    return html.escape(html.unescape(value), quote=False)


# ---------------------------------------------------------------------------
# Fetchers (return None on failure so the existing README section is kept)
# ---------------------------------------------------------------------------
def fetch_medium_posts():
    try:
        feed = _fetch_feed(MEDIUM_RSS_URL, "Medium")
        return _entries_to_posts(feed.entries, "Medium")
    except Exception as exc:  # noqa: BLE001 - never break the whole run
        print(f"Error fetching Medium posts: {exc}")
        return None


def fetch_devto_posts():
    try:
        feed = _fetch_feed(DEVTO_RSS_URL, "Dev.to")
        return _entries_to_posts(feed.entries, "Dev.to")
    except Exception as exc:  # noqa: BLE001
        print(f"Error fetching Dev.to posts: {exc}")
        return None


def fetch_blog_posts():
    try:
        feed = _fetch_feed(BLOG_RSS_URL, "Blog")
        return _entries_to_posts(feed.entries, "Blog")
    except Exception as exc:  # noqa: BLE001
        print(f"Error fetching blog posts: {exc}")
        return None


def _resolve_youtube_channel_id():
    """Resolve the channel ID from the public @handle page."""
    try:
        response = requests.get(
            f"https://www.youtube.com/@{YOUTUBE_HANDLE}",
            headers=REQUEST_HEADERS,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        match = re.search(r'"externalId":"(UC[\w-]+)"', response.text)
        if not match:
            match = re.search(r"channel_id=(UC[\w-]+)", response.text)
        if match:
            return match.group(1)
    except requests.RequestException as exc:
        print(f"Could not resolve YouTube channel for @{YOUTUBE_HANDLE}: {exc}")
    return None


def fetch_youtube_videos_rss():
    """Fetch latest YouTube videos from the public channel RSS feed."""
    channel_id = YOUTUBE_CHANNEL_ID or DEFAULT_YOUTUBE_CHANNEL_ID

    for attempt_channel in (channel_id, _resolve_youtube_channel_id()):
        if not attempt_channel:
            continue
        url = f"https://www.youtube.com/feeds/videos.xml?channel_id={attempt_channel}"
        try:
            feed = _fetch_feed(url, "YouTube RSS")
            videos = []
            for entry in feed.entries:
                video_id = entry.get("yt_videoid")
                if not video_id:
                    match = re.search(r"[?&]v=([\w-]+)", entry.get("link", ""))
                    video_id = match.group(1) if match else None
                if not video_id:
                    continue
                published = _parse_date(entry.get("published") or entry.get("updated"))
                videos.append(
                    {
                        "id": video_id,
                        "title": (entry.get("title") or "").strip(),
                        "date": published.strftime("%b %d, %Y") if published else "",
                        "_sort": published.timestamp() if published else 0,
                    }
                )
            videos.sort(key=lambda video: video["_sort"], reverse=True)
            if videos:
                return videos[:MAX_POSTS]
        except Exception as exc:  # noqa: BLE001
            print(f"YouTube RSS failed for channel {attempt_channel}: {exc}")

    return None


def fetch_youtube_videos():
    """Fetch latest YouTube videos, preferring the Data API when configured."""
    if YOUTUBE_API_KEY and YOUTUBE_CHANNEL_ID:
        try:
            response = requests.get(
                "https://www.googleapis.com/youtube/v3/search",
                params={
                    "key": YOUTUBE_API_KEY,
                    "channelId": YOUTUBE_CHANNEL_ID,
                    "part": "snippet",
                    "order": "date",
                    "type": "video",
                    "maxResults": MAX_POSTS,
                },
                headers=REQUEST_HEADERS,
                timeout=REQUEST_TIMEOUT,
            )
            response.raise_for_status()
            videos = []
            for item in response.json().get("items", []):
                video_id = item.get("id", {}).get("videoId")
                if not video_id:
                    continue
                published = _parse_date(item.get("snippet", {}).get("publishedAt"))
                videos.append(
                    {
                        "id": video_id,
                        "title": item["snippet"]["title"],
                        "date": published.strftime("%b %d, %Y") if published else "",
                        "_sort": published.timestamp() if published else 0,
                    }
                )
            if videos:
                return videos
            print("YouTube API returned no videos. Falling back to RSS.")
        except Exception as exc:  # noqa: BLE001
            print(f"Error fetching YouTube videos via API: {exc}")
            print("Falling back to RSS feed")

    return fetch_youtube_videos_rss()


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
def generate_medium_content(posts):
    rows = [
        f'<tr><td>📚 <a href="{post["link"]}">{_safe_text(post["title"])}</a></td>'
        f'<td>{post["date"]}</td></tr>'
        for post in posts
    ]
    return "".join(rows)


def generate_devto_content(posts):
    rows = [
        f'<tr><td>🚀 <a href="{post["link"]}">{_safe_text(post["title"])}</a></td>'
        f'<td>{post["date"]}</td></tr>'
        for post in posts
    ]
    return "".join(rows)


def generate_blog_content(posts):
    rows = [
        f'<tr><td>✍️ <a href="{post["link"]}">{_safe_text(post["title"])}</a></td>'
        f'<td>{post["date"]}</td></tr>'
        for post in posts
    ]
    return "".join(rows)


def generate_youtube_content(videos):
    rows = []
    for video in videos:
        url = f"https://www.youtube.com/watch?v={video['id']}"
        rows.append(
            f'<tr><td><a href="{url}">'
            f'<img width="140px" src="https://img.youtube.com/vi/{video["id"]}/hqdefault.jpg">'
            f"</a></td>"
            f'<td><a href="{url}">{_safe_text(video["title"])}</a>'
            f'<br/>{video["date"]}</td></tr>'
        )
    return "".join(rows)


def update_readme(sections, readme_path="README.md"):
    """
    Replace each marked section in the README.

    `sections` maps a section name to its new HTML content, or None to leave
    the existing content untouched (used when a fetch failed).
    """
    with open(readme_path, "r", encoding="utf-8") as handle:
        readme = handle.read()

    updated = readme
    for name, content in sections.items():
        if content is None:
            print(f"[{name}] Fetch failed - keeping existing README content.")
            continue

        start, end = MARKERS[name]
        pattern = re.compile(re.escape(start) + r".*?" + re.escape(end), re.DOTALL)
        if not pattern.search(updated):
            print(f"[{name}] WARNING: markers {start} ... {end} not found in README.")
            continue

        replacement = f"{start}{content}{end}"
        # Use a callable so titles containing backslashes are never treated as
        # regex replacement escapes.
        updated = pattern.sub(lambda _match: replacement, updated)

    if updated == readme:
        print("No changes needed - README is already up to date.")
        return False

    with open(readme_path, "w", encoding="utf-8") as handle:
        handle.write(updated)
    print("README.md updated successfully!")
    return True


def main():
    print("Fetching latest content...")

    medium_posts = fetch_medium_posts()
    print(f"Fetched {len(medium_posts or [])} Medium posts")
    devto_posts = fetch_devto_posts()
    print(f"Fetched {len(devto_posts or [])} Dev.to posts")
    blog_posts = fetch_blog_posts()
    print(f"Fetched {len(blog_posts or [])} blog posts")
    youtube_videos = fetch_youtube_videos()
    print(f"Fetched {len(youtube_videos or [])} YouTube videos")

    results = [medium_posts, devto_posts, blog_posts, youtube_videos]
    if all(result is None for result in results):
        print("All sources failed - leaving README untouched.")
        return 1

    update_readme(
        {
            "medium": generate_medium_content(medium_posts) if medium_posts else None,
            "devto": generate_devto_content(devto_posts) if devto_posts else None,
            "blog": generate_blog_content(blog_posts) if blog_posts else None,
            "youtube": generate_youtube_content(youtube_videos) if youtube_videos else None,
        }
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
