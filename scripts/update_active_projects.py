#!/usr/bin/env python3
"""Maintain only the marked recent-projects section of the profile README."""
import argparse
from datetime import datetime, timedelta, timezone
from html import escape
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

OWNER = "get1024"
DAYS = 30
LIMIT = 4
START = "<!-- ACTIVE_PROJECTS:START -->"
END = "<!-- ACTIVE_PROJECTS:END -->"
API = "https://api.github.com"

# Stable, editorial descriptions for known projects. New public repositories
# automatically fall back to their public GitHub About description.
OVERRIDES = {
    "anomaslice": ("AnomaSlice", "A desktop tool for industrial image annotation, inspection and dataset preparation."),
    "winstinct": ("Winstinct", "A keyboard-first launcher and productivity toolkit for Windows."),
    "papermanager": ("PaperManager", "A native macOS workspace for managing research papers, notes and citations."),
    "paper-reading": ("Paper Reading", "Bilingual reading notes and visual explanations of research papers."),
    "clash-rules": ("Clash Rules", "Clash Verge Rev routing rules and Windows migration scripts."),
    "blog": ("Blog", "Personal writing and technical notes."),
    "talks": ("Talks", "Presentation decks and teaching materials."),
}

def iso(value):
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def pages(path, **params):
    """Follow pagination; never silently use a partial API response."""
    url = API + path + "?" + urlencode({"per_page": 100, **params})
    token = os.environ.get("GH_TOKEN")
    while url:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "get1024-profile-recent-projects",
        }
        if token:
            headers["Authorization"] = "Bearer " + token
        try:
            response = urlopen(Request(url, headers=headers), timeout=30)
        except HTTPError as error:
            # The repository-scoped Actions token may lack access to a
            # different PUBLIC repo. Public reads do not need a credential.
            # Do not retry rate limits or other errors as anonymous requests.
            body = error.read().decode("utf-8", errors="replace")
            if token and (error.code == 404 or (
                error.code == 403 and "Resource not accessible by integration" in body
            )):
                headers.pop("Authorization", None)
                response = urlopen(Request(url, headers=headers), timeout=30)
            else:
                raise
        with response:
            data = json.load(response)
            if not isinstance(data, list):
                raise ValueError(f"Unexpected response for {path}")
            yield from data
            links = response.headers.get("Link", "")
        match = re.search(r'<([^>]+)>;\s*rel="next"', links)
        url = match.group(1) if match else None
        if url and not url.startswith(API + "/"):
            raise ValueError("Unexpected pagination host")

def eligible(repo, since):
    return (
        repo.get("owner", {}).get("login", "").lower() == OWNER
        and repo.get("private") is False
        and not repo.get("fork")
        and not repo.get("archived")
        and not repo.get("disabled")
        and repo.get("name", "").lower() != OWNER
        and (repo.get("pushed_at") or "") >= since
        and bool(repo.get("default_branch"))
    )

def active_commit(commit, since, until):
    # Committer date is used for the rolling window (same timestamp basis
    # as GitHub's List commits since/until query).
    info = commit.get("commit", {})
    date = info.get("committer", {}).get("date", "")
    author = commit.get("author") or {}
    identity = " ".join([
        str(author.get("login", "")),
        str(info.get("author", {}).get("name", "")),
        str(info.get("author", {}).get("email", "")),
    ]).lower()
    if (author.get("type") == "Bot" or "[bot]" in identity
            or "github-actions" in identity
            or "dependabot" in identity or "renovate" in identity):
        return False
    if len(commit.get("parents", [])) > 1:
        return False
    return bool(commit.get("sha")) and since <= date <= until

def rank(now, list_pages=pages):
    since, until = iso(now - timedelta(days=DAYS)), iso(now)
    candidates = []
    for repo in list_pages(f"/users/{OWNER}/repos", type="owner", sort="pushed", direction="desc"):
        if not eligible(repo, since):
            continue
        name = repo["name"]
        try:
            commits = {
                commit["sha"]: commit["commit"]["committer"]["date"]
                for commit in list_pages(
                    f"/repos/{OWNER}/{quote(name, safe='')}/commits",
                    sha=repo["default_branch"], since=since, until=until,
                )
                if active_commit(commit, since, until)
            }
        except HTTPError as error:
            if error.code == 409:  # GitHub returns this for an empty Git repository.
                continue
            raise
        if commits:
            candidates.append((len(commits), max(commits.values()), repo))
    # Stable repository-name tie break after latest qualifying commit.
    candidates.sort(key=lambda row: row[2]["name"].casefold())
    candidates.sort(key=lambda row: (row[0], row[1]), reverse=True)
    return candidates[:LIMIT]

def safe_text(value, max_len=150):
    value = " ".join(str(value).split())
    if len(value) > max_len:
        value = value[:max_len - 1].rstrip() + "…"
    # Escape arbitrary repository metadata as plain text, not Markdown/HTML.
    value = escape(value, quote=False)
    return re.sub(r'([\\`*_{}\[\]()#!|])', r'\\\1', value)

def render(rows):
    if not rows:
        return "*No qualifying public repository activity in the past 30 days.*"
    lines = []
    for count, latest, repo in rows:
        name = repo["name"]
        title, description = OVERRIDES.get(
            name.lower(), (name, repo.get("description") or "Public GitHub repository.")
        )
        url = f"https://github.com/{OWNER}/{quote(name, safe='')}"
        lines.append(f"**[{safe_text(title)}]({url})** — {safe_text(description)}")
    return "\n\n".join(lines)

def replace_section(readme, project_text):
    if readme.count(START) != 1 or readme.count(END) != 1:
        raise ValueError("Expected exactly one pair of project section markers")
    before, remainder = readme.split(START, 1)
    if END in before or END not in remainder:
        raise ValueError("Project section markers are reversed")
    _, after = remainder.split(END, 1)
    return before + START + "\n" + project_text + "\n" + END + after

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--readme", type=Path, default=Path("README.md"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    rows = rank(datetime.now(timezone.utc))
    for count, latest, repo in rows:
        print(f"{repo['name']}: {count} commits, latest {latest}")
    result = render(rows)
    if args.dry_run:
        print("\n" + result)
        return
    original = args.readme.read_text(encoding="utf-8")
    updated = replace_section(original, result)
    if updated != original:
        args.readme.write_text(updated, encoding="utf-8")
        print("Updated recent projects.")
    else:
        print("Recent projects unchanged.")

if __name__ == "__main__":
    main()
