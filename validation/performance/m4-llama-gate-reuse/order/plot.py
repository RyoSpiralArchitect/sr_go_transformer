# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""A cell is the conditional probability of finishing last, given both labels."""
import json
from pathlib import Path


def color(p):
    def blend(a, b, t):
        return "#%02x%02x%02x" % tuple(round(x + (y - x) * min(1, t)) for x, y in zip(a, b))

    center = (42, 57, 79)
    return (
        blend(center, (24, 116, 173), (0.25 - p) / 0.25)
        if p < 0.25
        else blend(center, (186, 79, 20), (p - 0.25) / 0.25)
    )


def render(result, subset="all"):
    diags = result["diagnostics"]
    title = {"all": "All measured steps", "normal": "Steps up to 100 ms", "slow": "Steps above 100 ms"}[
        subset
    ]
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1160" height="894" viewBox="0 0 1160 894">',
        "<title>Gate/Up delivery on Apple M4</title>",
        "<desc>Rows are send positions. Columns are physical output ranges. Each cell shows how often that job finishes last.</desc>",
        '<rect width="1160" height="894" fill="#0c1625"/>',
        '<g fill="#f3f6fa" font-family="Helvetica Neue,Arial,sans-serif">',
    ]

    def label(x, y, msg, px=16, fill="#ffffff", weight=400, anchor="start"):
        out.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{px}" font-weight="{weight}" fill="{fill}">{msg}</text>'
        )

    muted = "#bed0e5"
    label(35, 37, "APPLE M4    /    LLAMA 3.2 3B    /    GATE + UP    /    4 WORKERS", 15, "#75d7dc", 600)
    label(35, 81, "Which job finished last?", 34, weight=700)
    label(
        35,
        111,
        title + "   ·   Each row fixes the send position. Each column fixes the output range.",
        18,
        muted,
    )
    for i, tag in enumerate(("L1", "L2", "F1", "F2")):
        row, col = divmod(i, 2)
        x, y = 34 + col * 560, 136 + row * 327
        data = diags[tag][subset]
        out.append(f'<rect x="{x}" y="{y}" width="532" height="308" rx="14" fill="#142339"/>')
        mode = "Locked threads" if tag[0] == "L" else "Go scheduling"
        label(x + 17, y + 32, mode + "   /   Pass " + tag[1], 20, weight=600)
        label(x + 512, y + 31, f'{data["steps"]} steps', 15, muted, anchor="end")
        if not data["steps"]:
            label(x + 25, y + 140, "No observations in this stratum", 18, muted)
            continue
        n = data["cell_count"]
        for k in range(4):
            label(x + 120 + k * 83, y + 67, f"R{k}", 15, muted, 600, "middle")
            label(x + 17, y + 99 + k * 43, f"Send {k}", 15, muted)
        label(x + 466, y + 67, "Total", 15, muted, 600, "middle")
        for a, items in enumerate(data["cell_last"]):
            line = y + 76 + a * 43
            for b, value in enumerate(items):
                left = x + 80 + b * 83
                out.append(
                    f'<rect x="{left}" y="{line}" width="80" height="40" rx="4" fill="{color(value/n)}">'
                    f"<title>Position {a}, range {b} · {value} of {n}</title></rect>"
                )
                label(left + 40, line + 26, f"{100*value/n:.1f}%", 17, weight=600, anchor="middle")
            label(
                x + 466,
                line + 26,
                f'{data["last"]["position"][a]/data["calls"]:.1%}',
                16,
                muted,
                anchor="middle",
            )
        label(x + 17, y + 275, "Total", 15, muted, 600)
        for k, value in enumerate(data["last"]["range"]):
            label(x + 120 + k * 83, y + 275, f'{value/data["calls"]:.1%}', 16, muted, anchor="middle")
        label(x + 466, y + 275, f"{n:,}/cell", 13, muted, anchor="middle")
    for x, p, txt in ((35, 0.10, "10%"), (122, 0.25, "25%"), (209, 0.40, "40%")):
        out.append(f'<rect x="{x}" y="806" width="79" height="34" rx="4" fill="{color(p)}"/>')
        label(x + 39, 829, txt, 15, weight=600, anchor="middle")
    label(313, 829, "Share finishing last. Equal shares would be 25% per job.", 17)
    label(
        35,
        869,
        "Each range covers 2,048 rows. Send 0 enters the queue first. Passes use fresh processes and opposite order schedules.",
        16,
        muted,
    )
    return "\n".join(out + ["</g></svg>", ""])


if __name__ == "__main__":
    print(render(json.loads(Path(__file__).with_name("result.json").read_bytes())), end="")
