"""How the draft board looks: controls, tables, tiers and chart styling. No data access, so it can be
tested without BigQuery. Colors live in assets/board.css and follow the system's light or dark setting."""

from html import escape

from dash import dash_table, dcc, html

POSITION_ORDER = ["QB", "RB", "WR", "TE", "K", "DEF"]
FLEX = ["RB", "WR", "TE"]
# Half the 3% used within a position (tier_gap_relative_threshold in dbt). Three positions in one list
# sit closer together, and at 3% everyone after the top eight lands in a single tier.
FLEX_TIER_GAP = 0.015
ALL = "All"

# Both pass 3:1 on the light and dark cards. Projected is also dashed, so color never carries it alone.
ACTUAL_COLOR = "#1f9d63"
PROJECTED_COLOR = "#d9742f"
GUIDE_COLOR = "#8a9098"
# Compared players, in the order picked. Orange and green are close for some color blind readers, so each
# line also has its own marker and dash.
COMPARE_STYLES = [("#3b7ddd", "circle", "solid"), ("#d9742f", "square", "dash"),
                  ("#1f9d63", "diamond", "dot"), ("#c2569a", "triangle-up", "dashdot")]  # fmt: skip


def order_positions(found):
    return sorted(found, key=lambda p: (POSITION_ORDER.index(p) if p in POSITION_ORDER else 99, p))


def positions_for(choice, positions):
    """The positions one chip stands for."""
    if choice == "Flex":
        return [p for p in positions if p in FLEX]
    return [choice] if choice in positions else list(positions)


def _number(name, col, spec):
    return {"name": name, "id": col, "type": "numeric", "format": {"specifier": spec}}


def board_columns(last_season):
    """Every Draft Board column, by the view that shows it. The identity columns are in all of them."""
    identity = [
        {"name": "Player", "id": "full_name"},
        {"name": "Pos", "id": "position_rank_display"},
        {"name": "Team", "id": "team"},
        _number("ADP", "avg_adp", ".1f"),
    ]
    injury, bye = {"name": "Injury", "id": "injury_status"}, _number("Bye", "bye_week", ".0f")
    views = {
        "Value": [
            _number("Tier", "position_tier", ".0f"),
            _number("Proj PPG", "projected_points", ".1f"),
            _number("VORP", "vorp", "+.1f"),
            _number("Expert rank", "avg_rank", ".1f"),
            _number("Landmine", "landmine_score", "+.1f"),
            injury,
            bye,
        ],
        "Role": [
            _number("Depth chart", "depth_chart_order", ".0f"),
            _number("Snap share", "trailing_snap_share_avg", ".0%"),
            {"name": "Handcuff for", "id": "handcuff_for"},
            _number("Pass block", "oline_avg_pass_block", ".1f"),
            _number("Run block", "oline_avg_run_block", ".1f"),
        ],
        "Risk and schedule": [
            injury,
            _number("Injury rate", "injury_rate", ".0%"),
            bye,
            _number("Schedule rank", "season_sos_rank", ".0f"),
        ],
        f"{last_season} season": [
            _number("PPG", "last_season_points_per_game", ".1f"),
            _number("Total", "last_season_total_points", ".1f"),
            _number("Swing", "last_season_points_stddev", ".1f"),
            _number("Vs projection", "last_season_avg_pts_vs_projected", "+.1f"),
        ],
    }
    everything = []
    for cols in views.values():
        everything += [c for c in cols if c not in everything]
    return {name: identity + cols for name, cols in {**views, "Everything": everything}.items()}


# What each column means, by column id. Shown when hovering a column name and in the Board's glossary.
HELP = {
    "position_rank_display": "Rank within the position by projected points.",
    "avg_adp": "Average draft position: the mean of Sleeper, ESPN and Fantasy Football Calculator, using whichever "
               "list the player. Near 1000 means almost nobody drafts him.",
    "position_tier": "Players at one position with similar projections. A new tier starts when a player projects more "
                     "than 3% below the one above.",
    "projected_points": "Projected points a game this season in your league's scoring, from Sleeper. Without a "
                        "projection, last season's points a game if he played at least 4 games.",
    "vorp": "Projected points a game above the best player at that position who would not start in this league. "
            "Use it to compare positions.",
    "avg_rank": "Average rank from Yahoo, FantasyPros, ESPN and Sleeper, using whichever rank the player.",
    "landmine_score": "Expert rank minus the median ADP. Plus means drafters take him earlier than experts would.",
    "injury_status": "Sleeper's injury label when the data was last loaded.",
    "bye_week": "The week his team does not play.",
    "depth_chart_order": "Place on his team's depth chart at the position. 1 is the starter.",
    "trailing_snap_share_avg": "Average share of the team's snaps over his last four games with snap data, even if "
                               "they were last season.",
    "handcuff_for": "The starter this running back would replace. Only for running backs second on the depth chart.",
    "oline_avg_pass_block": "Average Madden pass blocking rating of his team's five highest-rated linemen.",
    "oline_avg_run_block": "Average Madden run blocking rating of his team's five highest-rated linemen.",
    "injury_rate": "Games missed divided by his team's games, over the last three completed seasons. Any missed game "
                   "counts, not only injuries, so backups look worse than they are. Blank for rookies.",
    "season_sos_rank": "1 is the hardest schedule. For each opponent, we take the points a game it allowed to his "
                       "position over the last three seasons, average them over the season, and rank players at the "
                       "position. Teammates tie, and every player counts, so the last rank is well above 32.",
    "last_season_points_per_game": "Points a game last season, in games he played.",
    "last_season_total_points": "Total points last season.",
    "last_season_points_stddev": "Standard deviation of weekly points last season. Higher is less steady.",
    "last_season_avg_pts_vs_projected": "Points a game last season minus his projection. Plus means he beat it.",
    "positional_rank": "Rank within the position by total points that season.",
    "games_played": "Games with a stat line.",
    "total_actual_points": "Total points in your league's scoring.",
    "points_per_game": "Total points divided by games played.",
    "points_stddev": "Standard deviation of weekly points. Higher is less steady.",
    "actual_points": "Points scored that week in your league's scoring.",
    "snap_share": "Share of the team's snaps he played.",
    "lasts_next": "Chance he is still there at this pick, your next turn.",
    "lasts_after": "Chance he is still there at this pick, your turn after next.",
    "ppg_range": "Lowest to highest projected points a game in the tier.",
    "availability": "Players still available, out of the tier's total.",
}  # fmt: skip


def glossary(columns):
    return html.Details(
        [html.Summary("What the columns mean"),
         html.Dl([html.Div([html.Dt(c["name"]), html.Dd(HELP[c["id"]])]) for c in columns if c["id"] in HELP])],
        className="words",
    )  # fmt: skip


def field(label, control, className=""):
    attrs = {"htmlFor": control.id} if isinstance(control, dcc.Dropdown) else {}
    name = html.Label(label, **attrs) if attrs else html.Div(label, className="label")
    return html.Div([name, control], className=f"field {className}")


def chips(id, options, value):
    return dcc.RadioItems(id=id, options=options, value=value, className="chips", inline=True)


def position_chips(id, positions):
    return field("Position", chips(id, [ALL, *positions, "Flex"], ALL))


def check(id, label, value, on=False):
    return html.Div(
        dcc.Checklist(id=id, options=[{"label": label, "value": value}], value=[value] if on else [], className="check"),
        className="field",
    )


def card(*children, title=None, note=None, **kw):
    head = ([html.H2(title)] if title else []) + ([html.P(note, className="soft small")] if note else [])
    return html.Section([*head, *children], className="card", **kw)


_CELL = {
    "fontFamily": "Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif", "fontSize": "14px", "padding": "10px 12px", "backgroundColor": "var(--card)",
    "color": "var(--ink)", "border": "none", "borderBottom": "1px solid var(--line)", "textAlign": "right",
    "height": "44px", "whiteSpace": "nowrap",
}  # fmt: skip
_HEADER = {"fontWeight": "500", "color": "var(--soft)", "fontSize": "14px", "justifyContent": "flex-end"}
_SELECTED = {
    "if": {"state": "active"}, "backgroundColor": "var(--uptint)", "border": "none",
    "borderBottom": "1px solid var(--line)",
}  # fmt: skip


def table(id, columns, *, links=False, sort=True, conditional=(), max_height="75vh", help=None, **kw):
    """A table with text on the left, numbers on the right, and a header that stays in view. Hovering a
    column name shows its HELP; `help` replaces entries that mean something else in this table."""
    text = ["full_name", *(c["id"] for c in columns if c.get("type") != "numeric")]
    text += ["handcuff_for", "injury_status"]
    left = [{"if": {"column_id": c}, "textAlign": "left"} for c in dict.fromkeys(text)]
    name = [{"if": {"column_id": "full_name"}, "fontWeight": "600", "cursor": "pointer" if links else "default"}]
    if "filter_action" in kw:
        kw.setdefault("filter_options", {"case": "insensitive", "placeholder_text": "Filter"})
    return html.Div(
        dash_table.DataTable(
            id=id, columns=columns, sort_action="native" if sort else "none",
            style_table={"overflowX": "auto", "overflowY": "auto", "maxHeight": max_height},
            style_cell=_CELL, style_header=_HEADER, style_as_list_view=True,
            style_filter={"backgroundColor": "var(--card)", "color": "var(--ink)"},
            style_cell_conditional=left,
            style_header_conditional=[{**c, "justifyContent": "flex-start"} for c in left],
            # all of HELP, since some tables change columns later
            tooltip_header={**HELP, **(help or {})}, tooltip_delay=250, tooltip_duration=None,
            style_data_conditional=[*name, _SELECTED, *conditional], **kw,
        ),
        className="table links" if links else "table",
    )  # fmt: skip


def flex_tiers(board, gap=FLEX_TIER_GAP):
    """RB, WR and TE ranked together by projected points, with tiers that run across positions. Same rule
    as fct_draft_board: a new tier starts when a player projects more than `gap` below the one above."""
    df = board[board["position"].isin(FLEX) & board["projected_points"].notna()]
    df = df.sort_values(["projected_points", "position_rank"], ascending=[False, True], kind="stable")
    above = df["projected_points"].shift()
    return df.assign(
        label=df["position"] + df["position_rank"].astype(int).astype(str),
        position_tier=((above - df["projected_points"]) / above > gap).cumsum() + 1,
        position_rank=range(1, len(df) + 1),
    )


def tier_list(players):
    """One row per tier, best first. Bars start at zero and share one scale. A `label` column, when there
    is one, follows the name."""
    top = players["projected_points"].max()
    rows = []

    def tag(p):
        return [html.Span(f" {p.label}", className="soft small")] if hasattr(p, "label") else []

    for tier, group in players.groupby("position_tier", sort=True):
        lo, hi = group["projected_points"].min(), group["projected_points"].max()
        span = f"{hi:.1f}" if f"{lo:.1f}" == f"{hi:.1f}" else f"{lo:.1f} to {hi:.1f}"
        buttons = [
            html.Button(
                [html.Span([p.full_name, *tag(p)]), html.Span(f"{p.projected_points:.1f}")],
                id={"type": "tier-player", "index": p.full_name}, className="tp", title=p.full_name,
                style={"--v": round(max(p.projected_points, 0) / top, 3) if top > 0 else 0},
            )
            for p in group.sort_values("position_rank").itertuples()
        ]  # fmt: skip
        head = html.Div([html.H3(f"Tier {int(tier)}"), html.P(f"{span} a game", className="soft small")])
        rows.append(html.Div([head, html.Div(buttons, className="tier-players")], className="tier"))
    return rows


def _week_chart(weeks, width=300, height=72):
    """Actual points as bars from zero, projected points as a dashed line. A week he missed has no bar."""
    last = max(int(weeks["week"].max()), 17)
    top = max(weeks[["actual_points", "projected_points"]].max().max(), 1)
    step = width / last
    y = lambda v: height - max(v, 0) / top * (height - 4)
    bars, runs, before = [], [], None
    for w in weeks.sort_values("week").itertuples():
        x = (w.week - 1) * step
        if w.actual_points == w.actual_points:
            bars.append(f'<rect class="act" x="{x + 1.5:.1f}" y="{y(w.actual_points):.1f}" width="{step - 3:.1f}" '
                        f'height="{height - y(w.actual_points):.1f}" rx="2"/>')
        if w.projected_points == w.projected_points:
            if before != w.week - 1:
                runs.append([])
            runs[-1].append(f"{x + step / 2:.1f},{y(w.projected_points):.1f}")
            before = w.week
    lines = [f'<polyline class="proj" points="{" ".join(r)}"/>' for r in runs]
    ticks = [f'<text x="{(n - 0.5) * step:.1f}" y="{height + 15}">{n}</text>' for n in (1, 5, 9, 13, 17)]
    return (f'<svg viewBox="0 0 {width} {height + 18}" aria-hidden="true">'
            f'<line class="base" x1="0" x2="{width}" y1="{height}" y2="{height}"/>{"".join(bars + lines + ticks)}</svg>')


def _season_chart(seasons, season, width=300, height=44):
    """Up to five seasons, the latest ones unless `season` is older. The others are faded."""
    older = int((seasons["season"] < season).sum())
    start = min(older, max(len(seasons) - 5, 0))
    seasons = seasons.iloc[start : start + 5]
    top = max(seasons["points_per_game"].max(), 1)
    step = width / 5
    out = []
    for i, s in enumerate(seasons.itertuples()):
        h = max(s.points_per_game, 0) / top * height
        mid = i * step + step / 2
        on = "" if s.season == season else " off"
        out.append(f'<rect class="act{on}" x="{mid - 14:.1f}" y="{16 + height - h:.1f}" width="28" height="{h:.1f}" rx="3"/>'
                   f'<text class="val" x="{mid:.1f}" y="{11 + height - h:.1f}">{s.points_per_game:.1f}</text>'
                   f'<text class="yr{on}" x="{mid:.1f}" y="{height + 31}">{int(s.season)}</text>'
                   f'<text class="tm{on}" x="{mid:.1f}" y="{height + 45}">{escape(s.team)}</text>')
    return f'<svg viewBox="0 0 {width} {height + 49}" aria-hidden="true">{"".join(out)}</svg>'


def player_card(name, position, team, season, weeks, seasons):
    """The card shown when hovering a player's name, as HTML. `team` is his team today, `weeks` his
    season by week, `seasons` his stats and team for each season he played, oldest first. hover.js reads the
    seasons to step through them."""
    now = seasons[seasons["season"] == season]
    then = now.iloc[0]["team"] if len(now) else team
    if team and then.split("/")[-1] != team:
        then += f" (now {team})"
    years = sorted({int(season), *(int(y) for y in seasons["season"])})
    out = [f"<div data-season='{season}' data-seasons='{','.join(map(str, years))}'>",
           f"<h3>{escape(name)}</h3><p class='soft small'>{escape(', '.join(x for x in (position, then) if x))}</p>"]
    if now.empty:
        out.append(f"<p class='gap'>No games played in {season}.</p>")
    else:
        s = now.iloc[0]
        items = [("Points a game", f"{s['points_per_game']:.1f}"), (f"{position} rank", f"{s['positional_rank']:.0f}"),
                 ("Games", f"{s['games_played']:.0f}")]
        if s["points_stddev"] == s["points_stddev"]:
            items.append(("Swing", f"{s['points_stddev']:.1f}"))
        out.append("<dl>" + "".join(f"<div><dt>{escape(k)}</dt><dd>{v}</dd></div>" for k, v in items) + "</dl>")
    if weeks[["actual_points", "projected_points"]].notna().any().any():
        key = "<span class='key'>Projected</span>" if weeks["projected_points"].notna().any() else ""
        out.append(f"<h4><span>{season} points by week</span>{key}</h4>{_week_chart(weeks)}")
    if len(seasons) > 1:
        out.append("<h4><span>Points a game by season</span><span>\u2190 \u2192 change year</span></h4>"
                   + _season_chart(seasons, season))
    return "".join([*out, "</div>"])


# (label, key, format, which end is best). No best where a comparison would mislead: ranks and schedules are
# within one position, and a high scorer usually swings more.
DRAFT_ROWS = [
    ("Position rank", "position_rank_display", "", None), ("ADP", "avg_adp", ".1f", None),
    ("Tier", "position_tier", ".0f", None), ("Projected points a game", "projected_points", ".1f", max),
    ("VORP", "vorp", "+.1f", max), ("Expert rank", "avg_rank", ".1f", min),
    ("Landmine", "landmine_score", "+.1f", None), ("Injury rate", "injury_rate", ".0%", min),
    ("Schedule rank", "season_sos_rank", ".0f", None), ("Bye", "bye_week", ".0f", None),
]  # fmt: skip
SEASON_ROWS = [
    ("Team", "team", "", None), ("Position rank", "positional_rank", ".0f", None),
    ("Points a game", "points_per_game", ".1f", max), ("Total points", "total_actual_points", ".1f", max),
    ("Games", "games_played", ".0f", max), ("Points a game vs projection", "vs_projection", "+.1f", max),
    ("Best week", "best_week", ".1f", max), ("Worst week", "worst_week", ".1f", max),
    ("Swing", "points_stddev", ".1f", None),
]  # fmt: skip


def _missing(v):
    return v is None or v != v or str(v) == "<NA>"


def comparison(players, season, draft_season):
    """Players side by side. Each is a dict: name, about, `draft` (his board row, or empty) and `season` (his
    stats that season, or empty). The best number in a row is marked when players differ."""

    def rows(title, specs, part):
        out = [html.Tr(html.Th(title, colSpan=len(players) + 1, scope="colgroup"), className="part")]
        for label, key, spec, best in specs:
            values = [None if _missing(p[part].get(key)) else p[part][key] for p in players]
            shown = [format(v, spec) if v is not None else "\u2013" for v in values]
            known = [v for v in values if v is not None]
            top = format(best(known), spec) if best and len(set(shown) - {"\u2013"}) > 1 else None
            out.append(html.Tr([
                html.Th(label, scope="row", title=HELP.get(key)),
                *(html.Td(s, className="best" if top is not None and s == top else None) for s in shown),
            ]))  # fmt: skip
        return out

    head = [
        html.Th([html.Span(className="dot", style={"background": color}), p["name"],
                 html.Span(p["about"], className="soft small")], scope="col")
        for p, (color, _, _) in zip(players, COMPARE_STYLES)
    ]  # fmt: skip
    return html.Div(
        html.Table([
            html.Thead(html.Tr([html.Td(), *head])),
            html.Tbody(rows(f"{draft_season} draft outlook", DRAFT_ROWS, "draft")
                       + rows(f"{season} season", SEASON_ROWS, "season")),
        ], className="versus"),
        className="versus-scroll", tabIndex=0, role="region", **{"aria-label": "Player comparison"},
    )  # fmt: skip


def picks_so_far(picks):
    """Picks already made, newest first. Sleeper lists keepers from the start, at the later round they
    cost, so those wait until the draft reaches them."""
    last = max((p.get("pick_no") or 0 for p in picks if not p.get("is_keeper")), default=0)
    made = [p for p in picks if (p.get("pick_no") or 0) <= last]
    return sorted(made, key=lambda p: -(p.get("pick_no") or 0))


def stats(items):
    return html.Dl([html.Div([html.Dt(k), html.Dd(v)]) for k, v in items], className="stats")


def style_figure(fig, height=320, **layout):
    """Transparent, no toolbar gestures. Text and grid colors come from board.css."""
    fig.update_layout(
        template="none", height=height, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font={"family": "Inter, -apple-system, Segoe UI, sans-serif", "size": 13},
        margin={"t": 36, "b": 44, "l": 44, "r": 12},
        legend={"orientation": "h", "x": 0, "y": 1.02, "yanchor": "bottom"},
        hoverlabel={"bgcolor": "#23262a", "bordercolor": "#23262a", "font": {"color": "#f3f4f5"}},
        **layout,
    )  # fmt: skip
    fig.update_xaxes(fixedrange=True, showgrid=False)
    fig.update_yaxes(fixedrange=True, gridwidth=1)
    return fig


def graph(id, height=320):
    # The height must match style_figure's: a responsive chart shrinks to nothing without it
    return dcc.Graph(id=id, config={"displayModeBar": False, "responsive": True}, style={"height": f"{height}px"})
