#!/usr/bin/env python3
"""
Generate a pure-black monochrome Systems Telemetry SVG dashboard
for parth-to-syntax using GitHub GraphQL + REST APIs (stdlib only).
"""

import json
import os
import urllib.request
from datetime import datetime, timezone

USERNAME = os.environ.get("GITHUB_ACTOR", "parth-to-syntax")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
OUTPUT_PATH = os.environ.get("OUTPUT_PATH", "assets/telemetry-dashboard.svg")

GRAPHQL_QUERY = """
query($login: String!) {
  user(login: $login) {
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false) {
      totalCount
      nodes {
        languages(first: 6, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node {
              name
            }
          }
        }
      }
    }
    contributionsCollection {
      totalCommitContributions
      totalPullRequestContributions
      totalIssueContributions
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
          }
        }
      }
    }
  }
}
"""


def github_graphql(query: str, variables: dict) -> dict:
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": variables}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Content-Type": "application/json",
            "User-Agent": "parth-telemetry-bot",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
        if "errors" in payload:
            raise RuntimeError(f"GraphQL error: {payload['errors']}")
        return payload["data"]


def fetch_active_hours(login: str) -> list[int]:
    """Return 24-bin UTC hour histogram from recent public PushEvents."""
    hours = [0] * 24
    try:
        req = urllib.request.Request(
            f"https://api.github.com/users/{login}/events/public?per_page=100",
            headers={
                "Authorization": f"Bearer {TOKEN}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "parth-telemetry-bot",
            },
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            events = json.loads(resp.read().decode("utf-8"))
        for ev in events:
            if ev.get("type") == "PushEvent":
                ts = ev.get("created_at", "")
                if len(ts) >= 13:
                    hour = int(ts[11:13])
                    count = ev.get("payload", {}).get("size", 1) or 1
                    hours[hour] += count
    except Exception:
        pass
    return hours


def compute_streaks(days: list[dict]) -> tuple[int, int]:
    """Compute (current_streak, longest_streak) from ordered contribution days."""
    longest = 0
    run = 0
    for d in days:
        if d["contributionCount"] > 0:
            run += 1
            longest = max(longest, run)
        else:
            run = 0

    current = 0
    # Allow today to be 0 without breaking an active streak
    idx = len(days) - 1
    if idx >= 0 and days[idx]["contributionCount"] == 0:
        idx -= 1
    while idx >= 0 and days[idx]["contributionCount"] > 0:
        current += 1
        idx -= 1
    return current, longest


def xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def render_svg(data: dict, hours: list[int]) -> str:
    user = data["user"]
    contrib = user["contributionsCollection"]
    cal = contrib["contributionCalendar"]
    total_contrib = cal["totalContributions"]
    commits = contrib["totalCommitContributions"]
    prs = contrib["totalPullRequestContributions"]
    repos = user["repositories"]["totalCount"]

    weeks = cal["weeks"]
    all_days = [d for w in weeks for d in w["contributionDays"]]
    cur_streak, max_streak = compute_streaks(all_days)

    # Weekly totals for waveform
    weekly_totals = [sum(d["contributionCount"] for d in w["contributionDays"]) for w in weeks]
    max_week = max(weekly_totals) if weekly_totals else 1
    max_week = max(max_week, 1)

    # Language bytes (exclude HTML/CSS)
    excluded = {"html", "css", "scss", "less"}
    lang_totals: dict[str, int] = {}
    for repo in user["repositories"]["nodes"]:
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            if name.lower() in excluded:
                continue
            lang_totals[name] = lang_totals.get(name, 0) + edge["size"]

    top_langs = sorted(lang_totals.items(), key=lambda x: x[1], reverse=True)[:5]
    total_bytes = sum(v for _, v in top_langs) or 1

    # Waveform polyline & area path (x: 40..860, y: 185..275)
    wf_x0, wf_w = 40, 820
    wf_y_base, wf_h = 275, 85
    n_w = max(len(weekly_totals) - 1, 1)
    pts = []
    for i, val in enumerate(weekly_totals):
        x = wf_x0 + (i / n_w) * wf_w
        y = wf_y_base - (val / max_week) * wf_h
        pts.append(f"{x:.1f},{y:.1f}")
    polyline = " ".join(pts)
    area_path = f"M {wf_x0:.1f},{wf_y_base:.1f} L " + " L ".join(pts) + f" L {wf_x0 + wf_w:.1f},{wf_y_base:.1f} Z"

    # Heatmap micro-matrix (52 cols x 7 rows)
    hm_x0, hm_y0, cell, gap = 40, 294, 13.7, 2
    hm_rects = []
    for w_idx, w in enumerate(weeks[-52:]):
        for d_idx, d in enumerate(w["contributionDays"]):
            c = d["contributionCount"]
            if c == 0:
                fill = "#0D0D0D"
            elif c <= 2:
                fill = "#2E2E2E"
            elif c <= 5:
                fill = "#666666"
            elif c <= 9:
                fill = "#B3B3B3"
            else:
                fill = "#FFFFFF"
            x = hm_x0 + w_idx * (cell + gap)
            y = hm_y0 + d_idx * (cell + gap)
            hm_rects.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{cell:.1f}" height="{cell:.1f}" rx="2" fill="{fill}"/>')

    # Active hours histogram (x: 40..430, y: 452..512)
    max_hr = max(hours) if any(hours) else 1
    hr_bars = []
    bar_w, bar_gap = 13.5, 2.8
    for h_idx, h_val in enumerate(hours):
        bh = max(2.0, (h_val / max_hr) * 56.0) if h_val > 0 else 2.0
        x = 40 + h_idx * (bar_w + bar_gap)
        y = 510 - bh
        fill = "#FFFFFF" if h_val == max_hr and h_val > 0 else ("#8C8C8C" if h_val > 0 else "#1F1F1F")
        hr_bars.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" rx="1.5" fill="{fill}"/>')

    # Language distribution bar + legend (x: 470..860)
    shades = ["#FFFFFF", "#CCCCCC", "#999999", "#666666", "#3D3D3D"]
    lang_segs = []
    lang_labels = []
    lx = 470.0
    bar_total_w = 390.0
    for idx, (name, size) in enumerate(top_langs):
        pct = (size / total_bytes) * 100.0
        sw = max(4.0, (size / total_bytes) * bar_total_w)
        shade = shades[idx % len(shades)]
        lang_segs.append(f'<rect x="{lx:.1f}" y="454" width="{sw:.1f}" height="10" fill="{shade}"/>')
        lx += sw
        ly = 486 + (idx // 2) * 18
        col_x = 470 if idx % 2 == 0 else 665
        lang_labels.append(
            f'<rect x="{col_x}" y="{ly - 8}" width="8" height="8" rx="1.5" fill="{shade}"/>'
            f'<text x="{col_x + 14}" y="{ly}" fill="#D4D4D4" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="11">{xml_escape(name)}</text>'
            f'<text x="{col_x + 165}" y="{ly}" text-anchor="end" fill="#737373" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="11">{pct:.1f}%</text>'
        )

    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="900" height="545" viewBox="0 0 900 545" fill="none">
  <defs>
    <linearGradient id="wfGrad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.22"/>
      <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0.0"/>
    </linearGradient>
    <clipPath id="langClip">
      <rect x="470" y="454" width="390" height="10" rx="3"/>
    </clipPath>
  </defs>

  <!-- Outer frame -->
  <rect width="900" height="545" rx="10" fill="#000000"/>
  <rect x="0.5" y="0.5" width="899" height="544" rx="9.5" stroke="#262626"/>

  <!-- Top bar -->
  <rect x="0" y="0" width="900" height="42" rx="10" fill="#0A0A0A"/>
  <line x1="0" y1="42" x2="900" y2="42" stroke="#1F1F1F"/>
  <circle cx="24" cy="21" r="3.5" fill="#FFFFFF"/>
  <text x="38" y="25" fill="#FFFFFF" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="11" letter-spacing="1.8">TELEMETRY // {xml_escape(USERNAME.upper())}</text>
  <text x="860" y="25" text-anchor="end" fill="#737373" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="10.5">SYNC {now_utc}</text>

  <!-- KPI row -->
  <g transform="translate(40,62)">
    <rect width="193" height="72" rx="6" fill="#0A0A0A" stroke="#262626"/>
    <text x="16" y="24" fill="#737373" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="10" letter-spacing="1.2">CONTRIBUTIONS (1Y)</text>
    <text x="16" y="54" fill="#FFFFFF" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="24" font-weight="700">{total_contrib:,}</text>
  </g>
  <g transform="translate(249,62)">
    <rect width="193" height="72" rx="6" fill="#0A0A0A" stroke="#262626"/>
    <text x="16" y="24" fill="#737373" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="10" letter-spacing="1.2">COMMITS / PRS</text>
    <text x="16" y="54" fill="#FFFFFF" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="24" font-weight="700">{commits} <tspan fill="#525252" font-size="16">/</tspan> {prs}</text>
  </g>
  <g transform="translate(458,62)">
    <rect width="193" height="72" rx="6" fill="#0A0A0A" stroke="#262626"/>
    <text x="16" y="24" fill="#737373" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="10" letter-spacing="1.2">STREAK (CUR / MAX)</text>
    <text x="16" y="54" fill="#FFFFFF" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="24" font-weight="700">{cur_streak}d <tspan fill="#525252" font-size="16">/</tspan> {max_streak}d</text>
  </g>
  <g transform="translate(667,62)">
    <rect width="193" height="72" rx="6" fill="#0A0A0A" stroke="#262626"/>
    <text x="16" y="24" fill="#737373" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="10" letter-spacing="1.2">SOURCE REPOS</text>
    <text x="16" y="54" fill="#FFFFFF" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="24" font-weight="700">{repos}</text>
  </g>

  <!-- Waveform section -->
  <text x="40" y="166" fill="#A3A3A3" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="10.5" letter-spacing="1.4">CONTRIBUTION SIGNAL // 52-WEEK WAVEFORM</text>
  <text x="860" y="166" text-anchor="end" fill="#525252" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="10">PEAK {max_week}/WK</text>
  <g stroke="#141414" stroke-width="1">
    <line x1="40" y1="190" x2="860" y2="190"/>
    <line x1="40" y1="232" x2="860" y2="232"/>
    <line x1="40" y1="275" x2="860" y2="275"/>
  </g>
  <path d="{area_path}" fill="url(#wfGrad)"/>
  <polyline points="{polyline}" fill="none" stroke="#FFFFFF" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/>

  <!-- Heatmap matrix -->
  {''.join(hm_rects)}

  <!-- Divider -->
  <line x1="40" y1="418" x2="860" y2="418" stroke="#1A1A1A"/>

  <!-- Active hours histogram -->
  <text x="40" y="440" fill="#A3A3A3" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="10.5" letter-spacing="1.4">COMMIT CADENCE // 24H UTC</text>
  {''.join(hr_bars)}
  <text x="40" y="526" fill="#525252" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="9.5">00h</text>
  <text x="234" y="526" text-anchor="middle" fill="#525252" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="9.5">12h</text>
  <text x="429" y="526" text-anchor="end" fill="#525252" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="9.5">23h</text>

  <!-- Language distribution -->
  <text x="470" y="440" fill="#A3A3A3" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="10.5" letter-spacing="1.4">LANGUAGE MIX // EXCL. HTML &amp; CSS</text>
  <rect x="470" y="454" width="390" height="10" rx="3" fill="#141414"/>
  <g clip-path="url(#langClip)">
    {''.join(lang_segs)}
  </g>
  {''.join(lang_labels)}
</svg>
"""


def main() -> None:
    if not TOKEN:
        raise SystemExit("GITHUB_TOKEN is required.")
    data = github_graphql(GRAPHQL_QUERY, {"login": USERNAME})
    hours = fetch_active_hours(USERNAME)
    svg = render_svg(data, hours)
    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        f.write(svg)
    print(f"Wrote telemetry dashboard to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
