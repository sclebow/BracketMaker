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
import json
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
ESPN_FBS_TEAMS_TEMPLATE = (
    "https://sports.core.api.espn.com/v2/sports/football/leagues/college-football/"
    "seasons/{season}/types/2/groups/80/teams?limit=500"
)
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


TEAM_NAME_ALIASES = {
    "miami (fl)": "Miami",
    "connecticut": "UConn",
    "umass": "Massachusetts",
    "appalachian state": "App State",
    "sam houston state": "Sam Houston",
    "north carolina state": "NC State",
    "san jose state": "San Jose St",
    "western michigan": "Western Mich",
    "missouri state": "Missouri St",
}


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


def fetch_json(url: str) -> dict:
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
        return json.loads(response.read().decode("utf-8", errors="replace"))


def normalize_team_name(name: str) -> str:
    lowered = name.lower().strip()
    lowered = lowered.replace("&", "and")
    lowered = lowered.replace("(", " ").replace(")", " ")
    return re.sub(r"[^a-z0-9]+", "", lowered)


def format_hex_color(value: str | None) -> str | None:
    if not value:
        return None
    raw = value.strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", raw):
        return None
    return f"#{raw.upper()}"


def is_too_light(color: str) -> bool:
    red = int(color[1:3], 16)
    green = int(color[3:5], 16)
    blue = int(color[5:7], 16)
    # Relative luminance approximation for readability on white background.
    luminance = (0.2126 * red) + (0.7152 * green) + (0.0722 * blue)
    return luminance > 205


def fetch_school_colors(season: int) -> dict[str, str]:
    index_url = ESPN_FBS_TEAMS_TEMPLATE.format(season=season)
    index_payload = fetch_json(index_url)
    items = index_payload.get("items", [])

    colors_by_name: dict[str, str] = {}
    for item in items:
        ref = item.get("$ref")
        if not ref:
            continue
        team_url = ref.replace("http://", "https://")
        team_payload = fetch_json(team_url)

        primary = format_hex_color(team_payload.get("color"))
        alternate = format_hex_color(team_payload.get("alternateColor"))
        chosen = primary or alternate
        if not chosen:
            continue
        if is_too_light(chosen) and alternate and not is_too_light(alternate):
            chosen = alternate

        for field in (
            "displayName",
            "shortDisplayName",
            "location",
            "name",
            "abbreviation",
        ):
            value = team_payload.get(field)
            if not value:
                continue
            colors_by_name[normalize_team_name(str(value))] = chosen

    return colors_by_name


def resolve_team_color(team_name: str, colors_by_name: dict[str, str]) -> str:
    aliased = TEAM_NAME_ALIASES.get(team_name.lower(), team_name)
    normalized = normalize_team_name(aliased)
    return colors_by_name.get(normalized, "#111111")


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


def build_bracket(team_names: list[str]) -> Bracket:
    return Bracket(team_names)


def _is_bye(team_name: str, bracket: Bracket) -> bool:
    return team_name == ("-" * bracket.max)


def _pick_higher_seed(team_a: str, team_b: str, seed_by_team: dict[str, int], bracket: Bracket) -> str:
    if _is_bye(team_a, bracket) and _is_bye(team_b, bracket):
        return team_a
    if _is_bye(team_a, bracket):
        return team_b
    if _is_bye(team_b, bracket):
        return team_a

    seed_a = seed_by_team.get(team_a, 10**9)
    seed_b = seed_by_team.get(team_b, 10**9)
    return team_a if seed_a <= seed_b else team_b


def auto_fill_bracket_higher_seed_wins(bracket: Bracket, seed_by_team: dict[str, int]) -> None:
    for round_index in range(1, len(bracket.rounds)):
        previous_round = bracket.rounds[round_index - 1]
        current_round = bracket.rounds[round_index]
        for matchup_index in range(len(current_round)):
            team_a = previous_round[2 * matchup_index]
            team_b = previous_round[(2 * matchup_index) + 1]
            winner = _pick_higher_seed(team_a, team_b, seed_by_team, bracket)
            current_round[matchup_index] = winner


def _escape_xml(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def save_bracket_svg(bracket: Bracket, output_path: str, team_colors: dict[str, str] | None = None) -> None:
    slot_count = len(bracket.rounds[0])
    round_count = len(bracket.rounds)

    x_margin = 20
    y_margin = 20
    label_width = 170
    round_spacing = 140
    slot_spacing = 22
    branch_len = 18

    width = x_margin + label_width + (round_count * round_spacing) + 80
    height = y_margin * 2 + max(1, slot_count - 1) * slot_spacing + 30

    slot_y = [y_margin + (idx * slot_spacing) for idx in range(slot_count)]
    lines: list[str] = []
    text_backgrounds: list[str] = []
    texts: list[str] = []

    for round_idx, teams in enumerate(bracket.rounds):
        if round_idx == 0:
            text_x = x_margin
        else:
            text_x = x_margin + label_width + (round_idx * round_spacing) + 6

        group_size = 2**round_idx
        for idx, team in enumerate(teams):
            team_text = "BYE" if _is_bye(team, bracket) else team
            start = idx * group_size
            text_y = (sum(slot_y[start : start + group_size]) / group_size) + 4
            text_color = (
                "#777777" if team_text == "BYE" else (team_colors or {}).get(team_text, "#111111")
            )

            # Draw an opaque white backing box behind each label for readability.
            text_width = max(18, len(team_text) * 6.2)
            rect_x = text_x - 2
            rect_y = text_y - 11
            rect_w = text_width + 4
            rect_h = 14
            text_backgrounds.append(
                f'<rect x="{rect_x:.2f}" y="{rect_y:.2f}" width="{rect_w:.2f}" '
                f'height="{rect_h:.2f}" fill="#FFFFFF" stroke="none" />'
            )

            texts.append(
                f'<text x="{text_x}" y="{text_y:.2f}" fill="{text_color}" '
                f'font-family="Arial, sans-serif" font-size="11">{_escape_xml(team_text)}</text>'
            )

    for round_idx in range(round_count - 1):
        group_size = 2 ** round_idx
        match_count = slot_count // (2 ** (round_idx + 1))
        x0 = x_margin + label_width + round_idx * round_spacing
        x_mid = x0 + branch_len
        x_next = x_margin + label_width + (round_idx + 1) * round_spacing

        for match_idx in range(match_count):
            start = match_idx * 2 * group_size
            y1 = sum(slot_y[start : start + group_size]) / group_size
            y2 = sum(slot_y[start + group_size : start + (2 * group_size)]) / group_size
            yw = (y1 + y2) / 2

            lines.append(f'<line x1="{x0}" y1="{y1:.2f}" x2="{x_mid}" y2="{y1:.2f}" />')
            lines.append(f'<line x1="{x0}" y1="{y2:.2f}" x2="{x_mid}" y2="{y2:.2f}" />')
            lines.append(f'<line x1="{x_mid}" y1="{y1:.2f}" x2="{x_mid}" y2="{y2:.2f}" />')
            lines.append(f'<line x1="{x_mid}" y1="{yw:.2f}" x2="{x_next}" y2="{yw:.2f}" />')

    svg = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect x="0" y="0" width="100%" height="100%" fill="white"/>',
        '<g stroke="#222" stroke-width="1" fill="none">',
        *lines,
        '</g>',
        '<g>',
        *text_backgrounds,
        '</g>',
        '<g>',
        *texts,
        '</g>',
        '</svg>',
    ]

    with open(output_path, "w", encoding="utf-8") as file:
        file.write("\n".join(svg))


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
    parser.add_argument(
        "--svg-output",
        default=None,
        help="Optional output path to save bracket as SVG.",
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
    seed_by_team = {team.name: seed for seed, team in enumerate(ranked, start=1)}
    bracket = build_bracket([t.name for t in ranked])
    auto_fill_bracket_higher_seed_wins(bracket, seed_by_team)

    print("\n=== BracketMaker Viewer Output (Higher Seed Always Wins) ===")
    bracket.show()

    if args.svg_output:
        team_colors: dict[str, str] = {}
        try:
            colors_by_name = fetch_school_colors(args.season)
            team_colors = {
                team.name: resolve_team_color(team.name, colors_by_name) for team in ranked
            }
        except URLError as exc:
            print(
                f"\nWarning: Could not fetch school colors ({exc}). SVG will use default text color.",
                file=sys.stderr,
            )

        save_bracket_svg(bracket, args.svg_output, team_colors=team_colors)
        print(f"\nSaved SVG bracket to: {args.svg_output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
