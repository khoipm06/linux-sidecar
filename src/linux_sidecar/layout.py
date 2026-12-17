"""Display-server-agnostic display geometry and layout calculation."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from linux_sidecar.config import parse_resolution


@dataclass(frozen=True)
class DisplayOutput:
    name: str
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0
    scale: float = 1.0
    rotation: int = 1
    connected: bool = True
    enabled: bool = True
    priority: int = 1


@dataclass(frozen=True)
class LayoutPlan:
    disable_outputs: list[str]
    physical_positions: dict[str, tuple[int, int]]
    virtual_position: tuple[int, int] | None
    virtual_priority: int
    virtual_size: tuple[int, int]
    physical_priorities: dict[str, int] = field(default_factory=dict)


def logical_size(output: DisplayOutput) -> tuple[int, int]:
    raw_w = int(output.width)
    raw_h = int(output.height)
    # 90-degree (2) and 270-degree (8) orientations swap logical width and height.
    if output.rotation in (2, 8):
        raw_w, raw_h = raw_h, raw_w
    scale = output.scale if output.scale > 0 else 1.0
    return round(raw_w / scale), round(raw_h / scale)


def config_virtual_offset(cfg: dict[str, Any]) -> tuple[int, int] | None:
    """Return configured relative virtual offset (x, y) if both coordinates are set."""
    raw_x = cfg.get("virtual_x")
    raw_y = cfg.get("virtual_y")
    if raw_x is None or raw_y is None:
        return None
    if isinstance(raw_x, (bool, float)) or isinstance(raw_y, (bool, float)):
        return None
    try:
        return int(raw_x), int(raw_y)
    except (TypeError, ValueError):
        return None


def _rects_overlap(
    ax: int,
    ay: int,
    aw: int,
    ah: int,
    bx: int,
    by: int,
    bw: int,
    bh: int,
) -> bool:
    return not (ax + aw <= bx or ax >= bx + bw or ay + ah <= by or ay >= by + bh)


def _snap_axis(val: int, targets: tuple[int, ...], threshold: int) -> int:
    best = val
    best_dist = threshold + 1
    for t in targets:
        d = abs(val - t)
        if d < best_dist:
            best = t
            best_dist = d
    return best


def snap_virtual_position(
    target_x: int,
    target_y: int,
    vw: int,
    vh: int,
    physical_rects: list[tuple[int, int, int, int]],
    *,
    align_threshold: int = 120,
) -> tuple[int, int]:
    """Snap a virtual display rect flush to a physical edge with zero overlap."""
    if not physical_rects or vw <= 0 or vh <= 0:
        return int(target_x), int(target_y)

    candidates: list[tuple[float, int, int]] = []
    for px, py, pw, ph in physical_rects:
        if pw <= 0 or ph <= 0:
            continue
        min_v_contact = max(1, min(120, vh // 3, ph // 3))
        min_h_contact = max(1, min(120, vw // 3, pw // 3))

        y_lo = py - vh + min_v_contact
        y_hi = py + ph - min_v_contact
        clamped_y = max(y_lo, min(y_hi, int(target_y)))
        snapped_y = _snap_axis(
            clamped_y,
            (py, py + ph - vh, py + (ph - vh) // 2),
            align_threshold,
        )
        snapped_y = max(y_lo, min(y_hi, snapped_y))

        x_lo = px - vw + min_h_contact
        x_hi = px + pw - min_h_contact
        clamped_x = max(x_lo, min(x_hi, int(target_x)))
        snapped_x = _snap_axis(
            clamped_x,
            (px, px + pw - vw, px + (pw - vw) // 2),
            align_threshold,
        )
        snapped_x = max(x_lo, min(x_hi, snapped_x))

        edge_options = (
            (px + pw, snapped_y),
            (px - vw, snapped_y),
            (snapped_x, py - vh),
            (snapped_x, py + ph),
            (px + pw, py),
            (px - vw, py),
            (px, py - vh),
            (px, py + ph),
            (px + pw - vw, py - vh),
            (px + pw - vw, py + ph),
            (px + (pw - vw) // 2, py - vh),
            (px + (pw - vw) // 2, py + ph),
        )
        for cx, cy in edge_options:
            if any(_rects_overlap(cx, cy, vw, vh, qx, qy, qw, qh) for qx, qy, qw, qh in physical_rects):
                continue
            dist = math.hypot(cx - target_x, cy - target_y)
            candidates.append((dist, cx, cy))

    if candidates:
        _, best_x, best_y = min(candidates, key=lambda item: item[0])
        return best_x, best_y

    # Fallback: place flush outside overall physical bounding box on the nearest side.
    min_x = min(r[0] for r in physical_rects)
    min_y = min(r[1] for r in physical_rects)
    max_r = max(r[0] + r[2] for r in physical_rects)
    max_b = max(r[1] + r[3] for r in physical_rects)
    fallback = (
        (max_r, min_y),
        (min_x - vw, min_y),
        (min_x, min_y - vh),
        (min_x, max_b),
    )
    return min(fallback, key=lambda pt: math.hypot(pt[0] - target_x, pt[1] - target_y))


def infer_position_from_offset(
    vx: int,
    vy: int,
    vw: int,
    vh: int,
    physical_rects: list[tuple[int, int, int, int]],
) -> str:
    """Infer coarse sidecar position ('left'|'right'|'above'|'below') from a snapped offset."""
    if not physical_rects:
        return "right"
    min_x = min(r[0] for r in physical_rects)
    min_y = min(r[1] for r in physical_rects)
    max_r = max(r[0] + r[2] for r in physical_rects)
    max_b = max(r[1] + r[3] for r in physical_rects)
    pcx = (min_x + max_r) / 2.0
    pcy = (min_y + max_b) / 2.0
    vcx = vx + vw / 2.0
    vcy = vy + vh / 2.0

    if vy + vh <= min_y:
        return "above"
    if vy >= max_b:
        return "below"
    if vx + vw <= min_x:
        return "left"
    if vx >= max_r:
        return "right"
    dx = vcx - pcx
    dy = vcy - pcy
    if abs(dx) >= abs(dy):
        return "right" if dx >= 0 else "left"
    return "below" if dy >= 0 else "above"


def compute_layout(
    outputs: list[DisplayOutput],
    virtual_name: str,
    position: str = "right",
    disabled_names: list[str] | None = None,
    fallback_resolution: str = "1920x1080",
    virtual_offset: tuple[int, int] | None = None,
) -> LayoutPlan:
    disabled_set = set(disabled_names or [])
    virtual_output = next((o for o in outputs if o.name == virtual_name), None)
    physical_outputs = [o for o in outputs if o.name != virtual_name]
    active_physical = [
        o for o in physical_outputs
        if o.connected and o.enabled and o.name not in disabled_set
    ]

    if virtual_output is not None:
        vw, vh = logical_size(virtual_output)
        if vw <= 0 or vh <= 0:
            vw, vh = parse_resolution(fallback_resolution)
    else:
        vw, vh = 0, 0

    physical_positions: dict[str, tuple[int, int]] = {}
    physical_priorities: dict[str, int] = {}
    if active_physical:
        min_x = min(o.x for o in active_physical)
        min_y = min(o.y for o in active_physical)

        # Keep physical displays at contiguous priorities 1..N so virtual outputs cannot stay primary.
        ordered_physical = sorted(
            active_physical,
            key=lambda o: (o.priority if o.priority > 0 else 999, o.x, o.y, o.name),
        )
        for idx, o in enumerate(ordered_physical, start=1):
            physical_priorities[o.name] = idx

        norm_phys = [
            (o.x - min_x, o.y - min_y, logical_size(o)[0], logical_size(o)[1])
            for o in active_physical
        ]
        max_right = max(r[0] + r[2] for r in norm_phys)
        max_bottom = max(r[1] + r[3] for r in norm_phys)
        virtual_priority = len(active_physical) + 1

        if virtual_output is not None:
            if virtual_offset is not None:
                rel_vx, rel_vy = snap_virtual_position(
                    virtual_offset[0],
                    virtual_offset[1],
                    vw,
                    vh,
                    norm_phys,
                )
            elif len(active_physical) > 1 and position in ("above", "below"):
                primary = ordered_physical[0]
                px = primary.x - min_x
                py = primary.y - min_y
                pw, ph = logical_size(primary)
                cx = px + (pw - vw) // 2
                cy = py - vh if position == "above" else py + ph
                rel_vx, rel_vy = snap_virtual_position(cx, cy, vw, vh, norm_phys)
            elif position == "left":
                rel_vx, rel_vy = -vw, 0
            elif position == "above":
                rel_vx, rel_vy = 0, -vh
            elif position == "below":
                rel_vx, rel_vy = 0, max_bottom
            else:
                rel_vx, rel_vy = max_right, 0

            extra_x = max(0, -rel_vx)
            extra_y = max(0, -rel_vy)
            shift_x = -min_x + extra_x
            shift_y = -min_y + extra_y
            virtual_x = rel_vx + extra_x
            virtual_y = rel_vy + extra_y
        else:
            shift_x = -min_x
            shift_y = -min_y
            virtual_x, virtual_y = 0, 0

        for o in active_physical:
            new_x = o.x + shift_x
            new_y = o.y + shift_y
            if new_x != o.x or new_y != o.y:
                physical_positions[o.name] = (new_x, new_y)
    else:
        virtual_x, virtual_y = 0, 0
        virtual_priority = 1

    return LayoutPlan(
        disable_outputs=sorted(disabled_set),
        physical_positions=physical_positions,
        virtual_position=(virtual_x, virtual_y) if virtual_output is not None else None,
        virtual_priority=virtual_priority,
        virtual_size=(vw, vh),
        physical_priorities=physical_priorities,
    )
