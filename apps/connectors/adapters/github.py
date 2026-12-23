"""Live GitHub connector adapter.

Supports both:
- Public GitHub username polling (no token required, 60 req/hr rate limit)
- Authenticated polling via encrypted Personal Access Token in DataSource config
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

import requests

from apps.timeline.models import LifeEvent

from .base import BaseConnector, NormalizedEvent


def fetch_github_events(username: str, token: str = "", per_page: int = 100) -> list[dict[str, Any]]:
    """Fetch recent GitHub user events via REST API v3."""
    url = f"https://api.github.com/users/{username.strip()}/events"
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DigiTwin-Personal-OS",
    }
    if token:
        headers["Authorization"] = f"Bearer {token.strip()}"

    resp = requests.get(url, headers=headers, params={"per_page": min(per_page, 100)}, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    return data if isinstance(data, list) else []


def _parse_iso_utc(raw: str) -> datetime:
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


class GitHubConnector(BaseConnector):
    """Translates GitHub Events API payloads into normalized LifeEvents."""

    def parse(self, raw_input: list[dict[str, Any]]) -> tuple[list[NormalizedEvent], list[str]]:
        events: list[NormalizedEvent] = []
        errors: list[str] = []

        for idx, item in enumerate(raw_input):
            try:
                etype = item.get("type", "")
                repo_name = (item.get("repo") or {}).get("name", "unknown/repo")
                repo_slug = repo_name.split("/")[-1].lower().replace("_", "-")
                created_at = item.get("created_at")
                if not created_at:
                    continue
                occurred_at = _parse_iso_utc(created_at)

                if etype == "PushEvent":
                    payload = item.get("payload") or {}
                    commits = payload.get("commits") or []
                    if commits:
                        for commit in commits:
                            sha = commit.get("sha") or f"{item.get('id')}:{commit.get('message', '')}"
                            msg = (commit.get("message") or "Commit").splitlines()[0].strip()
                            events.append(
                                NormalizedEvent(
                                    fingerprint=f"gh:commit:{sha}",
                                    event_type=LifeEvent.EventType.COMMIT,
                                    occurred_at=occurred_at,
                                    title=msg[:255],
                                    summary=f"Pushed to {repo_name}: {msg}",
                                    numeric_value=Decimal("1"),
                                    unit="commit",
                                    tags=["github", "coding", repo_slug],
                                    metadata={"repo": repo_name, "sha": sha, "ref": payload.get("ref", "")},
                                    raw_payload=item,
                                )
                            )
                    else:
                        # Newer/truncated GitHub push events occasionally omit commit details
                        push_id = item.get("id") or created_at
                        size = payload.get("size") or payload.get("distinct_size") or 1
                        events.append(
                            NormalizedEvent(
                                fingerprint=f"gh:push:{push_id}",
                                event_type=LifeEvent.EventType.COMMIT,
                                occurred_at=occurred_at,
                                title=f"Push to {repo_name} ({size} commit{'s' if size != 1 else ''})",
                                summary=f"Pushed {size} commit(s) to {repo_name}",
                                numeric_value=Decimal(str(size)),
                                unit="commits",
                                tags=["github", "coding", repo_slug],
                                metadata={"repo": repo_name, "ref": payload.get("ref", "")},
                                raw_payload=item,
                            )
                        )
                elif etype == "PullRequestEvent":
                    payload = item.get("payload") or {}
                    pr = payload.get("pull_request") or {}
                    action = payload.get("action", "updated")
                    pr_num = pr.get("number") or item.get("id")
                    title = pr.get("title") or f"PR #{pr_num}"
                    events.append(
                        NormalizedEvent(
                            fingerprint=f"gh:pr:{repo_name}:{pr_num}:{action}",
                            event_type=LifeEvent.EventType.COMMIT,
                            occurred_at=occurred_at,
                            title=f"PR {action}: {title}"[:255],
                            summary=f"{action.title()} pull request #{pr_num} in {repo_name}",
                            numeric_value=Decimal("1"),
                            unit="pr",
                            tags=["github", "pull-request", repo_slug],
                            metadata={"repo": repo_name, "action": action, "pr_number": pr_num},
                            raw_payload=item,
                        )
                    )
            except Exception as exc:
                errors.append(f"GitHub event #{idx}: {exc}")

        return events, errors

    def sync_live(self) -> tuple[list[NormalizedEvent], list[str]]:
        config = self.source.get_config()
        username = (config.get("username") or "").strip()
        if not username:
            return [], ["GitHub DataSource is missing 'username' in config."]
        token = (config.get("token") or "").strip()
        raw_events = fetch_github_events(username=username, token=token)
        return self.parse(raw_events)
