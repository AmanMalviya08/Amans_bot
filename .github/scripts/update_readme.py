#!/usr/bin/env python3
"""Refresh the generated sections of a GitHub profile README (standard library only)."""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

USERNAME = os.getenv("GH_USERNAME", "AmanMalviya08")
README = Path(os.getenv("README_PATH", "README.md"))
API = "https://api.github.com"
MAX_ATTEMPTS = 4
MAX_WAIT = 300  # longest rate-limit pause in seconds before giving up


class UpdateError(Exception):
    """A problem that must stop the run without touching the README."""


def rate_limit_wait(error):
    """Seconds to wait for a rate-limited response, or None if it is another error."""
    if error.code not in (403, 429):
        return None
    if error.headers.get("Retry-After"):
        return int(error.headers["Retry-After"])
    if error.headers.get("X-RateLimit-Remaining") == "0":
        reset = int(error.headers.get("X-RateLimit-Reset", "0"))
        return max(reset - int(time.time()), 0) + 1
    return 60 if error.code == 429 else None


def api_get(path):
    """GET a GitHub REST endpoint, retrying temporary failures."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"{USERNAME}-profile-readme",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(API + path, headers=headers)

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            wait = rate_limit_wait(error)
            if wait is None:
                if error.code < 500:
                    raise UpdateError(f"GitHub API {error.code} for {path}") from error
                wait = 2 ** attempt
            reason = f"HTTP {error.code}"
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            wait, reason = 2 ** attempt, str(error)
        if attempt == MAX_ATTEMPTS or wait > MAX_WAIT:
            raise UpdateError(f"Gave up on {path}: {reason}")
        print(f"{reason}; retrying in {wait}s", file=sys.stderr)
        time.sleep(wait)


def fetch_repos():
    """Return every public repository owned by the user."""
    repos, page = [], 1
    while True:
        batch = api_get(f"/users/{USERNAME}/repos?type=owner&sort=pushed&per_page=100&page={page}")
        repos.extend(batch)
        if len(batch) < 100:
            return repos
        page += 1


def clean(text, limit=100):
    """Make untrusted text safe for one Markdown table cell."""
    text = " ".join((text or "").split())
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"([\\`*_\[\]|])", r"\\\1", text)


def utc_date(value):
    """Format an API timestamp as a UTC date."""
    if not value:
        return "—"
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.astimezone(timezone.utc).strftime("%d %b %Y")


def recent_repos(repos, limit=5):
    """Most recently pushed repos, without forks, archives and the profile repo."""
    eligible = [
        r for r in repos
        if not r.get("fork") and not r.get("archived")
        and r.get("name", "").lower() != USERNAME.lower()
    ]
    return sorted(eligible, key=lambda r: r.get("pushed_at") or "", reverse=True)[:limit]


def render_stats(user, repos):
    own = [r for r in repos if not r.get("fork")]
    stars = sum(r.get("stargazers_count", 0) for r in own)
    counts = Counter(r["language"] for r in own if r.get("language"))
    total = sum(counts.values())
    top = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:5]
    languages = " · ".join(f"{name} {count / total:.0%}" for name, count in top) or "No data yet"
    return "\n".join([
        "## 📊 GitHub Statistics",
        "",
        "| Public repos | Stars received | Followers |",
        "|:---:|:---:|:---:|",
        f"| {user.get('public_repos', 0)} | {stars} | {user.get('followers', 0)} |",
        "",
        f"**Most-used languages** (by primary language of my repos): {languages}",
    ])


def render_recent(repos):
    lines = ["## 🕒 Recently Worked On", ""]
    selected = recent_repos(repos)
    if not selected:
        return "\n".join(lines + ["_No public projects to show yet._"])
    lines += ["| Project | Description | Language | ⭐ | Last push (UTC) |",
              "|---|---|---|:---:|---|"]
    for repo in selected:
        lines.append(
            f"| [{clean(repo.get('name'))}]({repo.get('html_url', '')}) "
            f"| {clean(repo.get('description')) or '_No description yet_'} "
            f"| {clean(repo.get('language')) or '—'} "
            f"| {repo.get('stargazers_count', 0)} "
            f"| {utc_date(repo.get('pushed_at'))} |"
        )
    return "\n".join(lines)


TIPS = [
    "Index the fields you filter and sort on, then check the query plan.",
    "Keep secrets in environment variables, never in the repository.",
    "Validate every API input on the server, not only in the app.",
    "Use FlatList for long lists in React Native.",
    "Paginate list endpoints before the data grows.",
    "Check authorization on each record, not just the user's role.",
    "Make payment webhooks safe to receive twice.",
    "Add timeouts to every external API call.",
    "Write small commits with clear messages.",
    "Measure performance before and after optimizing.",
]


def render_daily(now):
    """A section that changes once per UTC day, so each day has a new commit."""
    tip = TIPS[now.toordinal() % len(TIPS)]
    return "\n".join([
        "## 📅 Daily Dev Note",
        "",
        f"> {tip}",
        "",
        f"_Auto-updated on {now:%d %b %Y} (UTC)_",
    ])


def replace_section(text, name, body):
    """Replace one marked section, or append it if it has no markers yet."""
    start, end = f"<!--{name}:START-->", f"<!--{name}:END-->"
    block = f"{start}\n{body}\n{end}"
    starts, ends = text.count(start), text.count(end)
    if starts == ends == 0:
        return f"{text.rstrip()}\n\n{block}\n"
    if starts != 1 or ends != 1 or text.index(start) > text.index(end):
        raise UpdateError(f"Broken {name} markers: need exactly one START before one END")
    head, rest = text.split(start)
    return head + block + rest.split(end)[1]


def main():
    try:
        if not README.is_file():
            raise UpdateError(f"{README} not found")
        original = README.read_text(encoding="utf-8")
        user = api_get(f"/users/{USERNAME}")
        repos = fetch_repos()
        updated = replace_section(original, "STATS", render_stats(user, repos))
        updated = replace_section(updated, "RECENT", render_recent(repos))
        updated = replace_section(updated, "DAILY", render_daily(datetime.now(timezone.utc)))
        if updated == original:
            print("README already up to date")
        else:
            README.write_text(updated, encoding="utf-8")
            print("README updated")
    except UpdateError as error:
        print(f"::error::{error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
