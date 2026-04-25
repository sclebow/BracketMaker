#!/usr/bin/env python3
"""Build a 138-team college football bracket using public ratings and BracketMaker.

This script:
1. Pulls FBS team ratings from Warren Nolan ELO.
2. Produces a strongest-to-weakest ranking.
3. Ensures exactly 138 teams by adding configured transition teams if needed.
4. Uses the BracketMaker package to create and display a 138-team bracket.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from html import unescape
from typing import Iterable
from urllib.error import URLError
from urllib.request import Request, urlopen

try:
    from bracket.bracket import Bracket
except ImportError as exc:  # pragma: no cover - environment/package issue
    raise SystemExit(
        "Could not import BracketMaker package. Install with: pip install BracketMaker"
    ) from exc

ELO_URL_TEMPLATE = "https://www.warrennolan.com/fbs/{season}/elo"
TARGET_TEAM_COUNT = 138
# If the live source has fewer than 138 teams, use these additions as the final seeds.
DEFAULT_SUPPLEMENT_TEAMS = [
    "Sacramento State",
    "Tarleton State",
]


@dataclass(frozen=True)
class TeamRating:
    name: str
    rating: float


def fetch_html(url: str) -> str:
    request = Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0 Safari/537.36"
            )
        },
    )
    with urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", errors="replace")


def parse_warren_nolan_elo(html: str) -> list[TeamRating]:
    ratings: list[TeamRating] = []
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", html, flags=re.IGNORECASE | re.DOTALL)
    for row in rows:
        team_match = re.search(
            r'<div class="name-subcontainer">\s*<a[^>]*>([^<]+)</a>',
            row,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if not team_match:
            continue

        team_name = unescape(team_match.group(1)).strip()
        cells = [
            re.sub(r"<[^>]+>", "", cell).strip()
            for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.IGNORECASE | re.DOTALL)
        ]
        cells = [cell for cell in cells if cell]
        if len(cells) < 4:
            continue

        # Warren Nolan ELO table shape: [Team, Record, ELO, Rank, ...]
        try:
            elo = float(cells[2])
        except ValueError:
            continue

        ratings.append(TeamRating(name=team_name, rating=elo))

    # De-duplicate while keeping strongest seen value for safety.
    by_name: dict[str, float] = {}
    for team in ratings:
        best = by_name.get(team.name)
        if best is None or team.rating > best:
            by_name[team.name] = team.rating

    return [TeamRating(name=n, rating=r) for n, r in by_name.items()]


def seeded_teams(
    ratings: list[TeamRating],
    target_count: int,
    supplement_teams: Iterable[str],
) -> list[TeamRating]:
    ordered = sorted(ratings, key=lambda t: (-t.rating, t.name.lower()))

    if len(ordered) > target_count:
        return ordered[:target_count]

    if len(ordered) == target_count:
        return ordered

    existing = {t.name for t in ordered}
    min_rating = ordered[-1].rating if ordered else 0.0
    penalty = 1.0

    for extra_name in supplement_teams:
        if len(ordered) >= target_count:
            break
        if extra_name in existing:
            continue
        ordered.append(TeamRating(name=extra_name, rating=min_rating - penalty))
        existing.add(extra_name)
        penalty += 1.0

    if len(ordered) < target_count:
        raise ValueError(
            f"Only found {len(ordered)} teams after supplements; need {target_count}. "
            "Provide more supplement team names via --supplement-teams."
        )

    return ordered


def print_rankings(teams: list[TeamRating]) -> None:
    print("\n=== Strongest to Weakest (Seed List) ===")
    for idx, team in enumerate(teams, start=1):
        print(f"{idx:>3}. {team.name:<28} {team.rating:>7.1f}")


def build_bracket(team_names: list[str]) -> None:
    print("\n=== BracketMaker Viewer Output ===")
    bracket = Bracket(team_names)
    bracket.show()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a 138-team college football bracket with BracketMaker.",
    )
    parser.add_argument(
        "--season",
        type=int,
        default=2025,
        help="FBS season to fetch ratings from (default: 2025).",
    )
    parser.add_argument(
        "--target-count",
        type=int,
        default=TARGET_TEAM_COUNT,
        help="How many teams to seed into the bracket (default: 138).",
    )
    parser.add_argument(
        "--supplement-teams",
        nargs="*",
        default=DEFAULT_SUPPLEMENT_TEAMS,
        help=(
            "Extra teams to append if the live source has fewer than target count. "
            "Default: Sacramento State Tarleton State"
        ),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    url = ELO_URL_TEMPLATE.format(season=args.season)

    try:
        html = fetch_html(url)
    except URLError as exc:
        print(f"Failed to fetch ratings from {url}: {exc}", file=sys.stderr)
        return 1

    ratings = parse_warren_nolan_elo(html)
    if not ratings:
        print(
            "Could not parse any team ratings from the source page. "
            "The page structure may have changed.",
            file=sys.stderr,
        )
        return 1

    try:
        ranked = seeded_teams(
            ratings=ratings,
            target_count=args.target_count,
            supplement_teams=args.supplement_teams,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        f"Source teams parsed: {len(ratings)} | "
        f"Final seeded teams: {len(ranked)} | "
        f"Season: {args.season}"
    )
    if len(ratings) < args.target_count:
        print(
            "Note: Live source returned fewer than target; supplement teams were added "
            "as lowest seeds."
        )

    print_rankings(ranked)
    build_bracket([t.name for t in ranked])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
