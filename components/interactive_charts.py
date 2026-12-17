"""
Leaksee — Interactive Hover-Animated Charts (Flet Charts 1.0).

Provides reusable Pie/Donut, Bar, and Line chart builders featuring:
- Smooth Flet animation transitions on slice/bar/point hover
- Live minimal hover breakdown pills & center overlays
- Safe update guards for both attached web pages and unit tests
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import flet as ft
import flet_charts as fc

from config.settings import COLOR_CORAL_ACCENT, COLOR_EMERALD_ACCENT
from utils.formatting import format_currency


def _safe_update(*controls: Optional[ft.Control]) -> None:
    for ctrl in controls:
        if ctrl is None:
            continue
        try:
            ctrl.update()
        except Exception:
            pass


def build_interactive_donut_chart(
    items: List[Dict[str, Any]],
    *,
    total_paise: int,
    currency: str,
    center_label: str = "TOTAL SPENT",
    text_col: str,
    sub_col: str,
    primary_col: str,
    input_bg: str,
    border_col: str,
    palette: List[str],
    empty_label: str = "No transactions yet",
    height: int = 170,
    center_space_radius: float = 42,
) -> Dict[str, Any]:
    """
    Build a hover-animated Donut chart + minimal hover breakdown pill + legend rows.

    Returns ``{"chart_widget": ft.Control, "hover_pill": ft.Container, "legend_rows": list[ft.Control], "pie_chart": Optional[fc.PieChart]}``.
    """
    hover_dot = ft.Container(width=8, height=8, border_radius=4, bgcolor=primary_col, visible=False)
    hover_label = ft.Text(
        "Hover over a slice for minimal breakdown" if (items and total_paise > 0) else empty_label,
        size=11,
        weight=ft.FontWeight.W_600,
        color=sub_col,
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
        expand=True,
    )
    hover_pill = ft.Container(
        bgcolor=input_bg,
        border=ft.Border.all(1, border_col),
        border_radius=12,
        padding=ft.Padding.symmetric(horizontal=10, vertical=6),
        animate=ft.Animation(220, ft.AnimationCurve.EASE_OUT_CUBIC),
        content=ft.Row(
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                hover_dot,
                hover_label,
            ],
        ),
    )

    legend_rows: List[ft.Control] = []

    if not items or total_paise <= 0:
        empty_widget = ft.Container(
            height=height,
            alignment=ft.Alignment.CENTER,
            content=ft.Column(
                alignment=ft.MainAxisAlignment.CENTER,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=6,
                controls=[
                    ft.Icon(ft.Icons.PIE_CHART_OUTLINE, size=32, color=sub_col),
                    ft.Text(empty_label, size=12, weight=ft.FontWeight.W_600, color=sub_col),
                ],
            ),
        )
        return {
            "chart_widget": empty_widget,
            "hover_pill": hover_pill,
            "legend_rows": legend_rows,
            "pie_chart": None,
        }

    top_items = items[:6]
    base_radius = 18.0
    hover_radius = 25.0
    base_colors = [it.get("color") or palette[idx % len(palette)] for idx, it in enumerate(top_items)]
    sections: List[fc.PieChartSection] = []

    for idx, item in enumerate(top_items):
        pct = float(item.get("percentage") or 0.0)
        sections.append(
            fc.PieChartSection(
                value=pct if pct > 0 else 1.0,
                color=base_colors[idx],
                radius=base_radius,
                title="",
            )
        )

    center_title = ft.Text(center_label, size=9, weight=ft.FontWeight.W_800, color=sub_col)
    center_value = ft.Text(
        format_currency(total_paise, currency),
        size=13,
        weight=ft.FontWeight.W_800,
        color=text_col,
    )
    center_sub = ft.Text("", size=10, weight=ft.FontWeight.W_700, color=primary_col, visible=False)

    def _apply_slice_hover(active_idx: Optional[int]) -> None:
        if active_idx is not None and 0 <= active_idx < len(top_items):
            item = top_items[active_idx]
            c_name = item.get("name") or item.get("category_name") or "Category"
            amt = item.get("amount_paise") or item.get("total_paise") or 0
            pct = float(item.get("percentage") or 0.0)
            col = base_colors[active_idx]

            for idx, sec in enumerate(sections):
                if idx == active_idx:
                    sec.radius = hover_radius
                    sec.color = base_colors[idx]
                    sec.border_side = ft.BorderSide(2, "#FFFFFF")
                else:
                    sec.radius = base_radius - 2.0
                    sec.color = ft.Colors.with_opacity(0.45, base_colors[idx])
                    sec.border_side = ft.BorderSide(0, "transparent")

            center_title.value = c_name[:12].upper()
            center_value.value = format_currency(amt, currency)
            center_sub.value = f"{pct:.1f}%"
            center_sub.color = col
            center_sub.visible = True

            hover_dot.bgcolor = col
            hover_dot.visible = True
            hover_label.value = f"{c_name}  •  {format_currency(amt, currency)} ({pct:.1f}%)"
            hover_label.color = text_col
            hover_pill.border = ft.Border.all(1, ft.Colors.with_opacity(0.55, col))
        else:
            for idx, sec in enumerate(sections):
                sec.radius = base_radius
                sec.color = base_colors[idx]
                sec.border_side = ft.BorderSide(0, "transparent")

            center_title.value = center_label
            center_value.value = format_currency(total_paise, currency)
            center_sub.visible = False

            hover_dot.visible = False
            hover_label.value = "Hover over a slice for minimal breakdown"
            hover_label.color = sub_col
            hover_pill.border = ft.Border.all(1, border_col)

        _safe_update(pie_chart, center_title, center_value, center_sub, hover_pill)

    def _on_pie_event(e: fc.PieChartEvent) -> None:
        idx = e.section_index
        if idx is not None and 0 <= idx < len(top_items):
            _apply_slice_hover(idx)
        else:
            _apply_slice_hover(None)

    pie_chart = fc.PieChart(
        sections=sections,
        sections_space=3,
        center_space_radius=center_space_radius,
        height=height,
        animation=ft.Animation(260, ft.AnimationCurve.EASE_OUT_CUBIC),
        on_event=_on_pie_event,
    )

    for idx, item in enumerate(top_items):
        c_name = item.get("name") or item.get("category_name") or "Category"
        amt = item.get("amount_paise") or item.get("total_paise") or 0
        pct = float(item.get("percentage") or 0.0)
        col = base_colors[idx]
        legend_rows.append(
            ft.Container(
                border_radius=10,
                padding=ft.Padding.symmetric(horizontal=6, vertical=4),
                on_hover=lambda e, i=idx: _apply_slice_hover(i if e.data == "true" else None),
                content=ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        ft.Row(
                            spacing=8,
                            expand=True,
                            controls=[
                                ft.Container(width=9, height=9, border_radius=5, bgcolor=col),
                                ft.Text(
                                    c_name,
                                    size=12,
                                    weight=ft.FontWeight.W_600,
                                    color=text_col,
                                    expand=True,
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                ),
                            ],
                        ),
                        ft.Row(
                            spacing=8,
                            tight=True,
                            controls=[
                                ft.Container(
                                    bgcolor=ft.Colors.with_opacity(0.14, col),
                                    border_radius=8,
                                    padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                                    content=ft.Text(f"{pct:.1f}%", size=10, weight=ft.FontWeight.W_700, color=col),
                                ),
                                ft.Text(format_currency(amt, currency), size=12, weight=ft.FontWeight.W_700, color=text_col),
                            ],
                        ),
                    ],
                ),
            )
        )

    chart_stack = ft.Stack(
        alignment=ft.Alignment.CENTER,
        controls=[
            pie_chart,
            ft.Column(
                spacing=1,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                alignment=ft.MainAxisAlignment.CENTER,
                controls=[center_title, center_value, center_sub],
            ),
        ],
    )

    return {
        "chart_widget": chart_stack,
        "hover_pill": hover_pill,
        "legend_rows": legend_rows,
        "pie_chart": pie_chart,
        "apply_hover": _apply_slice_hover,
    }


def build_interactive_bar_chart(
    monthly_series: List[Dict[str, Any]],
    *,
    currency: str,
    primary_col: str,
    text_col: str,
    sub_col: str,
    input_bg: str,
    border_col: str,
    height: int = 148,
) -> Dict[str, Any]:
    """Build hover-animated 3-rod monthly Cash Flow BarChart with minimal hover breakdown pill."""
    hover_text = ft.Text(
        "Hover a month bar for inflow / outflow breakdown",
        size=11,
        weight=ft.FontWeight.W_600,
        color=sub_col,
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
    )
    hover_pill = ft.Container(
        bgcolor=input_bg,
        border=ft.Border.all(1, border_col),
        border_radius=12,
        padding=ft.Padding.symmetric(horizontal=10, vertical=6),
        animate=ft.Animation(220, ft.AnimationCurve.EASE_OUT_CUBIC),
        content=hover_text,
    )

    bar_groups: List[fc.BarChartGroup] = []
    for idx, entry in enumerate(monthly_series):
        lbl = entry["label"]
        inc_p = entry["inflow_paise"]
        exp_p = entry["outflow_paise"]
        surp_p = entry["surplus_paise"]
        inc_val = max(50.0, inc_p / 100.0)
        exp_val = max(50.0, exp_p / 100.0)
        surp_val = max(50.0, surp_p / 100.0)

        bar_groups.append(
            fc.BarChartGroup(
                x=idx,
                rods=[
                    fc.BarChartRod(
                        from_y=0,
                        to_y=inc_val,
                        color=COLOR_EMERALD_ACCENT,
                        width=9,
                        border_radius=ft.BorderRadius.only(top_left=4, top_right=4),
                        tooltip=f"{lbl} Inflow: {format_currency(inc_p, currency)}",
                    ),
                    fc.BarChartRod(
                        from_y=0,
                        to_y=exp_val,
                        color=COLOR_CORAL_ACCENT,
                        width=9,
                        border_radius=ft.BorderRadius.only(top_left=4, top_right=4),
                        tooltip=f"{lbl} Outflow: {format_currency(exp_p, currency)}",
                    ),
                    fc.BarChartRod(
                        from_y=0,
                        to_y=surp_val,
                        color=primary_col,
                        width=9,
                        border_radius=ft.BorderRadius.only(top_left=4, top_right=4),
                        tooltip=f"{lbl} Net: {format_currency(surp_p, currency)}",
                    ),
                ],
            )
        )

    def _apply_bar_hover(group_idx: Optional[int], rod_idx: Optional[int]) -> None:
        if group_idx is not None and 0 <= group_idx < len(monthly_series):
            entry = monthly_series[group_idx]
            for g_i, grp in enumerate(bar_groups):
                for r_i, rod in enumerate(grp.rods):
                    is_target = (g_i == group_idx) and (rod_idx is None or rod_idx < 0 or r_i == rod_idx)
                    rod.width = 13 if is_target else (9 if g_i != group_idx else 8)
                    rod.border_side = (
                        ft.BorderSide(1.5, "#FFFFFF") if is_target else ft.BorderSide(0, "transparent")
                    )

            lbl = entry["label"]
            inc_s = format_currency(entry["inflow_paise"], currency)
            exp_s = format_currency(entry["outflow_paise"], currency)
            net_s = format_currency(entry["inflow_paise"] - entry["outflow_paise"], currency)
            hover_text.value = f"{lbl}  •  In {inc_s}  •  Out {exp_s}  •  Net {net_s}"
            hover_text.color = text_col
            hover_pill.border = ft.Border.all(1, ft.Colors.with_opacity(0.55, primary_col))
        else:
            for grp in bar_groups:
                for rod in grp.rods:
                    rod.width = 9
                    rod.border_side = ft.BorderSide(0, "transparent")
            hover_text.value = "Hover a month bar for inflow / outflow breakdown"
            hover_text.color = sub_col
            hover_pill.border = ft.Border.all(1, border_col)
        _safe_update(bar_chart, hover_pill)

    def _on_bar_event(e: fc.BarChartEvent) -> None:
        if e.group_index is not None and e.group_index >= 0:
            _apply_bar_hover(e.group_index, e.rod_index)
        else:
            _apply_bar_hover(None, None)

    bar_chart = fc.BarChart(
        groups=bar_groups,
        height=height,
        interactive=True,
        animation=ft.Animation(260, ft.AnimationCurve.EASE_OUT_CUBIC),
        on_event=_on_bar_event,
    )

    labels_row = ft.Row(
        alignment=ft.MainAxisAlignment.SPACE_AROUND,
        controls=[
            ft.Container(
                border_radius=8,
                padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                on_hover=lambda e, i=idx: _apply_bar_hover(i if e.data == "true" else None, None),
                content=ft.Text(
                    entry["label"],
                    size=10,
                    weight=ft.FontWeight.W_700,
                    color=sub_col,
                    text_align=ft.TextAlign.CENTER,
                ),
            )
            for idx, entry in enumerate(monthly_series)
        ],
    )

    chart_widget = ft.Column(
        spacing=6,
        controls=[bar_chart, labels_row, hover_pill],
    )

    return {
        "chart_widget": chart_widget,
        "hover_pill": hover_pill,
        "bar_chart": bar_chart,
        "apply_hover": _apply_bar_hover,
    }


def build_interactive_line_chart(
    points_data: List[Dict[str, Any]],
    *,
    currency: str,
    primary_col: str,
    text_col: str,
    sub_col: str,
    input_bg: str,
    border_col: str,
    height: int = 148,
) -> Dict[str, Any]:
    """Build hover-animated Cumulative Surplus LineChart with node highlight & breakdown pill."""
    hover_text = ft.Text(
        "Hover over trajectory points for date breakdown",
        size=11,
        weight=ft.FontWeight.W_600,
        color=sub_col,
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
    )
    hover_pill = ft.Container(
        bgcolor=input_bg,
        border=ft.Border.all(1, border_col),
        border_radius=12,
        padding=ft.Padding.symmetric(horizontal=10, vertical=6),
        animate=ft.Animation(220, ft.AnimationCurve.EASE_OUT_CUBIC),
        content=hover_text,
    )

    line_points: List[fc.LineChartDataPoint] = []
    for idx, pt in enumerate(points_data):
        val_paise = int(pt["value_paise"])
        lbl = str(pt["label"])
        line_points.append(
            fc.LineChartDataPoint(
                x=float(pt.get("x", idx)),
                y=max(-10000.0, val_paise / 100.0),
                point=fc.ChartCirclePoint(radius=3.5, color=primary_col),
                selected_point=fc.ChartCirclePoint(
                    radius=6.5,
                    stroke_width=2,
                    stroke_color="#FFFFFF",
                    color=primary_col,
                ),
                tooltip=f"{lbl}: {format_currency(val_paise, currency)}",
            )
        )

    def _apply_point_hover(active_idx: Optional[int]) -> None:
        if active_idx is not None and 0 <= active_idx < len(points_data):
            for idx, pt in enumerate(line_points):
                pt.selected = idx == active_idx
            meta = points_data[active_idx]
            hover_text.value = f"{meta['label']}  •  Cumulative Surplus: {format_currency(int(meta['value_paise']), currency)}"
            hover_text.color = text_col
            hover_pill.border = ft.Border.all(1, ft.Colors.with_opacity(0.55, primary_col))
        else:
            for pt in line_points:
                pt.selected = False
            hover_text.value = "Hover over trajectory points for date breakdown"
            hover_text.color = sub_col
            hover_pill.border = ft.Border.all(1, border_col)
        _safe_update(line_chart, hover_pill)

    def _on_line_event(e: fc.LineChartEvent) -> None:
        if e.spots:
            spot_idx = getattr(e.spots[0], "spot_index", None)
            if spot_idx is not None and 0 <= spot_idx < len(points_data):
                _apply_point_hover(spot_idx)
                return
        _apply_point_hover(None)

    line_chart = fc.LineChart(
        data_series=[
            fc.LineChartData(
                points=line_points,
                color=primary_col,
                curved=True,
                stroke_width=3,
                below_line_bgcolor=ft.Colors.with_opacity(0.14, primary_col),
            )
        ],
        height=height,
        interactive=True,
        animation=ft.Animation(260, ft.AnimationCurve.EASE_OUT_CUBIC),
        on_event=_on_line_event,
    )

    chart_widget = ft.Column(
        spacing=6,
        controls=[line_chart, hover_pill],
    )

    return {
        "chart_widget": chart_widget,
        "hover_pill": hover_pill,
        "line_chart": line_chart,
        "apply_hover": _apply_point_hover,
    }
