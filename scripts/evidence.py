"""Second opinion from raw XML, raw glossary and reference colours.

No renderer reports, generated role map, master table, usage counts, generated
plan, label translator or declared success flag are consulted here. Low-level
XML parsing, CSS expansion and transform units are shared utilities.
"""

import csv
import io
import math
import re
from collections import Counter, defaultdict

from appearance import target_scale
from masters import compile_css
from svgkit import Index, check, digest, length, parse, read_json, tag, under, viewbox


def words(node):
    return "".join(node.itertext())


def key(s):
    return re.sub(r"[\s_-]", "", str(s).casefold())


def glossary(path, custom):
    if not path:
        return []
    data = path.read_text(encoding="utf-8-sig")
    reader = csv.reader(
        io.StringIO(data), delimiter="\t" if "\t" in data.splitlines()[0] else ","
    )
    names = next(reader)

    def column(role, aliases):
        indices = [
            i
            for i, name in enumerate(names)
            if key(name) in aliases.split() or custom.get(role) == name
        ]
        check(len(indices) <= 1, "duplicate restriction in original glossary")
        return indices[0] if indices else None

    a = column(
        "from",
        "source from old alias original raw sourceterm oldterm before variant 原术语 原词 旧术语 旧名称 原文 原名称 原始术语",
    )
    b = column(
        "to",
        "preferred canonical target new to standard standardterm newterm targetterm after replacement 规范词 标准术语 标准名称 新名称 统一术语 目标词 规范术语 规范名称 标准词",
    )
    f = column(
        "figure",
        "图号 图编号 适用图号 页码 图id 限定图号 figure figureid panelid panel page pageid diagramid",
    )
    r = column(
        "scope",
        "适用范围 作用域 适用角色 对象类型 角色 范围 scope role appliesto textrole targetrole",
    )
    check(
        a is not None and b is not None,
        "independent glossary has no source or destination",
    )
    for i, n in enumerate(names):
        if i not in [a, b, r, f]:
            check(
                key(n)
                in (
                    "notes",
                    "note",
                    "description",
                    "comment",
                    "comments",
                    "memo",
                    "备注",
                    "说明",
                ),
                f"unresolved restriction {n}",
            )
    table = []
    for line in reader:
        if not line:
            continue
        check(len(line) == len(names), "bad glossary row length")
        scope = line[r].strip().casefold() if r is not None else "*"
        ids = (
            [t.strip().casefold() for t in re.split("[,，、;；|]", line[f])]
            if f is not None
            else ["*"]
        )
        table.append((line[a].strip(), line[b].strip(), scope, ids))
    return table


def tokens(node):
    return set(
        (node.get("class", "") + " " + node.get("data-role", "")).casefold().split()
    )


def category(ix, node):
    route = [node, *ix.ancestors(node)]
    if any(
        tokens(o) & {"legend", "legend-key", "legend-item", "colorbar", "colourbar"}
        or re.fullmatch(r"legend(?:[-_].*)?", o.get("id", ""), re.I)
        for o in route
    ):
        return "legend"
    if tokens(node) & {"heading", "headline", "title", "figure-title"}:
        return "heading"
    if tokens(node) & {
        "value",
        "caption",
        "note",
        "footnote",
        "annotation",
        "detail",
        "unit",
        "subtitle",
    }:
        return "note"
    if tokens(node) & {"eyebrow", "kicker"}:
        return "kicker"
    return "label"


def allowed(source, table, kind, fid, mode):
    options = {"", "all", "*", "any", "text", "global", "全部", kind}
    options.update(
        {
            "label": [
                "node",
                "stage",
                "node_label",
                "node-label",
                "labels",
                "标签",
                "节点",
                "节点标签",
                "节点名称",
            ],
            "heading": ["title", "标题"],
            "note": ["注释"],
            "legend": ["图例"],
        }.get(kind, [])
    )
    rules = {}
    for a, b, scope, ids in table:
        if scope not in options or not set(ids) & {
            "*",
            "",
            "all",
            "全部",
            "所有",
            fid.casefold(),
        }:
            continue
        check(rules.setdefault(a, b) == b, "conflicting authorized edits")
    if not rules:
        return source
    if mode == "exact":
        plain = source.strip()
        if plain not in rules:
            return source
        i = source.index(plain)
        return source[:i] + rules[plain] + source[i + len(plain) :]
    expr = (
        "(?:"
        + "|".join(re.escape(t) for t in sorted(rules, key=len, reverse=True))
        + ")"
    )
    if mode == "token":
        expr = r"(?<!\w)" + expr + r"(?!\w)"
    return re.sub(expr, lambda x: rules[x.group()], source)


def element_value(ix, node, attr):
    for e in [node, *ix.ancestors(node)]:
        inline = dict(
            (k.strip(), v.strip())
            for k, v in (
                p.split(":", 1) for p in e.get("style", "").split(";") if ":" in p
            )
        )
        v = inline.get(attr, e.get(attr))
        if v and v not in {"inherit", "unset"}:
            return v


def rgb(value):
    from PIL import ImageColor

    try:
        return "#" + bytes(ImageColor.getrgb(value)).hex()
    except (ValueError, TypeError, AttributeError):
        return None


def shapes(node):
    props = "d points width height x y x1 y1 x2 y2 cx cy rx ry r".split()
    return tuple(
        (tag(e), tuple((k, e.get(k)) for k in props if e.get(k) is not None))
        for e in node.iter()
        if tag(e)
        in {"path", "rect", "ellipse", "circle", "line", "polyline", "polygon"}
    )


def art_nodes(ix):
    for e in ix.nodes:
        if any(
            tag(p) in {"defs", "marker", "clipPath", "mask", "pattern", "symbol"}
            for p in ix.ancestors(e)
        ):
            continue
        if tag(e) in {
            "g",
            "image",
            "path",
            "rect",
            "circle",
            "ellipse",
            "use",
            "svg",
            "polygon",
        } and (
            e.get("data-box")
            or tokens(e)
            & {
                "artwork",
                "icon",
                "slot",
                "pictogram",
                "glyph",
                "icon-slot",
                "asset-slot",
                "node-icon",
                "placeholder",
                "illustration",
            }
        ):
            if not any(
                tokens(p) & {"icon", "artwork", "slot", "glyph", "pictogram"}
                for p in ix.ancestors(e)
            ):
                yield e


def stage(ix, node):
    for p in [node, *ix.ancestors(node)]:
        for a in (
            "data-stage",
            "data-stage-id",
            "data-object",
            "data-meaning",
            "data-semantic",
        ):
            if p.get(a):
                return p.get(a)


def graphics(doc):
    raw = parse(doc)
    compile_css(raw)
    return Index(raw)


def expected_sizes(style, guide):
    """Read dimensions directly, independently of the paint resolver."""
    table = {}

    def leaves(o, prefix=""):
        for k, v in o.items():
            name = prefix + key(k)
            if isinstance(v, dict):
                yield from leaves(v, name + ".")
            else:
                yield name, v

    flat = dict(leaves(style))
    for name, paths in {
        "font-size": "roles.label.fontsize roles.label.size styles.label.fontsize label.fontsize label.size typography.fontsizepx typography.fontsize font.sizepx font.size fontsizepx fontsize labelfontsize type.labelpx",
        "stroke-width": "roles.route.strokewidth roles.arrow.strokewidth roles.edge.strokewidth styles.route.strokewidth route.strokewidth edge.width arrow.width arrowwidthpx arrowwidth edgewidthpx edgewidth connectorwidthpx connectorwidth",
        "frame-width": "roles.frame.strokewidth roles.node.strokewidth styles.frame.strokewidth frame.strokewidth borderwidthpx borderwidth nodestrokewidthpx nodestrokewidth",
    }.items():
        role = {
            "font-size": "label.font-size",
            "stroke-width": "route.stroke-width",
            "frame-width": "frame.stroke-width",
        }[name]
        hint = guide.get("style_keys", {}).get(role)
        paths = ([key(hint)] if hint else []) + paths.split()
        v = next((flat[p] for p in paths if p in flat), None)
        if (
            name == "stroke-width"
            and v is None
            and type(flat.get("stroke")) in (float, int)
            and not set(flat) & {"strokewidth", "strokewidthpx", "linewidth"}
        ):
            v = flat["stroke"]
        if v is not None:
            table[name] = length(v)
    return table


def protected_pixels(original, final, engine):
    from preview import render, render_size
    from PIL import Image, ImageChops

    size = render_size(parse(original), {"scale": 1})
    pair = []
    for doc in (original, final):
        data, _ = render(doc, size, engine)
        pair.append(Image.open(io.BytesIO(data)).convert("RGBA"))
    delta = ImageChops.difference(*pair)
    peak = max(v[1] for v in delta.getextrema())
    check(peak <= 5, f"locked page changed visibly, peak channel difference {peak}")
    return peak


def read_series(root, rows, guide, style_file, term_file):
    baseline = {}
    table = glossary(term_file, guide.get("term_columns", {}))
    style = read_json(style_file)
    sizes = expected_sizes(style, guide)
    for row in rows:
        source = under(root, row["src"]).read_bytes()
        ix = graphics(source)
        baseline[str(row["id"])] = (ix, source)
    return baseline, table, sizes, style


def review(root, rows, guide, style_file, term_file, output, engine):
    baseline, table, sizes, style = read_series(
        root, rows, guide, style_file, term_file
    )
    expected_art = defaultdict(list)
    for k, (ix, doc) in baseline.items():
        for e in art_nodes(ix):
            st = stage(ix, e)
            if (
                st
                and str(guide.get("master_panels", {}).get(st, "")) == k
                and shapes(e)
            ):
                expected_art[st].append(shapes(e))
    reports = []
    for row in rows:
        fid = str(row["id"])
        a, doc = baseline[fid]
        blob = under(output, row["svg"]).read_bytes()
        b = graphics(blob)
        check(viewbox(a.root) == viewbox(b.root), fid + " canvas changed")
        result = {
            "id": fid,
            "source_sha256": digest(doc),
            "text_checks": 0,
            "protected_colors": 0,
            "size_checks": 0,
            "art_checks": 0,
            "connector_checks": 0,
        }
        if fid in guide.get("locked_panels", []):
            result["locked_peak"] = protected_pixels(doc, blob, engine)

        def measure(element, prop, size):
            value = element_value(b, element, prop)
            scale = (
                1
                if guide.get("size_space", style.get("size_space")) == "local"
                else target_scale(b, element)
            )
            check(
                value is not None
                and math.isclose(length(value) * scale, size, abs_tol=1e-3),
                f"{fid} {b.key(element)} displayed {prop} from {value}, need {size}",
            )
            result["size_checks"] += 1

        def visible(ix, o):
            return not any(
                tag(x) in {"defs", "clipPath", "marker", "pattern", "mask", "symbol"}
                or x.get("data-asset-id")
                for x in ix.ancestors(o)
            )

        def texts(ix):
            return [e for e in ix.nodes if tag(e) == "text" and visible(ix, e)]

        src = texts(a)
        dest = texts(b)
        if any(tag(o) == "use" for o in a.nodes):
            # Symbol references can expand into several instances. Cross-check the originals with stable IDs.
            src = [o for o in src if o.get("id")]
            dest = [b.by_id(o.get("id")) for o in src]
        check(len(src) == len(dest), fid + " changed visible text count")
        for before, after in zip(src, dest):
            role = category(a, before)
            for selector_role, sel in guide.get("selectors", {}).items():
                if selector_role in (
                    "note",
                    "heading",
                    "kicker",
                    "label",
                ) and before in a.select(sel):
                    role = selector_role
            wanted = allowed(
                words(before), table, role, fid, guide.get("term_mode", "exact")
            )
            check(
                words(after) == wanted,
                f"{fid} {a.key(before)} unauthorized text: {words(after)!r}, expected {wanted!r}",
            )
            check(
                all(
                    before.get(k) == after.get(k)
                    for k in ("x", "y", "dx", "dy", "transform")
                ),
                fid + " changed label position",
            )
            result["text_checks"] += 1
            if "font-size" in sizes and role == "label":
                measure(after, "font-size", sizes["font-size"])
                for child in after.iter():
                    if child is after or tag(child) != "tspan" or not child.text:
                        continue
                    if any(
                        (
                            element_value(b, o, "baseline-shift")
                            not in (None, "baseline", "0", "0px")
                            or o.get("dy") not in (None, "0", "0px")
                            or tokens(o) & {"sup", "sub", "superscript", "subscript"}
                        )
                        for o in [child, *b.ancestors(child)]
                    ):
                        continue
                    measure(child, "font-size", sizes["font-size"])
        direct = {e.get("id"): e for e in b.nodes if e.get("id")}
        keys = set(guide.get("legend_rules", {}))
        for e in a.nodes:
            if category(a, e) == "legend" and tag(e) in {
                "rect",
                "ellipse",
                "circle",
                "polygon",
            }:
                color = rgb(element_value(a, e, "fill"))
                if color:
                    keys.add(color)
        for o in a.nodes:
            if not visible(a, o):
                continue
            match = direct.get(o.get("id"))
            if match is None:
                continue
            if tag(o) in {
                "rect",
                "ellipse",
                "circle",
                "path",
                "line",
                "polygon",
                "polyline",
            } and not tokens(o) & {"slot", "icon", "placeholder", "glyph"}:
                if any(
                    tokens(v) & {"icon", "slot", "artwork", "glyph"}
                    for v in a.ancestors(o)
                ):
                    continue
                marked = any(
                    k in x.attrib
                    for x in [o, *a.ancestors(o)]
                    for k in (
                        "data-state",
                        "data-value",
                        "data-category",
                        "data-condition",
                        "data-preserve-color",
                        "data-series",
                    )
                )
                for attr in ("fill", "stroke"):
                    original = rgb(element_value(a, o, attr))
                    if original and (marked or original in keys):
                        check(
                            original == rgb(element_value(b, match, attr)),
                            f"{fid} {a.key(o)} protected {attr} changed",
                        )
                        result["protected_colors"] += 1
            if (
                tag(o) == "rect"
                and "frame-width" in sizes
                and tokens(o) & {"frame", "node-box", "node-shape"}
            ):
                measure(match, "stroke-width", sizes["frame-width"])
            if tag(o) in {"path", "polyline", "line", "polygon"} and (
                tokens(o) & {"edge", "route", "arrow", "connector", "flow", "link"}
                or o.get("marker-end")
                or o.get("marker-start")
            ):
                for attr in (
                    "marker-start",
                    "marker-mid",
                    "marker-end",
                    "data-from",
                    "data-to",
                    "transform",
                    "x1",
                    "x2",
                    "y1",
                    "y2",
                    "points",
                ):
                    check(
                        element_value(a, o, attr) == element_value(b, match, attr),
                        f"{fid} {a.key(o)} changed {attr}",
                    )
                if "stroke-width" in sizes and category(a, o) != "legend":
                    measure(match, "stroke-width", sizes["stroke-width"])
                result["connector_checks"] += 1
        embedded = [n for n in b.nodes if n.get("data-asset-id")]
        raw = list(art_nodes(a))
        if not any(tag(o) == "use" for o in a.nodes):
            check(
                len(embedded) >= len(raw),
                f"{fid} {len(raw)} source icons or slots, only {len(embedded)} embedded",
            )
            declared = Counter(stage(a, e) for e in raw if stage(a, e))
            arrived = Counter(
                o.get("data-stage", "").split(" [", 1)[0] for o in embedded
            )
            check(
                not (declared - arrived),
                f"{fid} missing declared stage {declared - arrived}",
            )
        for instance in embedded:
            st = instance.get("data-stage")
            if st in expected_art:
                check(
                    shapes(instance) in expected_art[st],
                    f"{fid} {st} icon differs from approved geometry",
                )
                result["art_checks"] += 1
        result["embedded"] = len(embedded)
        reports.append(result)
    return reports
