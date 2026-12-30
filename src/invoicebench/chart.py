"""The trade-off between accuracy and automation, as a small SVG for the README."""

from html import escape

INK, QUIET, GRID = "#191919", "#666666", "#e4e4e4"
COLORS = ("#257de0", "#f47230", "#00b894")  # Checked for colour blindness as a set.
WIDTH, HEIGHT = 760, 440
LEFT, RIGHT, TOP, BOTTOM = 64, 24, 92, 372


def tradeoff(
    curves: dict[str, list[tuple[float, float]]], goal: float, title: str,
    chosen: tuple[float, float] | None = None, low: float = 0.85, skip: float = 0.05,
) -> str:
    """`curves` maps a name to (share approved, accuracy) points. Points below `skip` are left out,
    because an accuracy measured on a handful of fields only shows noise."""
    def x(share: float) -> float:
        return LEFT + share * (WIDTH - LEFT - RIGHT)

    def y(accuracy: float) -> float:
        return BOTTOM - (max(accuracy, low) - low) / (1 - low) * (BOTTOM - TOP)

    def text(px: float, py: float, words: str, color: str = QUIET, more: str = "") -> str:
        return f'<text x="{px:.1f}" y="{py:.1f}" fill="{color}" {more}>{escape(words)}</text>'

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" '
        f'font-family="system-ui, sans-serif" font-size="13"><title>{escape(title)}</title>',
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#ffffff"/>',
        text(LEFT, 28, title, INK, 'font-size="17" font-weight="600"'),
    ]
    px = LEFT
    for color, name in zip(COLORS, curves, strict=False):
        out.append(f'<path d="M{px} 52h18" stroke="{color}" stroke-width="2"/>')
        out.append(text(px + 24, 56, name, INK))
        px += 24 + 7.2 * len(name) + 24
    for step in range(round((1 - low) * 20) + 1):
        value = low + step / 20
        out.append(f'<path d="M{LEFT} {y(value):.1f}H{WIDTH - RIGHT}" stroke="{GRID}"/>')
        out.append(text(LEFT - 8, y(value) + 4, f"{value:.0%}", more='text-anchor="end"'))
    for step in range(0, 101, 20):
        out.append(text(x(step / 100), BOTTOM + 20, f"{step}%", more='text-anchor="middle"'))
    out.append(text(LEFT, HEIGHT - 20, "Share of fields approved without a person"))
    out.append(text(LEFT, TOP - 12, "Accuracy of approved fields"))
    out.append(
        f'<path d="M{LEFT} {y(goal):.1f}H{WIDTH - RIGHT}" stroke="{QUIET}" '
        'stroke-width="1.5" stroke-dasharray="6 4"/>'
    )
    out.append(text(WIDTH - RIGHT, y(goal) - 6, f"Goal {goal:.0%}", more='text-anchor="end"'))
    for color, points in reversed(list(zip(COLORS, curves.values(), strict=False))):
        path = "L".join(f"{x(a):.1f} {y(b):.1f}" for a, b in points if a >= skip and b >= low)
        out.append(
            f'<path d="M{path}" fill="none" stroke="{color}" stroke-width="2" '
            'stroke-linejoin="round" stroke-linecap="round"/>'
        )
    if chosen:
        a, b = chosen
        out.append(f'<circle cx="{x(a):.1f}" cy="{y(b):.1f}" r="5" fill="{COLORS[0]}" '
                   'stroke="#ffffff" stroke-width="2"/>')
        out.append(text(x(a) - 16, y(b) + 44, f"Chosen: {a:.0%} approved, {b:.1%} correct", INK,
                        'text-anchor="end" font-weight="600"'))
    return "\n".join([*out, "</svg>", ""])
