"""Independent sampling of exported pixels. Never edit the source or the returned image."""

from __future__ import annotations
from hashlib import sha256
from math import floor, ceil
from appearance import prop, OPS, NUMBER, target_scale
from svgkit import viewbox, tag, check, length
from svgroute import route_segments
from originals import coded
from PIL import ImageColor


def project(ix, e, point, canvas):
    x, y = map(float, point)
    for parent in (e, *ix.ancestors(e)):
        if tag(parent) == "svg" and parent is not ix.root:
            return
        for k, fields in reversed(OPS.findall(prop(parent, "transform", ""))):
            a = list(map(float, NUMBER.findall(fields)))
            if k == "translate":
                x += a[0]
                y += a[1] if len(a) > 1 else 0
            elif k == "scale":
                x *= a[0]
                y *= a[-1]
            else:
                return
    u, v, w, h = viewbox(ix.root)
    width, height = canvas
    if ix.root.get("preserveAspectRatio", "xMidYMid meet").strip() not in (
        "xMidYMid",
        "xMidYMid meet",
    ):
        return
    k = min(width / w, height / h)
    return ((width - w * k) / 2 + (x - u) * k, (height - h * k) / 2 + (y - v) * k)


def cross_section(ix, e, im):
    rgb = ImageColor.getrgb(prop(e, "stroke"))
    if len(rgb) != 3 or prop(e, "vector-effect", "none") != "none":
        return
    seq = route_segments(e)
    if len(seq) < 2 or seq[1][0] != "L":
        return
    p, q = [project(ix, e, a[-2:], im.size) for a in seq[:2]]
    if not p or not q or (p[0] == q[0]) == (p[1] == q[1]):
        return
    axis = int(p[0] == q[0])
    actual = target_scale(ix, e, im.width) * length(prop(e, "stroke-width", "1"))
    if not 0.7 < actual < 80 or abs(p[axis] - q[axis]) < max(11, 4 * actual):
        return
    mid = (q[1 - axis] + p[1 - axis]) / 2
    lo = floor(mid - actual / 2) - 3
    hi = ceil(mid + actual / 2) + 3
    values = []
    for t in (0.4, 0.48, 0.56):
        center = floor((1 - t) * p[axis] + t * q[axis])
        if not (0 <= center < im.size[axis] and 0 <= lo < hi < im.size[1 - axis]):
            return
        line = [
            im.getpixel((n, center) if axis else (center, n)) for n in range(lo, hi + 1)
        ]
        bg = line[0]
        if bg != line[-1]:
            continue
        vec = [b - f for b, f in zip(bg, rgb)]
        den = sum(v * v for v in vec)
        if den < 900:
            continue
        vals = [sum((b - c) * v for b, c, v in zip(bg, col, vec)) / den for col in line]
        if min(vals) < -0.04 or max(vals) > 1.04:
            continue
        values.append(sum(max(0, min(1, x)) for x in vals))
    if len(values) != 3 or max(values) - min(values) > 0.09:
        return
    return {
        "axis": "yx"[1 - axis],
        "expected_px": round(actual, 4),
        "observed_px": round(sorted(values)[1], 4),
        "midpoint": [round((a + b) / 2, 3) for a, b in zip(p, q)],
    }


def exported(ix, roles, im, svg, png):
    rows = []
    warnings = []
    tones = {}
    for e in ix.nodes:
        if coded(ix, e):
            for k in ("fill", "stroke"):
                try:
                    rgb = ImageColor.getrgb(prop(e, k, "none"))
                    if len(rgb) == 3:
                        tones[rgb] = round(
                            sum(x * w for x, w in zip(rgb, (0.2126, 0.7152, 0.0722)))
                        )
                except (TypeError, ValueError):
                    continue
        if roles.get(e) != "route":
            continue
        gap = e.get("data-shared-stem") in ("fork", "fork-tip")
        if (
            not e.get("data-shared-stem")
            and prop(e, "stroke-dasharray", "none") != "none"
        ):
            continue
        try:
            rec = cross_section(ix, e, im)
        except (ValueError, IndexError, TypeError, AttributeError):
            rec = None
        if rec:
            rec.update(element=ix.key(e), shared=gap)
            rows.append(rec)
            delta = abs(rec["expected_px"] - rec["observed_px"])
            if gap:
                check(
                    delta <= max(0.22, rec["expected_px"] * 0.055),
                    f"{ix.key(e)} printed fork width differs from reference {rec}",
                )
            if delta > 0.25:
                warnings.append([ix.key(e), "review local width or crossing"])
        elif gap:
            warnings.append([ix.key(e), "inspect fork manually at output size"])
    for i, (a, tone) in enumerate(sorted(tones.items())):
        for b, v in sorted(tones.items())[:i]:
            if abs(tone - v) < 12:
                warnings.append(
                    [a, b, "similar grayscale, verify labels or redundant coding"]
                )
    return dict(
        svg_sha256=sha256(svg).hexdigest(),
        raster_sha256=sha256(png).hexdigest(),
        slices=rows,
        review=warnings,
    )
