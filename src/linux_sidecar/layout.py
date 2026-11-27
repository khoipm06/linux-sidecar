"""Display-server-agnostic display geometry and layout calculation."""

from __future__ import annotations

from dataclasses import dataclass, field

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


def compute_layout(
    outputs: list[DisplayOutput],
    virtual_name: str,
    position: str = "right",
    disabled_names: list[str] | None = None,
    fallback_resolution: str = "1920x1080",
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

        shift_x = -min_x
        shift_y = -min_y
        if virtual_output is not None:
            if position == "left":
                shift_x += vw
            elif position == "above":
                shift_y += vh

        for o in active_physical:
            new_x = o.x + shift_x
            new_y = o.y + shift_y
            if new_x != o.x or new_y != o.y:
                physical_positions[o.name] = (new_x, new_y)

        # Keep physical displays at contiguous priorities 1..N so virtual outputs cannot stay primary.
        ordered_physical = sorted(
            active_physical,
            key=lambda o: (o.priority if o.priority > 0 else 999, o.x, o.y, o.name),
        )
        for idx, o in enumerate(ordered_physical, start=1):
            physical_priorities[o.name] = idx

        max_right = max((o.x - min_x) + logical_size(o)[0] for o in active_physical)
        max_bottom = max((o.y - min_y) + logical_size(o)[1] for o in active_physical)
        virtual_priority = len(active_physical) + 1

        if position in ("left", "above"):
            virtual_x, virtual_y = 0, 0
        elif position == "below":
            virtual_x, virtual_y = 0, max_bottom
        else:
            virtual_x, virtual_y = max_right, 0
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
