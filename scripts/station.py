"""A restricted grammar for grouped, numbered stations with separate vector arrowheads.

Use the native source outlines and their actual midline contacts to recover links.
Never infer a link from the order of the groups, the text, or the group names.
"""

from __future__ import annotations

import itertools
import json
import re
from collections import Counter
from dataclasses import dataclass

from appearance import NUMBER
from authorized_art import task_text
from contract import spec
from deliver import check_contract, deliver
from inspect_series import compare, profile_fingerprint
from preview import render, render_size
from provenance import classify, drawing
from sight import verify_pixels
from sources import resource
from svgkit import (
    Index,
    bounds,
    box4,
    check,
    digest,
    dimensions,
    element,
    json_bytes,
    length,
    num,
    parse,
    read_json,
    tag,
    textof,
    under,
    viewbox,
    write_json,
    xml,
)
from svgroute import route_segments
from task_rules import (
    check_previews,
    generation_requirement,
    preview_guide,
    verify_call,
)

SCHEMA = "station-series/1"
COLORS = {"background", "node_fill", "ink", "arrow"}
SIZES = {
    "node_width",
    "node_height",
    "stroke_width",
    "title_px",
    "label_px",
    "reading_px",
    "footer_px",
    "title_weight",
    "regular_weight",
}
REQUIRED = COLORS | SIZES | {"font_family", "node_shape"}
SHAPES = {"capsule", "box", "oval", "hexagon"}


def supports(case):
    style, rows = case.get("style"), case.get("figures")
    return bool(
        isinstance(style, dict)
        and REQUIRED <= style.keys()
        and style.keys() <= REQUIRED | {"corner_radius", "hexagon_inset"}
        and style["node_shape"] in SHAPES
        and case.keys()
        <= {
            "case_id",
            "figures",
            "style",
            "output_contract",
            "requires_image_generation",
        }
        and case.get("requires_image_generation", False) is False
        and isinstance(rows, list)
        and rows
        and all(
            isinstance(r, dict)
            and {"id", "source"} <= r.keys() <= {"id", "source", "role"}
            and r.get("role", "draft") in {"draft", "add", "replace", "confirmed"}
            for r in rows
        )
    )


def near(a, b):
    return abs(a - b) < 1e-6


def points(e, closed=True):
    path = route_segments(e)
    ops = "".join(c[0] for c in path)
    check(re.fullmatch("ML+Z" if closed else "ML", ops), "expected straight edges")
    return [(float(x), float(y)) for _, x, y in (path[:-1] if closed else path)]


def outline(e):
    if tag(e) in {"rect", "ellipse", "circle"}:
        return bounds(e)
    check(tag(e) in {"polygon", "path"}, "unknown station frame")
    vertices = points(e)
    check(3 <= len(vertices) <= 12, "complex frame")
    xs, ys = zip(*vertices)
    x, y, w, h = box4((min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)))
    # Only convex symmetric frames with both midline side contacts.
    crosses = []
    for i, (u, v) in enumerate(vertices):
        a, b = vertices[i - 1]
        c, d = vertices[(i + 1) % len(vertices)]
        crosses.append((u - a) * (d - v) - (v - b) * (c - u))
        check(
            (2 * x + w - u, v) in vertices and (u, 2 * y + h - v) in vertices,
            "asymmetric outline needs explicit anchors",
        )
    check(min(crosses) > 0 or max(crosses) < 0, "non-convex frame")
    return x, y, w, h


@dataclass
class Node:
    group: object
    frame: object
    labels: list
    x: float
    y: float
    width: float
    height: float


@dataclass
class Arrow:
    group: object
    shaft: object
    head: object
    source: Node
    target: Node
    direction: int
    start: tuple
    tip: tuple


@dataclass
class Panel:
    ix: Index
    paper: object
    body: object
    title: object
    footer: object
    rule: object
    nodes: list
    arrows: list

    def record(self):
        key = self.ix.key
        nodes = [
            {
                "target": key(n.group),
                "frame": key(n.frame),
                "shape": tag(n.frame),
                "center": [n.x, n.y],
                "size": [n.width, n.height],
                "number": textof(n.labels[0]),
                "label": textof(n.labels[1]),
                "reading": textof(n.labels[2]),
                "text_refs": [key(t) for t in n.labels],
            }
            for n in self.nodes
        ]
        arrows = [
            {
                "target": key(a.group),
                "shaft": key(a.shaft),
                "head": key(a.head),
                "from": key(a.source.group),
                "to": key(a.target.group),
                "start": list(a.start),
                "tip": list(a.tip),
            }
            for a in self.arrows
        ]
        counts = {
            "station": len(nodes),
            "arrow": len(arrows),
            "number": len(nodes),
            "label": len(nodes),
            "reading": len(nodes),
            "title": 1,
            "footer": 1,
            "divider": int(self.rule is not None),
            "background": 1,
        }
        return {
            "nodes": nodes,
            "arrows": arrows,
            "counts": counts,
            "title": textof(self.title),
            "footer": textof(self.footer),
            "canvas": list(viewbox(self.ix.root)),
            "objects": {
                k: key(v)
                for k, v in {
                    "title": self.title,
                    "footer": self.footer,
                    "background": self.paper,
                    "divider": self.rule,
                }.items()
                if v is not None
            },
        }


def parse_panel(blob):
    ix = Index(parse(blob))
    root = ix.root
    check(
        [tag(e) for e in root] == ["rect", "g"],
        "expected background and one drawing layer",
    )
    paper, body = root
    check(viewbox(root) == bounds(paper), "background must cover the viewport")
    for obj in ix.nodes:
        allowed = {
            "id",
            "class",
            "width",
            "height",
            "viewBox",
            "font-family",
            "font-size",
            "font-weight",
            "text-anchor",
            "stroke",
            "fill",
            "stroke-width",
            "x",
            "y",
            "cx",
            "cy",
            "rx",
            "ry",
            "r",
            "d",
            "points",
            "x1",
            "y1",
            "x2",
            "y2",
        }
        if tag(obj) == "g" and ix.up.get(obj) is body:
            allowed.add("transform")
        check(
            obj.attrib.keys() <= allowed and (tag(obj) in {"svg", "g"} or not len(obj)),
            f"unsupported attributes or nested elements in {ix.key(obj)}",
        )
        if tag(obj) == "text":
            check(textof(obj).strip(), "empty text")
    captions = [e for e in body if tag(e) == "text"]
    rules = [e for e in body if tag(e) in {"line", "path"}]
    check(len(captions) == 2 and len(rules) <= 1, "ambiguous title, footer or divider")
    title, footer = sorted(captions, key=lambda e: length(e.get("y")))
    rule = rules[0] if rules else None
    if rule is not None:
        (_, y), (_, v) = points(rule, False)
        check(near(y, v), "unexpected divider")
    nodes, edges = [], []
    for g in body:
        if g in captions + rules:
            continue
        check(tag(g) == "g", "unclassified object")
        texts = sorted(
            [e for e in g if tag(e) == "text"], key=lambda e: length(e.get("y"))
        )
        if not texts:
            check(
                not g.get("transform")
                and sorted(map(tag, g)) in (["line", "path"], ["line", "polygon"]),
                "expected separate straight shaft and triangular head",
            )
            edges.append(g)
            continue
        check(
            len(g) == 4 and len(texts) == 3,
            "expected station number, label and reading",
        )
        frame = next(e for e in g if tag(e) != "text")
        if tag(frame) == "g":
            check(len(frame) == 1, "expected one outline")
            frame = frame[0]
        x, y, w, h = outline(frame)
        m = re.fullmatch(
            r"\s*translate\(\s*("
            + NUMBER.pattern
            + r")[,\s]+("
            + NUMBER.pattern
            + r")\s*\)\s*",
            g.get("transform", "translate(0 0)"),
        )
        check(m, "only translations supported")
        tx, ty = map(float, m.groups())
        cx, cy = x + w / 2, y + h / 2
        check(
            all(
                near(length(t.get("x", 0)), cx) and t.get("text-anchor") == "middle"
                for t in texts
            )
            and y < length(texts[0].get("y")) < y + h < length(texts[1].get("y"))
            and textof(texts[0]).strip().isdigit(),
            "ambiguous station text roles",
        )
        nodes.append(Node(g, frame, texts, cx + tx, cy + ty, w, h))
    check(len(nodes) >= 2 and len(edges) == len(nodes) - 1, "expected one chain")
    positions = sorted(nodes, key=lambda n: n.x)
    check(
        all(
            near(a.y, b.y) and b.x - a.x > (a.width + b.width) / 2
            for a, b in itertools.pairwise(positions)
        ),
        "expected separated horizontal stations",
    )
    arrows = []
    for group in edges:
        shaft, head = sorted(group, key=lambda e: tag(e) != "line")
        (x, y), (u, v) = points(shaft, False)
        check(near(y, v) and not near(x, u), "expected horizontal shaft")
        sign = 1 if u > x else -1
        tri = sorted(points(head), key=lambda p: sign * p[0])
        check(len(tri) == 3, "expected triangular arrowhead")
        (base, a), (other, b), (tip, t) = tri
        check(
            near(base, other)
            and near((a + b) / 2, y)
            and not near(a, b)
            and near(t, y)
            and sign * base <= sign * u < sign * tip,
            "detached or reversed arrowhead",
        )

        def contact(px, s, center_y=y):
            hits = [
                n
                for n in nodes
                if near(n.y, center_y) and near(n.x + s * n.width / 2, px)
            ]
            check(len(hits) == 1, "endpoint does not meet a unique station boundary")
            return hits[0]

        source, target = contact(x, sign), contact(tip, -sign)
        check(
            positions.index(target) - positions.index(source) == sign,
            "arrow crosses a station",
        )
        arrows.append(Arrow(group, shaft, head, source, target, sign, (x, y), (tip, t)))
    check(
        len({a.direction for a in arrows}) == 1
        and len({a.source.x for a in arrows}) == len(edges),
        "ambiguous or duplicated links",
    )
    return Panel(ix, paper, body, title, footer, rule, nodes, arrows)


def resolve_style(style, confirmed, task):
    s = dict(style)
    check(
        all(type(s[k]) in (float, int) and 0 < s[k] < 10000 for k in SIZES)
        and all(re.fullmatch("#[0-9A-Fa-f]{6}", s[k]) for k in COLORS)
        and isinstance(s["font_family"], str)
        and s["font_family"].strip(),
        "invalid station style",
    )
    w, h = s["node_width"], s["node_height"]
    if s["node_shape"] == "box":
        radii = {length(n.frame.get("rx", 0)) for p in confirmed for n in p.nodes}
        radii.update(
            map(
                float,
                re.findall(
                    r"(?:圆角半径|corner radius)\s*(?:为|是|is|=|:|：)?\s*(\d+(?:\.\d+)?)",
                    task,
                    re.IGNORECASE,
                ),
            )
        )
        if "corner_radius" in s:
            radii.add(float(s["corner_radius"]))
        check(len(radii) <= 1, "conflicting corner radius")
        s["corner_radius"] = next(iter(radii), 0)
        check(0 <= s["corner_radius"] <= min(w, h) / 2, "invalid corner radius")
    if s["node_shape"] == "hexagon":
        s.setdefault("hexagon_inset", min(w / 4, h * 0.3))
        check(0 < s["hexagon_inset"] < w / 2, "invalid hexagon inset")
    if s["node_shape"] == "capsule":
        check(w > h, "expected horizontal capsule")
    return s


def frame_spec(n, s):
    x, y, w, h = outline(n.frame)
    cx, cy = x + w / 2, y + h / 2
    a, b = s["node_width"] / 2, s["node_height"] / 2
    kind = s["node_shape"]
    if kind == "oval":
        return "ellipse", {"cx": num(cx), "cy": num(cy), "rx": num(a), "ry": num(b)}
    if kind == "hexagon":
        u = a - s["hexagon_inset"]
        vertices = [(-a, 0), (-u, -b), (u, -b), (a, 0), (u, b), (-u, b)]
        return "polygon", {
            "points": " ".join(num(cx + x) + "," + num(cy + y) for x, y in vertices)
        }
    radius = b if kind == "capsule" else s["corner_radius"]
    return "rect", {
        "x": num(cx - a),
        "y": num(cy - b),
        "width": num(2 * a),
        "height": num(2 * b),
        "rx": num(radius),
    }


def apply_style(p, s, *, verify=False):
    """During verification read the effective paint of each leaf, including inherited values."""

    def set_or_check(e, **attrs):
        for k, v in attrs.items():
            k = k.replace("_", "-")
            if verify:
                old = next(
                    (a.get(k) for a in [e, *p.ix.ancestors(e)] if k in a.attrib), None
                )
                if k in {"font-size", "font-weight", "stroke-width"}:
                    check(near(length(old), float(v)), f"wrong {k} at {p.ix.key(e)}")
                else:
                    check(old == str(v), f"wrong {k} at {p.ix.key(e)}")
            else:
                e.set(k, str(v))

    def text(t, role):
        set_or_check(
            t,
            font_family=s["font_family"],
            fill=s["ink"],
            font_size=s[role + "_px"],
            font_weight=s["title_weight" if role == "title" else "regular_weight"],
        )

    set_or_check(p.paper, fill=s["background"])
    if not verify:
        set_or_check(p.body, fill=s["ink"], font_family=s["font_family"])
    text(p.title, "title")
    text(p.footer, "footer")
    line = {"stroke": s["arrow"], "stroke_width": s["stroke_width"]}
    if p.rule is not None:
        set_or_check(p.rule, **line)
    for n in p.nodes:
        for t, role in zip(n.labels, ("label", "label", "reading")):
            text(t, role)
        f = n.frame
        name, attrs = frame_spec(n, s)
        if verify:
            check(tag(f) == name, "incorrect node shape")
            if name == "polygon":
                check(points(f) == points(element(name, attrs)), "unexpected polygon")
            else:
                check(
                    all(near(length(f.get(k, 0)), float(v)) for k, v in attrs.items()),
                    "node geometry mismatch",
                )
                if name == "rect":
                    check(
                        near(length(f.get("ry", attrs["rx"])), float(attrs["rx"])),
                        "unequal corner radii",
                    )
        else:
            f.tag = element(name).tag
            for k in (
                "x",
                "y",
                "cx",
                "cy",
                "width",
                "height",
                "rx",
                "ry",
                "r",
                "points",
                "d",
            ):
                f.attrib.pop(k, None)
            f.attrib.update(attrs)
        paint = {
            "fill": s["node_fill"],
            "stroke": s["ink"],
            "stroke_width": s["stroke_width"],
        }
        if not verify and p.ix.up[f] is not n.group:
            set_or_check(p.ix.up[f], **paint)
        set_or_check(f, **paint)
    for a in p.arrows:
        set_or_check(a.shaft, **line)
        set_or_check(a.head, fill=s["arrow"])
        if verify:
            continue
        set_or_check(a.group, fill=s["arrow"])
        start = a.source.x + a.direction * s["node_width"] / 2
        tip = a.target.x - a.direction * s["node_width"] / 2
        delta = tip - a.tip[0]
        if near(delta, 0) and near(start, a.start[0]):
            continue
        vertices = [(x + delta, y) for x, y in points(a.head)]
        check(
            min(a.direction * (x - start) for x, y in vertices) > s["stroke_width"],
            "no room for arrow",
        )
        a.shaft.set("x1", num(start))
        a.shaft.set("x2", num(length(a.shaft.get("x2")) + delta))
        coords = " ".join(num(x) + "," + num(y) for x, y in vertices)
        if tag(a.head) == "polygon":
            a.head.set("points", coords)
        else:
            a.head.set("d", "M" + coords + "Z")


def restyle(blob, style, role):
    p = parse_panel(blob)
    if role == "confirmed":
        apply_style(p, style, verify=True)
        return blob
    apply_style(p, style)
    return xml(p.ix.root)


def audit(row, original, svg, style, role):
    before, after = parse_panel(original), parse_panel(svg)
    if role == "confirmed":
        check(original == svg, "confirmed page differs from source")
    apply_style(after, style, verify=True)
    a, b = before.record(), after.record()
    for k in ("title", "footer", "canvas", "counts", "objects"):
        check(a[k] == b[k], f"{k} changed")
    for old, new in zip(a["nodes"], b["nodes"]):
        check(
            all(old[k] == new[k] for k in old.keys() - {"size", "shape"}),
            "station text or center changed",
        )
    for old, new in zip(a["arrows"], b["arrows"]):
        check(
            all(old[k] == new[k] for k in old.keys() - {"start", "tip"}),
            "directed link changed",
        )
    return dict(
        id=row["id"],
        source=row["src"],
        role=role,
        svg=row["svg"],
        png=row["png"],
        source_sha256=digest(original),
        svg_sha256=digest(svg),
        originals=a,
        **b,
    )


def portable(style, guide, reports, history):
    counts = Counter()
    for r in reports:
        counts.update(r["counts"])
    atlas = {
        "selectors": "#id or @index in zero-based XML preorder; same positions in both files",
        "assets": {
            "station": {
                "origin": "inline style and source outlines",
                "shape": style["node_shape"],
            },
            "arrow": {"origin": "source shaft and triangular head"},
            "text": {"origin": "original editable text per station or page"},
        },
        "counts": dict(counts),
        "figures": reports,
    }
    profile = {
        "schema": SCHEMA,
        "style": style,
        "preview": guide.get("preview", {"scale": 2}),
        "panel_history": history,
        "atlas": atlas,
    }
    profile["content_sha256"] = profile_fingerprint(profile)
    return profile, atlas


def contract(c):
    raw = c["case"]["output_contract"]
    fields = raw.get("result.json")
    check(
        set(raw) <= {"result.json", "files", "preview_scale"}
        and isinstance(fields, dict)
        and set(fields) == {"case_id", "figures", "style_config", "asset_map"}
        and c["mapping"],
        "unsupported station output contract",
    )
    checks = {
        "case_id": r".*(?:一致|same|match).*",
        "figures": r".*(?:顺序|order).*\bid\b.*svg.*png.*",
        "style_config": r".*JSON.*(?:路径|path).*",
        "asset_map": r".*JSON.*(?:路径|path).*",
    }
    for k, pattern in checks.items():
        check(re.fullmatch(pattern, fields[k], re.IGNORECASE), f"review {k} definition")
    notes = raw.get("files", "")
    check(
        all(
            re.search(p, notes, re.IGNORECASE)
            for p in (
                "相对|relative",
                "可编辑|editable",
                "SVG",
                "PNG",
                "同宽高比|aspect",
                "至少原尺寸|original size",
                "来源|source",
                "对应|mapping",
                "数量|count",
            )
        )
        and not re.search(
            r"\d|\.[a-zA-Z]{2,5}\b|PDF|JPEG|TIFF|压缩|另需|此外", notes, re.IGNORECASE
        ),
        "review additional file constraints",
    )
    return {
        "case_id": c["case"]["case_id"],
        "figures": [
            {"id": r["id"], "svg": r["svg"], "png": r["png"]} for r in c["rows"]
        ],
        "style_config": c["config"],
        "asset_map": c["mapping"],
    }


def prepare(args, case, guide):
    check(
        supports(case) and set(guide) <= {"paths", "preview"} and not args.art,
        "station mode does not process additional assets or terms",
    )
    for kind in ("assets", "terms"):
        check(
            not resource(args.input, case, guide, kind),
            f"additional {kind} require a different workflow",
        )
    c = spec(args.input, guide)
    check(c["case"] == case, "case changed")
    known = {r["src"] for r in c["rows"]} | {"case.json", "task.md"}
    check(
        all(
            f.relative_to(args.input).as_posix() in known
            for f in args.input.rglob("*")
            if f.is_file() and not f.name.startswith(".")
        ),
        "review additional input materials",
    )
    check(
        not generation_requirement(args.input, case).startswith("required"),
        "image model required",
    )
    verify_call(args.input, case, guide, args.art)
    manifest = contract(c)
    src = [under(args.input, r["src"]).read_bytes() for r in c["rows"]]
    roles = [f.get("role", "draft") for f in case["figures"]]
    original = [parse_panel(data) for data in src]
    saved = [p for p, role in zip(original, roles) if role == "confirmed"]
    style = resolve_style(case["style"], saved, task_text(args.input))
    for p in saved:
        apply_style(p, style, verify=True)
    return c, manifest, style, list(zip(c["rows"], src, roles))


def size_for(svg, guide):
    root = parse(svg)
    w, h = dimensions(root)
    size = render_size(root, guide.get("preview", {"scale": 2}))
    check(
        size[0] >= w and size[1] >= h and near(size[0] * h, size[1] * w),
        "preview scale or aspect mismatch",
    )
    return size


def process(args, case, guide):
    guide = preview_guide(case, guide)
    c, result, style, items = prepare(args, case, guide)
    if args.action == "inspect":
        info = {
            "schema": SCHEMA,
            "style": style,
            "contract": result,
            "figures": [
                dict(
                    id=r["id"], role=role, source=r["src"], **parse_panel(data).record()
                )
                for r, data, role in items
            ],
        }
        write_json(args.work / "inventory.json", info)
        write_json(args.work / "style_review.json", style)
        print(json.dumps(info, ensure_ascii=False))
        return
    check(args.action in {"run", "verify"}, "unsupported action")

    def bundle(read):
        files = {"result.json": json_bytes(result)}
        reports, history = [], []
        for r, data, role in items:
            expected = restyle(data, style, role)
            svg = under(args.output, r["svg"]).read_bytes() if read else expected
            rep = audit(r, data, svg, style, role)
            check(svg == expected, "unapproved changes to station SVG")
            history.append(
                {"id": str(r["id"]), "source": drawing(data), "delivery": drawing(svg)}
            )
            size = size_for(svg, guide)
            png = (
                under(args.output, r["png"]).read_bytes()
                if read
                else render(svg, size, args.engine)[0]
            )
            rep["png_sha256"] = digest(png)
            reports.append(rep)
            files[r["svg"]], files[r["png"]] = svg, png
        profile, atlas = portable(style, guide, reports, history)
        files[c["config"]] = json_bytes(profile)
        files[c["mapping"]] = json_bytes(atlas)
        return files

    if args.action == "run":
        deliver(bundle(False), args.output)
    check(
        not args.output.is_symlink()
        and not any(f.is_symlink() for f in args.output.rglob("*")),
        "no links in delivery",
    )
    check(
        (c, result, style, items) == prepare(args, case, guide),
        "input changed during processing",
    )
    expected = bundle(True)
    names = {
        f.relative_to(args.output).as_posix()
        for f in args.output.rglob("*")
        if f.is_file()
    }
    check(names == set(expected), "unexpected or missing files")
    for path, data in expected.items():
        check(
            under(args.output, path).read_bytes() == data, f"readback mismatch: {path}"
        )
    actual = read_json(under(args.output, "result.json"))
    compare(actual, result, "result")
    check_previews(c, expected.__getitem__)
    status = check_contract(case, actual, names, preview_verified=True)
    reviewed = {"inspect output_contract.files"} | {
        "inspect output_contract.result.json." + k for k in result
    }
    check(set(status["manual_review"]) <= reviewed, "unresolved output requirements")
    status["station_checks"] = status.pop("manual_review")
    status["manual_review"] = []
    reports = [
        {
            "id": r["id"],
            "visual": verify_pixels(
                expected[r["svg"]], expected[r["png"]], args.engine, guide=guide
            ),
        }
        for r, _, _ in items
    ]
    outcome = {
        "state": "checked",
        "contract": status,
        "figures": reports,
        "hashes": {k: digest(v) for k, v in expected.items()},
        "scope": "原稿、测站、箭头、文件及预览已核对。待真人评价。",
    }
    write_json(args.work / "verification.json", outcome)
    print(
        json.dumps(
            {
                "state": "checked",
                "figures": len(reports),
                "audit": str(args.work / "verification.json"),
                "scope": outcome["scope"],
            },
            ensure_ascii=False,
        )
    )


def extend(args, profile):
    check(
        profile["content_sha256"] == profile_fingerprint(profile),
        "station profile changed",
    )
    check(
        not args.adapt and not args.art,
        "extension only supports a standalone grouped SVG",
    )
    data = args.source.read_bytes()
    receipt = classify(profile, data)
    check(
        not args.require_distinct or receipt["relation"] == "different_unconfirmed",
        "source may be replayed",
    )
    style = profile["style"]
    guide = {"preview": profile["preview"]}
    row = {
        "id": args.id,
        "src": args.source.name,
        "svg": args.id + ".svg",
        "png": args.id + ".png",
    }
    svg = restyle(data, style, "add")
    png = render(svg, size_for(svg, guide), args.engine)[0]
    report = audit(row, data, svg, style, "add")
    report.update(source_comparison=receipt, png_sha256=digest(png))
    verify_pixels(svg, png, args.engine, guide=guide)
    check(
        data == args.source.read_bytes() and profile == read_json(args.profile),
        "extension inputs changed",
    )
    deliver(
        {row["svg"]: svg, row["png"]: png, "result.json": json_bytes(report)},
        args.output,
    )
    print(
        json.dumps(
            {"state": "checked", "id": args.id, "source_comparison": receipt},
            ensure_ascii=False,
        )
    )
