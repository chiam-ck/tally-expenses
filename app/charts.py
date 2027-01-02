"""Dependency-free SVG chart builders (server-rendered, themeable, offline-safe).

Each function returns an SVG string with a viewBox so it scales to its container
width via CSS. Colours are passed in so the templates control the palette.
"""
from __future__ import annotations

import math
from decimal import Decimal

# Chart-friendly palette derived from the app accent (#3b82f6) + complements.
SERIES = [
    "#3b82f6", "#22d3ee", "#a78bfa", "#34d399", "#f59e0b",
    "#f87171", "#ec4899", "#84cc16", "#fbbf24", "#60a5fa",
]


def _f(n) -> float:
    return float(Decimal(str(n or 0)))


def _money(n) -> str:
    return f"{Decimal(str(n or 0)):,.0f}"


def _empty(width: int, height: int, label: str = "No data yet") -> str:
    return (
        f'<svg viewBox="0 0 {width} {height}" class="chart" role="img" '
        f'preserveAspectRatio="xMidYMid meet">'
        f'<text x="{width/2}" y="{height/2}" class="chart-empty" '
        f'text-anchor="middle" dominant-baseline="middle">{label}</text></svg>'
    )


# ── line / area: liquid-cash trend ────────────────────────────────────────────

def line_chart(points: list[tuple[str, float]], width: int = 760, height: int = 220,
               pad_x: int = 16, pad_y: int = 22, color: str = "#3b82f6",
               grad_id: str = "nwgrad") -> str:
    pts = [(lbl, _f(v)) for lbl, v in points]
    if not pts:
        return _empty(width, height)

    values = [v for _, v in pts]
    vmin, vmax = min(values), max(values)
    span = (vmax - vmin) or (abs(vmax) or 1)
    # pad the value range a little so the line isn't glued to the edges
    vmin -= span * 0.12
    vmax += span * 0.12
    vrange = (vmax - vmin) or 1

    plot_w = width - 2 * pad_x
    plot_h = height - 2 * pad_y
    n = len(pts)

    def x(i: int) -> float:
        return pad_x + (plot_w * (i / (n - 1)) if n > 1 else plot_w / 2)

    def y(v: float) -> float:
        return pad_y + plot_h * (1 - (v - vmin) / vrange)

    coords = [(x(i), y(v)) for i, (_, v) in enumerate(pts)]
    line_pts = " ".join(f"{px:.1f},{py:.1f}" for px, py in coords)
    area = (f"M {coords[0][0]:.1f},{height - pad_y:.1f} "
            + " ".join(f"L {px:.1f},{py:.1f}" for px, py in coords)
            + f" L {coords[-1][0]:.1f},{height - pad_y:.1f} Z")

    # subtle horizontal gridlines (min / mid / max)
    grid = ""
    for frac in (0.0, 0.5, 1.0):
        gy = pad_y + plot_h * frac
        grid += f'<line x1="{pad_x}" y1="{gy:.1f}" x2="{width - pad_x}" y2="{gy:.1f}" class="chart-grid"/>'

    dots = "".join(
        f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{3.5 if i == n-1 else 2.2}" '
        f'fill="{color}" class="{ "chart-dot-last" if i == n-1 else "chart-dot" }"/>'
        for i, (px, py) in enumerate(coords)
    )

    # axis labels: max/min on the left, first/last date on the bottom
    lbl_max = f'<text x="{pad_x}" y="{pad_y - 6}" class="chart-axis">{_money(vmax - span*0.12)}</text>'
    lbl_min = f'<text x="{pad_x}" y="{height - 6}" class="chart-axis">{_money(vmin + span*0.12)}</text>'
    lbl_first = f'<text x="{pad_x}" y="{height - 6}" class="chart-axis" text-anchor="start">{pts[0][0]}</text>'
    lbl_last = f'<text x="{width - pad_x}" y="{height - 6}" class="chart-axis" text-anchor="end">{pts[-1][0]}</text>'
    last_val = f'<text x="{coords[-1][0]-4:.1f}" y="{coords[-1][1]-9:.1f}" class="chart-axis chart-value" text-anchor="end">{_money(values[-1])}</text>'

    return (
        f'<svg viewBox="0 0 {width} {height}" class="chart" role="img" '
        f'preserveAspectRatio="xMidYMid meet">'
        f'<defs><linearGradient id="{grad_id}" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0%" stop-color="{color}" stop-opacity="0.35"/>'
        f'<stop offset="100%" stop-color="{color}" stop-opacity="0.02"/>'
        f'</linearGradient></defs>'
        f'{grid}'
        f'<path d="{area}" fill="url(#{grad_id})"/>'
        f'<polyline points="{line_pts}" fill="none" stroke="{color}" '
        f'stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>'
        f'{dots}{lbl_first}{lbl_last}{last_val}'
        f'</svg>'
    )


# ── comparison line chart: current vs previous period ─────────────────────────

def comparison_line_chart(current: list,
                          previous: list,
                          width: int = 760, height: int = 220,
                          pad_x: int = 16, pad_y: int = 22,
                          cur_color: str = "#3b82f6", prev_color: str = "#94a3b8",
                          cur_label: str = "Last 30 days",
                          prev_label: str = "Previous 30 days") -> str:
    """Two-line overlay. Each series is a 30-slot list of (label, value) or None.
    X positioning uses the slot index so both windows align perfectly;
    None slots are skipped (gaps in the line)."""
    # Build index-labelled points, skipping None slots
    def _build(series):
        out = []
        for i, slot in enumerate(series):
            if slot is not None:
                out.append((i, slot[0], _f(slot[1])))
        return out
    pts_c = _build(current)
    pts_p = _build(previous)
    if not pts_c and not pts_p:
        return _empty(width, height)

    # Union value range so both lines share the same scale
    all_vals = [v for _, _, v in pts_c] + [v for _, _, v in pts_p]
    vmin, vmax = min(all_vals), max(all_vals)
    span = (vmax - vmin) or (abs(vmax) or 1)
    vmin -= span * 0.12
    vmax += span * 0.12
    vrange = (vmax - vmin) or 1

    plot_w = width - 2 * pad_x
    plot_h = height - 2 * pad_y
    n_slots = max(len(current), len(previous))

    def x(i: int) -> float:
        return pad_x + (plot_w * (i / (n_slots - 1)) if n_slots > 1 else plot_w / 2)

    def y(v: float) -> float:
        return pad_y + plot_h * (1 - (v - vmin) / vrange)

    # ── grid ──
    grid = ""
    for frac in (0.0, 0.5, 1.0):
        gy = pad_y + plot_h * frac
        grid += f'<line x1="{pad_x}" y1="{gy:.1f}" x2="{width - pad_x}" y2="{gy:.1f}" class="chart-grid"/>'

    def _render_line(pts, color, *, dashed=False, fill_grad=None):
        """Render one line: returns (polyline, dots, area_path)."""
        coords = [(x(i), y(v)) for i, _, v in pts]
        if len(coords) < 2:
            poly = " ".join(f"{px:.1f},{py:.1f}" for px, py in coords)
            dots = "".join(
                f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{3.5 if i == len(coords)-1 else 2.2}" '
                f'fill="{color}" class="{"chart-dot-last" if i == len(coords)-1 else "chart-dot"}"/>'
                for i, (px, py) in enumerate(coords)
            )
            return poly, dots, ""
        # Build polyline segments (break on slot gaps)
        segments = []
        seg = [coords[0]]
        for j in range(1, len(pts)):
            if pts[j][0] == pts[j-1][0] + 1:
                seg.append(coords[j])
            else:
                segments.append(seg)
                seg = [coords[j]]
        segments.append(seg)
        all_polys = " ".join(
            " ".join(f"{px:.1f},{py:.1f}" for px, py in seg)
            for seg in segments
        )
        stroke_dash = 'stroke-dasharray="5,4"' if dashed else ""
        poly = f'<polyline points="{all_polys}" fill="none" stroke="{color}" stroke-width="{"1.8" if dashed else "2.5"}" {stroke_dash} stroke-linejoin="round" stroke-linecap="round"/>'
        dot_cls = "chart-dot-ghost" if dashed else "chart-dot"
        dot_cls_last = "chart-dot-ghost" if dashed else "chart-dot-last"
        dots = "".join(
            f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{"1.8" if dashed else (3.5 if j == len(pts)-1 else 2.2)}" '
            f'fill="{color}" class="{dot_cls_last if j == len(pts)-1 else dot_cls}"/>'
            for j, (px, py) in enumerate(coords)
        )
        area = ""
        if fill_grad:
            area = (f'<path d="M {coords[0][0]:.1f},{height - pad_y:.1f} '
                    + " ".join(f"L {px:.1f},{py:.1f}" for px, py in coords)
                    + f' L {coords[-1][0]:.1f},{height - pad_y:.1f} Z" '
                    f'fill="url(#{fill_grad})"/>')
        return poly, dots, area

    cur_poly, cur_dots, cur_area = _render_line(pts_c, cur_color, fill_grad="cgrad")
    prev_poly, prev_dots, _ = _render_line(pts_p, prev_color, dashed=True)

    # ── value label on last current point ──
    cur_val = ""
    if pts_c:
        last_cx, last_cy = x(pts_c[-1][0]), y(pts_c[-1][2])
        val_y = max(last_cy - 12, pad_y + 2)
        cur_val = f'<text x="{last_cx:.1f}" y="{val_y:.1f}" class="chart-axis chart-value" text-anchor="middle">{_money(pts_c[-1][2])}</text>'

    # ── axis labels ──
    lbl_max = f'<text x="{pad_x}" y="{pad_y - 6}" class="chart-axis">{_money(vmax - span*0.12)}</text>'
    lbl_min = f'<text x="{pad_x}" y="{height - 18}" class="chart-axis">{_money(vmin + span*0.12)}</text>'
    lbl_first = f'<text x="{pad_x}" y="{height - 6}" class="chart-axis" text-anchor="start">{pts_c[0][1] if pts_c else ""}</text>'
    lbl_last = f'<text x="{width - pad_x}" y="{height - 6}" class="chart-axis" text-anchor="end">{pts_c[-1][1] if pts_c else ""}</text>'

    # ── legend ──
    legend_y = pad_y + 12
    legend = (
        f'<text x="{pad_x}" y="{legend_y}" class="chart-legend" text-anchor="start">'
        f'<tspan fill="{cur_color}">● {cur_label}</tspan>'
        f'<tspan dx="12" fill="{prev_color}">○ {prev_label}</tspan>'
        f'</text>'
    )

    return (
        f'<svg viewBox="0 0 {width} {height}" class="chart" role="img" '
        f'preserveAspectRatio="xMidYMid meet">'
        f'<defs>'
        f'<linearGradient id="cgrad" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0%" stop-color="{cur_color}" stop-opacity="0.35"/>'
        f'<stop offset="100%" stop-color="{cur_color}" stop-opacity="0.02"/>'
        f'</linearGradient>'
        f'</defs>'
        f'{grid}'
        f'{cur_area}'
        f'{cur_poly}'
        f'{cur_dots}{cur_val}'
        f'{prev_poly}'
        f'{prev_dots}'
        f'{lbl_max}{lbl_min}{lbl_first}{lbl_last}{legend}'
        f'</svg>'
    )


def calendar_cash_forecast_chart(current: list, previous: list, points: list[dict],
                                 month_start, *, cur_label: str, prev_label: str,
                                 width: int = 760, height: int = 270) -> str:
    """One month-on-month chart with a read-only payday path.

    Actuals align by calendar day (including different month lengths). If the
    payday is next month, extend after the comparison slots, rather than
    wrapping the forecast onto the current month's first days.
    """
    from html import escape
    import calendar
    from datetime import timedelta

    if not points:
        return comparison_line_chart(current, previous, cur_label=cur_label, prev_label=prev_label)
    month_days = calendar.monthrange(month_start.year, month_start.month)[1]
    comparison_slots = max(len(current), len(previous), month_days)
    next_month = month_start + timedelta(days=month_days)

    def slot_for(day):
        if day < next_month:
            return (day - month_start).days
        return comparison_slots + (day - next_month).days

    def actual(series):
        return [(i, label, _f(value)) for i, item in enumerate(series) if item is not None
                for label, value in [item]]

    # Use the same authoritative live balance for today's actual anchor and
    # the first projected point, even if today's stored snapshot is missing.
    anchor = points[0]
    anchor_index = slot_for(anchor["date"])
    pts_c = [p for p in actual(current) if p[0] < anchor_index]
    pts_c.append((anchor_index, anchor["date"].strftime("%d %b"), _f(anchor["balance"])))
    pts_p = actual(previous)
    pts_f = [(slot_for(p["date"]), p["date"].strftime("%d %b %Y"), _f(p["balance"])) for p in points]
    n_slots = max(comparison_slots, pts_f[-1][0] + 1)
    values = [v for _, _, v in pts_c + pts_p + pts_f]
    lo, hi = min(values), max(values)
    span = (hi-lo) or max(abs(hi)*.05, 1)
    lo -= span*.08
    hi += span*.08
    left, right, top, bottom = 76, 24, 36, 40

    def x(i):
        return left + (width-left-right)*i/max(n_slots-1, 1)

    def y(value):
        return top + (height-top-bottom)*(hi-value)/(hi-lo)

    parts = [f'<svg viewBox="0 0 {width} {height}" class="chart forecast-chart" role="img" aria-label="Calendar month actual liquid cash with payday forecast in SGD" preserveAspectRatio="xMidYMid meet">']
    for frac in (0, .25, .5, .75, 1):
        v = hi-(hi-lo)*frac
        py = y(v)
        parts.append(f'<line x1="{left}" y1="{py:.1f}" x2="{width-right}" y2="{py:.1f}" class="chart-grid"/>')
        parts.append(f'<text x="{left-9}" y="{py+4:.1f}" class="chart-axis" text-anchor="end">{_money(v)}</text>')
    if lo < 0 < hi:
        parts.append(f'<line x1="{left}" y1="{y(0):.1f}" x2="{width-right}" y2="{y(0):.1f}" stroke="#f87171" stroke-dasharray="3,3"/>')
    if n_slots > comparison_slots:
        bx = (x(comparison_slots-1)+x(comparison_slots))/2
        parts.append(f'<line x1="{bx:.1f}" x2="{bx:.1f}" y1="{top}" y2="{height-bottom}" class="chart-grid" stroke-dasharray="3 3"/>')

    def draw(pts, color, label, dash="", gaps=True):
        if not pts:
            return
        segments = [[]]
        for item in pts:
            if gaps and segments[-1] and item[0] != segments[-1][-1][0]+1:
                segments.append([])
            segments[-1].append(item)
        for seg in segments:
            if len(seg) >= 2:
                coords = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, _, v in seg)
                attr = f' stroke-dasharray="{dash}"' if dash else ""
                parts.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="2.3"{attr} stroke-linejoin="round" stroke-linecap="round"/>')
        if label != "Forecast":
            for i, lbl, val in pts:
                r = 3.4 if i == pts[-1][0] else 2
                parts.append(f'<circle cx="{x(i):.1f}" cy="{y(val):.1f}" r="{r}" fill="{color}"><title>{escape(label)} · {escape(lbl)} · S${val:,.2f}</title></circle>')

    draw(pts_p,"#94a3b8",prev_label,"5 4")
    draw(pts_c,"#3b82f6",cur_label)
    draw(pts_f,"#f59e0b","Forecast","6 4",gaps=False)
    # The blue actual anchor is not an expense. Future planned dates and the
    # payday endpoint have larger markers and native tooltips.
    for offset, (i, lbl, val) in enumerate(pts_f):
        p = points[offset]
        scheduled = _f(p["planned"])
        color = "#3b82f6" if offset == 0 else "#f59e0b"
        r = 4 if offset in (0,len(points)-1) or scheduled else 2
        tip = f'{"Actual" if offset == 0 else "Forecast"} {lbl} · S${val:,.2f}'
        if scheduled:
            tip += f' · scheduled S${scheduled:,.2f}'
        parts.append(f'<circle cx="{x(i):.1f}" cy="{y(val):.1f}" r="{r}" fill="{color}"><title>{escape(tip)}</title></circle>')

    # Day-of-month labels for the comparison window; use dated labels for
    # the extension. Do not relabel February's missing 29–31 as March days.
    ticks = [(i, (month_start+timedelta(days=i)).strftime("%d %b").lstrip("0"))
             for i in range(0, month_days, 7)]
    if n_slots > comparison_slots:
        ticks = [(i,label) for i,label in ticks if i <= comparison_slots-5 or i == 0]
        ticks += [(comparison_slots+j, (next_month+timedelta(days=j)).strftime("%d %b").lstrip("0"))
                  for j in range(0,n_slots-comparison_slots,8)]
        last = n_slots-1
        if last-ticks[-1][0] < 4:
            ticks[-1] = (last,points[-1]["date"].strftime("%d %b").lstrip("0"))
        else:
            ticks.append((last,points[-1]["date"].strftime("%d %b").lstrip("0")))
    for i,lbl in ticks:
        parts.append(f'<text x="{x(i):.1f}" y="{height-10}" class="chart-axis" text-anchor="middle">{escape(lbl)}</text>')
    # Use one compact inline legend within the SVG.
    parts.append(f'<text x="{left}" y="18" class="chart-legend"><tspan fill="#94a3b8">○ {escape(prev_label)}</tspan><tspan dx="12" fill="#3b82f6">● {escape(cur_label)}</tspan><tspan dx="12" fill="#f59e0b">– – Forecast to {points[-1]["date"].strftime("%d %b")}</tspan></text>')
    parts.append('</svg>')
    return "".join(parts)


def payday_cash_chart(current: list, previous: list, points: list[dict],
                      start, end, previous_start, previous_end,
                      width: int = 760, height: int = 270) -> str:
    """Compare actual pay cycles by elapsed day; overlay only a current-cycle forecast."""
    from datetime import timedelta
    from html import escape

    def actual(series):
        return [(i, label, _f(value)) for i, item in enumerate(series) if item is not None
                for label, value in [item]]

    days = (end - start).days + 1
    previous_days = (previous_end - previous_start).days + 1
    n_slots = max(days, previous_days)
    pts_c, pts_p = actual(current), actual(previous)
    pts_f = [((p["date"]-start).days, p["date"].strftime("%d %b %Y"), _f(p["balance"]))
             for p in points]
    if pts_f:
        anchor = pts_f[0]
        pts_c = [p for p in pts_c if p[0] < anchor[0]] + [anchor]
    values = [v for _, _, v in pts_c + pts_p + pts_f]
    if not values:
        return _empty(width, height)
    lo, hi = min(values), max(values)
    span = (hi-lo) or max(abs(hi)*.05, 1)
    lo -= span*.08
    hi += span*.08
    left, right, top, bottom = 76, 24, 43, 38

    def x(i):
        return left + (width-left-right)*i/max(n_slots-1, 1)

    def y(v):
        return top + (height-top-bottom)*(hi-v)/(hi-lo)

    def label(a, b):
        return f"{a.strftime('%-d %b %Y')}–{b.strftime('%-d %b %Y')}"

    cur_label = label(start, end)
    prev_label = label(previous_start, previous_end)
    cls = "chart forecast-chart" if points else "chart cycle-chart"
    parts = [f'<svg viewBox="0 0 {width} {height}" class="{cls}" role="img" aria-label="Payday cycle liquid cash in SGD; previous cycle aligned by elapsed day" preserveAspectRatio="xMidYMid meet">']
    for frac in (0, .25, .5, .75, 1):
        v = hi-(hi-lo)*frac
        py = y(v)
        parts.append(f'<line x1="{left}" y1="{py:.1f}" x2="{width-right}" y2="{py:.1f}" class="chart-grid"/>')
        parts.append(f'<text x="{left-9}" y="{py+4:.1f}" class="chart-axis" text-anchor="end">{_money(v)}</text>')
    if lo < 0 < hi:
        parts.append(f'<line x1="{left}" y1="{y(0):.1f}" x2="{width-right}" y2="{y(0):.1f}" stroke="#f87171" stroke-dasharray="3,3"/>')

    def draw(pts, color, name, dash="", dots=True):
        segments = [[]]
        for item in pts:
            if segments[-1] and item[0] != segments[-1][-1][0]+1:
                segments.append([])
            segments[-1].append(item)
        for segment in segments:
            if len(segment) >= 2:
                coords = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, _, v in segment)
                attr = f' stroke-dasharray="{dash}"' if dash else ""
                parts.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="2.3"{attr} stroke-linejoin="round" stroke-linecap="round"/>')
        if dots:
            for i, lbl, v in pts:
                r = 3.4 if i == pts[-1][0] else 2
                parts.append(f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="{r}" fill="{color}"><title>{escape(name)} · {escape(lbl)} · S${v:,.2f}</title></circle>')

    draw(pts_p, "#94a3b8", prev_label, "5 4")
    draw(pts_c, "#3b82f6", cur_label)
    draw(pts_f, "#f59e0b", "Forecast", "6 4", dots=False)
    for offset, (i, lbl, val) in enumerate(pts_f):
        scheduled = _f(points[offset]["planned"])
        color = "#3b82f6" if offset == 0 else "#f59e0b"
        r = 4 if offset in (0,len(points)-1) or scheduled else 2
        tip = f'{"Actual" if offset == 0 else "Forecast"} {lbl} · S${val:,.2f}'
        if scheduled:
            tip += f' · scheduled S${scheduled:,.2f}'
        parts.append(f'<circle cx="{x(i):.1f}" cy="{y(val):.1f}" r="{r}" fill="{color}"><title>{escape(tip)}</title></circle>')

    # Label current-cycle dates, not calendar day-of-month; if the longer prior
    # cycle has extra days, retain those slots without pretending they exist now.
    ticks = list(range(0, days, 7))
    if days-1-ticks[-1] < 3 and len(ticks) > 1:
        ticks[-1] = days-1
    elif ticks[-1] != days-1:
        ticks.append(days-1)
    for i in ticks:
        lbl = (start + timedelta(days=i)).strftime("%-d %b")
        parts.append(f'<text x="{x(i):.1f}" y="{height-10}" class="chart-axis" text-anchor="middle">{escape(lbl)}</text>')
    parts.append(f'<text x="{left}" y="14" class="chart-legend"><tspan fill="#94a3b8">○ {escape(prev_label)}</tspan><tspan dx="12" fill="#3b82f6">● {escape(cur_label)}</tspan></text>')
    if points:
        parts.append(f'<text x="{left}" y="30" class="chart-legend" fill="#f59e0b">– – Forecast to {end.strftime("%d %b")} · large dots: planned payments / endpoint</text>')
    parts.append("</svg>")
    return "".join(parts)


# ── optional forward cash scenario ───────────────────────────────────────

def cash_forecast_chart(points: list[dict], width: int = 760, height: int = 240) -> str:
    """Dashed forward-only cash path with an actual anchor and planned-payment markers."""
    if len(points) < 2:
        return _empty(width, height)
    left, right, top, bottom = 78, 22, 20, 40
    values = [_f(p["balance"]) for p in points]
    lo, hi = min(values), max(values)
    span = (hi - lo) or max(abs(hi) * .05, 1)
    lo -= span * .08
    hi += span * .08
    def x(i):
        return left + (width-left-right) * i / (len(points)-1)
    def y(value):
        return top + (height-top-bottom) * (hi-value)/(hi-lo)
    parts = [f'<svg viewBox="0 0 {width} {height}" class="chart forecast-chart" role="img" aria-label="Projected combined liquid cash in SGD" preserveAspectRatio="xMidYMid meet">']
    for frac in (0, .25, .5, .75, 1):
        v = hi-(hi-lo)*frac
        py = y(v)
        parts.append(f'<line x1="{left}" y1="{py:.1f}" x2="{width-right}" y2="{py:.1f}" class="chart-grid"/>')
        parts.append(f'<text x="{left-9}" y="{py+4:.1f}" class="chart-axis" text-anchor="end">{_money(v)}</text>')
    if lo < 0 < hi:
        parts.append(f'<line x1="{left}" y1="{y(0):.1f}" x2="{width-right}" y2="{y(0):.1f}" stroke="#f87171" stroke-dasharray="3,3"/>')
    coords = " ".join(f"{x(i):.1f},{y(v):.1f}" for i,v in enumerate(values))
    parts.append(f'<polyline points="{coords}" fill="none" stroke="#f59e0b" stroke-width="2.5" stroke-dasharray="6 4" stroke-linejoin="round" stroke-linecap="round"/>')
    stride = max(1, math.ceil((len(points)-1)/4))
    labels = {0, len(points)-1, *range(stride, len(points)-stride//2, stride)}
    for i, p in enumerate(points):
        px, py = x(i), y(values[i])
        day = p["date"].strftime("%d %b").lstrip("0")
        if i in labels:
            anchor = "start" if i == 0 else "end" if i == len(points)-1 else "middle"
            parts.append(f'<text x="{px:.1f}" y="{height-18}" class="chart-axis" text-anchor="{anchor}">{day}</text>')
        color = "#3b82f6" if i == 0 else "#f59e0b"
        radius = 4 if i in (0, len(points)-1) or p["planned"] else 2
        kind = "Actual" if i == 0 else "Projected"
        paid = f'; scheduled S${p["planned"]:,.2f}' if p["planned"] else ""
        parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{radius}" fill="{color}"><title>{day}: {kind} S${p["balance"]:,.2f}{paid}</title></circle>')
    parts.append('</svg>')
    return "".join(parts)


# ── donut: spend by category ────────────────────────────────────────────────

def _polar(cx: float, cy: float, r: float, deg: float) -> tuple[float, float]:
    rad = math.radians(deg)
    return cx + r * math.cos(rad), cy + r * math.sin(rad)


def donut_chart(segments: list[dict], size: int = 220, thickness: int = 30,
                center_label: str = "", center_sub: str = "") -> str:
    """segments: [{'value': number, 'color': hex}] (order preserved)."""
    segs = [s for s in segments if _f(s["value"]) > 0]
    total = sum(_f(s["value"]) for s in segs)
    cx = cy = size / 2
    R = size / 2 - 2
    r = R - thickness

    if total <= 0:
        return _empty(size, size)

    if len(segs) == 1:
        paths = (
            f'<circle cx="{cx}" cy="{cy}" r="{(R + r) / 2:.1f}" fill="none" '
            f'stroke="{segs[0]["color"]}" stroke-width="{thickness}"/>'
        )
    else:
        paths = ""
        angle = -90.0
        for s in segs:
            frac = _f(s["value"]) / total
            end = angle + frac * 360.0
            large = 1 if (end - angle) > 180 else 0
            x0, y0 = _polar(cx, cy, R, angle)
            x1, y1 = _polar(cx, cy, R, end)
            xi1, yi1 = _polar(cx, cy, r, end)
            xi0, yi0 = _polar(cx, cy, r, angle)
            paths += (
                f'<path d="M {x0:.2f} {y0:.2f} A {R:.2f} {R:.2f} 0 {large} 1 {x1:.2f} {y1:.2f} '
                f'L {xi1:.2f} {yi1:.2f} A {r:.2f} {r:.2f} 0 {large} 0 {xi0:.2f} {yi0:.2f} Z" '
                f'fill="{s["color"]}"/>'
            )
            angle = end

    label = (f'<text x="{cx}" y="{cy - 4}" class="donut-center" text-anchor="middle">{center_label}</text>'
             if center_label else "")
    sub = (f'<text x="{cx}" y="{cy + 16}" class="donut-sub" text-anchor="middle">{center_sub}</text>'
           if center_sub else "")

    return (
        f'<svg viewBox="0 0 {size} {size}" class="chart donut" role="img" '
        f'preserveAspectRatio="xMidYMid meet">{paths}{label}{sub}</svg>'
    )


# ── bars: daily spend trend ─────────────────────────────────────────────────

def bar_chart(bars: list[dict], width: int = 760, height: int = 200,
              pad_x: int = 16, pad_y: int = 18, color: str = "#3b82f6",
              hi_color: str = "#22d3ee") -> str:
    """bars: [{'label': str, 'value': number, 'show_label': bool}]."""
    if not bars:
        return _empty(width, height)

    values = [_f(b["value"]) for b in bars]
    vmax = max(values) or 1
    plot_w = width - 2 * pad_x
    plot_h = height - 2 * pad_y
    n = len(bars)
    gap = max(2, plot_w / n * 0.22)
    bw = (plot_w - gap * (n - 1)) / n
    peak = max(range(n), key=lambda i: values[i])

    rects = ""
    labels = ""
    value_labels = ""
    for i, b in enumerate(bars):
        v = values[i]
        bh = (plot_h * (v / vmax)) if vmax else 0
        bx = pad_x + i * (bw + gap)
        by = pad_y + (plot_h - bh)
        fill = hi_color if i == peak and v > 0 else color
        rects += (
            f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{max(bh,0):.1f}" '
            f'rx="2" fill="{fill}" class="bar"><title>{b["label"]}: {_money(v)}</title></rect>'
        )
        if b.get("show_label"):
            labels += (
                f'<text x="{bx + bw/2:.1f}" y="{height - 4}" class="chart-axis" '
                f'text-anchor="middle">{b["label"]}</text>'
            )
        if b.get("show_value"):
            value_labels += (
                f'<text x="{bx + bw/2:.1f}" y="{by - 3:.1f}" '
                f'class="chart-value" text-anchor="middle">{_money(v)}</text>'
            )
    return (
        f'<svg viewBox="0 0 {width} {height}" class="chart" role="img" '
        f'preserveAspectRatio="xMidYMid meet">{rects}{labels}{value_labels}</svg>'
    )
