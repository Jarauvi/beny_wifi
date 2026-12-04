"""Generate a flat coverage.svg badge from the coverage.py data file.

Usage: python tools/generate_coverage_badge.py [output_path]

Reads the coverage percentage from the .coverage data produced by pytest
--cov (or `coverage run`) and writes a shields-style flat badge SVG.
"""

import json
import pathlib
import subprocess
import sys

COLORS = [
    (95, "#4c1"),    # bright green
    (85, "#97ca00"),  # green
    (75, "#a4a61d"),  # yellowgreen
    (60, "#dfb317"),  # yellow
    (0, "#e05d44"),   # red
]


def coverage_percent() -> float:
    result = subprocess.run(
        [sys.executable, "-m", "coverage", "json", "-o", "-"],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)["totals"]["percent_covered"]


def color_for(percent: float) -> str:
    for threshold, color in COLORS:
        if percent >= threshold:
            return color
    return COLORS[-1][1]


def render_badge(label: str, value: str, color: str) -> str:
    label_width = 6 * len(label) + 10
    value_width = 6 * len(value) + 10
    width = label_width + value_width
    label_x = label_width / 2
    value_x = label_width + value_width / 2
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="20" role="img" '
        f'aria-label="{label}: {value}">'
        f'<linearGradient id="s" x2="0" y2="100%">'
        f'<stop offset="0" stop-color="#bbb" stop-opacity=".1"/>'
        f'<stop offset="1" stop-opacity=".1"/></linearGradient>'
        f'<clipPath id="r"><rect width="{width}" height="20" rx="3" fill="#fff"/></clipPath>'
        f'<g clip-path="url(#r)">'
        f'<rect width="{label_width}" height="20" fill="#555"/>'
        f'<rect x="{label_width}" width="{value_width}" height="20" fill="{color}"/>'
        f'<rect width="{width}" height="20" fill="url(#s)"/></g>'
        f'<g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" '
        f'font-size="11">'
        f'<text x="{label_x}" y="15">{label}</text>'
        f'<text x="{value_x}" y="15">{value}</text></g>'
        f'</svg>'
    )


def main() -> None:
    output = sys.argv[1] if len(sys.argv) > 1 else "coverage.svg"
    percent = coverage_percent()
    value = f"{percent:.0f}%"
    pathlib.Path(output).write_text(render_badge("coverage", value, color_for(percent)))
    print(f"Wrote {output}: {value}")


if __name__ == "__main__":
    main()
