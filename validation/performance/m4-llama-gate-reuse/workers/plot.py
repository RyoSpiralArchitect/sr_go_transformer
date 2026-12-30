# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Generate a standalone SVG with per-step values in native tooltips."""
if __package__:
    from .analyze import HERE, read, samples
else:
    from analyze import HERE, read, samples


def render(folder):
    data = [samples(rows) for rows in read(folder, "trace")[0].values()]
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1216" height="714" viewBox="0 0 1216 714">',
             '<title>Apple M4 worker and range CPU time by decode step</title>',
             '<rect width="100%" height="100%" fill="#101c2d"/>',
             '<g font-family="Helvetica Neue,Arial,sans-serif" fill="#f6f8fa">']

    def label(x, y, body, size=15, color="#f6f8fa", weight=400):
        parts.append(f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" font-weight="{weight}">{body}</text>')

    def color(us):
        v = max(0, min(1, (us-800)/350))
        return "#%02x%02x%02x" % tuple(round(a+(b-a)*v) for a,b in zip((43,133,160),(255,182,61)))

    label(34, 39, "APPLE M4    /    LLAMA 3.2 3B    /    Q4-MIXED    /    4 WORKERS", 14, "#91c9da", 600)
    label(34, 82, "Gate/Up CPU time by worker and output range", 32, weight=600)
    label(34, 113, "Each column is one forward. Each cell shows mean thread CPU time per job over 28 layers.", 17)
    for si, steps in enumerate(data):
        left = 135 + 535*si
        med = sorted(ns for ns,t in steps)
        label(left, 161, f"Process {si+1}    /    {(med[41]+med[42])/2e6:.2f} ms median forward", 20, weight=600)
        label(left+426, 190, "µs    Last", 14, "#bdd0dd")
        for block, base in enumerate((203, 410)):
            for k in range(4):
                y = base+k*39
                if si == 0:
                    label(34, y+23, ("Worker " if not block else "Range ")+str(k), 16)
                jobs = last = total = 0
                for i,(ns,t) in enumerate(steps):
                    if not block:
                        n,cpu,_,done = t["Gate"]["Worker"][k]
                    else:
                        layers = t["Layers"]
                        n = len(layers)
                        cpu = sum(l[k][1] for l in layers)
                        done = sum(max(range(4),key=lambda z:l[z][3]) == k for l in layers)
                    jobs += n
                    total += cpu
                    last += done
                    us = cpu/n/1000 if n else 0
                    fill = color(us) if n else "#425267"
                    x = left+5*i
                    parts.append(f'<rect x="{x}" y="{y}" width="{4 if i%7==6 else 5}" height="34" fill="{fill}">'
                                 f'<title>Step {i+1} · {us:.1f} µs/job · {done} last · {ns/1e6:.2f} ms</title></rect>')
                label(left+425, y+23, f"{total/jobs/1000:.0f}", 14)
                label(left+466, y+23, f"{last/len(steps)/28:.1%}", 14, "#d2e0e9")
            label(left, base+174, "1", 13, "#bdcedc")
            label(left+184, base+174, "Step 42", 13, "#bdcedc")
            label(left+397, base+174, "84", 13, "#bdcedc")
    for i in range(200):
        parts.append(f'<rect x="{35+i}" y="615" width="1" height="13" fill="{color(800+350*i/199)}"/>')
    label(34, 649, "≤800 µs", 14)
    label(166, 649, "≥1150 µs", 14)
    label(270, 628, "µs = mean CPU per job.   Last = share of dispatches finishing last.", 16)
    label(270, 652, "Each range covers 2,048 output rows. Worker IDs are local to each process.", 16, "#bdd0dd")
    label(34, 690, "Fixed split   /   1,024-token FP16 KV prefix   /   AC power   /   Warmups excluded", 14, "#91c9da")
    return "\n".join(parts+["</g></svg>",""])


if __name__ == "__main__":
    print(render(HERE), end="")
