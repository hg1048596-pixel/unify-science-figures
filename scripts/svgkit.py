"""Static SVG operations. No network or active document features."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import math
import re
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

SVG = "http://www.w3.org/2000/svg"
XLINK = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG)
ET.register_namespace("xlink", XLINK)


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def under(root, name):
    """Only relative, portable, contained paths. Never interpret a URL as a path."""
    check(
        isinstance(name, str) and name and "\\" not in name and ":" not in name,
        f"expected a relative file path, got {name!r}",
    )
    rel = PurePosixPath(name)
    check(
        not rel.is_absolute() and ".." not in rel.parts and name == str(rel) and rel.parts,
        f"non-canonical path {name!r}",
    )
    root = Path(root).resolve()
    path = root.joinpath(*rel.parts)
    check(root in path.resolve().parents, f"outside {root}: {name}")
    return path


def unique(pairs):
    result = {}
    for key, val in pairs:
        check(key not in result, f"duplicate JSON key {key!r}")
        result[key] = val
    return result


def read_json(path):
    def nonfinite(value):
        raise ValueError(f"non-finite JSON value {value}")

    return json.loads(
        Path(path).read_text(encoding="utf-8-sig"),
        object_pairs_hook=unique,
        parse_constant=nonfinite,
    )


def json_bytes(obj):
    return (json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(json_bytes(obj))


def tag(el):
    return el.tag.rsplit("}", 1)[-1]


def element(name, attrs=None):
    return ET.Element("{" + SVG + "}" + name, attrs or {})


def textof(el):
    return "".join(el.itertext())


def xml(root):
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def length(value):
    m = re.fullmatch(
        r"\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?)\s*(px|mm|cm|in|pt|pc)?\s*", str(value)
    )
    check(m, f"expected a fixed SVG length, got {value!r}")
    return (
        float(m[1])
        * {None: 1, "px": 1, "mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96, "pt": 96 / 72, "pc": 16}[
            m[2]
        ]
    )


def box4(seq):
    if isinstance(seq, str):
        seq = re.split(r"[,\s]+", seq.strip())
    check(isinstance(seq, (list, tuple)) and len(seq) == 4, f"bad box {seq!r}")
    vals = [float(x) for x in seq]
    check(all(math.isfinite(x) for x in vals) and min(vals[2:]) > 0, f"invalid extent {seq}")
    return tuple(vals)


def viewbox(root):
    if "viewBox" in root.attrib:
        return box4(root.get("viewBox"))
    return box4((0, 0, length(root.get("width")), length(root.get("height"))))


def dimensions(root):
    _, _, w, h = viewbox(root)
    dims = []
    for key, fallback in (("width", w), ("height", h)):
        value = root.get(key, "")
        dims.append(length(value) if value and "%" not in value else fallback)
    check(all(0 < x < 1e6 for x in dims), f"invalid viewport {dims}")
    return dims


def num(x):
    return format(float(x), ".10g")


URL = re.compile(r"""url\s*\(\s*['"]?([^'")\s]+)['"]?\s*\)""", re.IGNORECASE)
INERT = {
    "script",
    "foreignObject",
    "iframe",
    "set",
    "animate",
    "animateMotion",
    "animateTransform",
    "animateColor",
    "discard",
    "handler",
    "audio",
    "video",
}


def clean_css(s):
    norm = re.sub(r"/\*.*?\*/", "", s, flags=re.DOTALL)
    check(
        not re.search(
            r"@import|expression\s*\(|javascript:|\\[a-fA-F0-9]|-moz-binding|@font-face",
            norm,
            re.IGNORECASE,
        ),
        "use static SVG without external CSS, scripts or font imports",
    )
    check(
        len(URL.findall(norm)) == len(re.findall(r"url\s*\(", norm, re.IGNORECASE)),
        "ambiguous CSS resource",
    )
    for ref in URL.findall(norm):
        check(ref.startswith("#"), f"external CSS reference {ref[:80]!r}")


def safe_tree(root):
    check(tag(root) == "svg", "expected SVG root")
    ids, refs = set(), set()
    for el in root.iter():
        name = tag(el)
        check(name not in INERT, f"unsupported active SVG element {name}")
        key = el.get("id")
        if key:
            check(key not in ids, f"duplicate SVG id {key}")
            ids.add(key)
        if name == "style":
            style = textof(el)
            clean_css(style)
            refs.update(x[1:] for x in URL.findall(style))
        for k, v in el.attrib.items():
            attr = k.rsplit("}", 1)[-1]
            check(
                not attr.lower().startswith("on") and attr not in {"src", "base"},
                f"unsupported active attribute {attr}",
            )
            if attr == "href":
                if v.startswith("#"):
                    refs.add(v[1:])
                else:
                    check(
                        name == "image"
                        and re.fullmatch(
                            r"data:image/(?:png|jpeg|webp);base64,[a-zA-Z0-9+/=\s]+", v
                        ),
                        f"embed local images before rendering, unexpected href {v[:70]!r}",
                    )
            if attr == "style" or "url" in v.lower() and attr != "href":
                clean_css(v)
                refs.update(x[1:] for x in URL.findall(v))
    check(not refs - ids, f"unresolved SVG references: {sorted(refs - ids)[:20]}")


def parse(data):
    if isinstance(data, (str, Path)):
        data = Path(data).read_bytes()
    text = data.decode("utf-8-sig")
    check(
        not re.search(r"<!ENTITY|<!DOCTYPE[^>]*\[|<\?xml-stylesheet", text, re.IGNORECASE),
        "unsupported entity, DTD subset or external stylesheet",
    )
    text = re.sub(r"<!DOCTYPE[^>]*>", "", text, count=1, flags=re.IGNORECASE)
    root = ET.fromstring(text)
    for el in root.iter():
        if not el.tag.startswith("{"):
            el.tag = "{" + SVG + "}" + el.tag
    safe_tree(root)
    return root


# Select against a frozen preorder, so adding the first icon cannot shift @indices.
ATOM = re.compile(r"""([.#])([\w:-]+)|\[([\w:-]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]+)))?\]""")
PIECE = re.compile(r"(?:\[[^\]]*\]|[^\s\[]+)+")


def simple(s):
    start = re.match(r"^([A-Za-z_][\w-]*|\*)?", s)
    name, i = start[1], start.end()
    attrs = []
    while i < len(s):
        m = ATOM.match(s, i)
        check(m, f"unsupported selector {s!r} (try #id, tag.class, [attr=value] or @index)")
        if m[1]:
            attrs.append((m[1], m[2]))
        else:
            attrs.append((m[3], next((v for v in m.groups()[3:] if v is not None), None)))
        i = m.end()

    def match(el):
        if name not in (None, "*", tag(el)):
            return False
        for k, v in attrs:
            if k == ".":
                if v not in el.get("class", "").split():
                    return False
            elif k == "#":
                if el.get("id") != v:
                    return False
            elif k not in el.attrib or v is not None and el.get(k) != v:
                return False
        return True

    return match


class Index:
    def __init__(self, root, original=None):
        self.root = root
        self.nodes = [e for e in root.iter() if original is None or e in original.ord]
        self.ord = {
            el: i if original is None else original.ord[el] for i, el in enumerate(self.nodes)
        }
        self.numbered = {i: el for el, i in self.ord.items()}
        self.up = {c: el for el in root.iter() for c in el}

    def ancestors(self, el):
        while el in self.up:
            el = self.up[el]
            yield el

    def key(self, el):
        key = el.get("id", "")
        return "#" + key if re.fullmatch(r"[\w:-]+", key) else "@" + str(self.ord[el])

    def by_id(self, ident):
        hits = [el for el in self.nodes if el.get("id") == ident]
        check(len(hits) == 1, f"expected one element with id {ident!r}, got {len(hits)}")
        return hits[0]

    def select(self, selector, count=None):
        selectors = [selector] if isinstance(selector, str) else selector
        check(isinstance(selectors, list) and selectors, "select needs a selector or array")
        found = set()
        for s in selectors:
            check(isinstance(s, str) and s.strip(), f"bad selector {s!r}")
            if re.fullmatch(r"@\d+", s):
                idx = int(s[1:])
                if idx in self.numbered:
                    found.add(self.numbered[idx])
                continue
            parts = PIECE.findall(s)
            check(
                parts and "".join(parts) == re.sub(r"\s+(?![^\[]*\])", "", s),
                f"bad selector {s!r}",
            )
            tests = [simple(x) for x in reversed(parts)]
            for el in self.nodes:
                if tests[0](el):
                    parents = self.ancestors(el)
                    if all(any(t(p) for p in parents) for t in tests[1:]):
                        found.add(el)
        check(
            count is None or len(found) == count,
            f"{selector!r} matched {len(found)}, expected {count}",
        )
        return sorted(found, key=self.ord.get)

    def summary(self):
        rows = []
        for i, el in enumerate(self.nodes):
            row = {"at": f"@{i}", "tag": tag(el), "parent": self.key(self.up[el]) if i else None}
            row["attributes"] = {
                k: (v if len(v) <= 160 else v[:130] + "…") for k, v in el.attrib.items()
            }
            if tag(el) in {"style", "title", "desc", "text", "tspan", "textPath"}:
                row["text"] = textof(el)
            rows.append(row)
        return rows


PAINT = {
    "fill",
    "fill-opacity",
    "stroke",
    "stroke-width",
    "stroke-dasharray",
    "stroke-dashoffset",
    "stroke-linecap",
    "stroke-linejoin",
    "stroke-miterlimit",
    "stroke-opacity",
    "color",
    "font-size",
    "font-family",
    "font-weight",
    "font-style",
    "font-variant",
    "letter-spacing",
    "word-spacing",
    "text-decoration",
    "paint-order",
    "stop-color",
    "stop-opacity",
    "flood-color",
    "lighting-color",
    "vector-effect",
    "shape-rendering",
    "text-rendering",
}
LABEL = {
    "x",
    "y",
    "dx",
    "dy",
    "text-anchor",
    "dominant-baseline",
    "alignment-baseline",
    "textLength",
    "lengthAdjust",
    "baseline-shift",
}


def declarations(s):
    return [
        (k.strip(), v.strip())
        for part in s.split(";")
        if ":" in part
        for k, v in [part.split(":", 1)]
    ]


def explicit_transform(el):
    """Convert common CSS transforms to portable SVG syntax, or stop on ambiguity."""
    style = dict(declarations(el.get("style", "")))
    if not (set(style) & {"transform", "translate", "rotate", "scale", "transform-origin"}):
        return
    check(
        not set(style) & {"translate", "rotate", "scale"},
        "normalize independent CSS transform properties in a working copy",
    )
    origin = style.pop("transform-origin", el.get("transform-origin", "0 0"))
    check(
        all(x in {"0", "0px", "0%"} for x in origin.split()),
        f"resolve non-default transform-origin {origin!r} to an SVG matrix",
    )
    value = style.pop("transform", el.get("transform", "none"))
    value = re.sub(r"\s*!important\s*$", "", value, flags=re.IGNORECASE)
    parts = list(re.finditer(r"([a-zA-Z]+)\(([^()]*)\)", value))
    if value.strip() == "none":
        el.attrib.pop("transform", None)
    else:
        check(
            parts
            and re.sub(r"\s+", "", "".join(m[0] for m in parts)) == re.sub(r"\s+", "", value),
            f"resolve CSS transform {value!r} to an SVG matrix",
        )
        transforms = []
        for op in parts:
            name = op[1]
            args = re.split(r"[,\s]+", op[2].strip())
            if name in {"translate", "translateX", "translateY"}:
                args = [num(length(v)) for v in args]
                if name == "translateX":
                    name, args = "translate", [args[0], "0"]
                if name == "translateY":
                    name, args = "translate", ["0", args[0]]
            elif name in {"scale", "scaleX", "scaleY", "matrix"}:
                args = [num(v) for v in args]
                if name == "scaleX":
                    name, args = "scale", [args[0], "1"]
                if name == "scaleY":
                    name, args = "scale", ["1", args[0]]
            elif name in {"rotate", "skewX", "skewY"}:
                args = [num(v.removesuffix("deg")) for v in args]
            else:
                raise ValueError(f"resolve unsupported CSS transform {name} first")
            check(
                len(args)
                in {
                    "translate": {1, 2},
                    "scale": {1, 2},
                    "matrix": {6},
                    "rotate": {1, 3},
                    "skewX": {1},
                    "skewY": {1},
                }[name],
                f"bad transform {op[0]}",
            )
            transforms.append(f"{name}({','.join(args)})")
        el.set("transform", " ".join(transforms))
    if style:
        el.set("style", ";".join(f"{k}:{v}" for k, v in style.items()))
    else:
        el.attrib.pop("style", None)


def paint(el, patch, *, important=False):
    name = tag(el)
    check(isinstance(patch, dict) and patch, "empty style override")
    legal = PAINT | (LABEL if name in {"text", "tspan", "textPath"} else set())
    if name == "rect":
        legal = legal | {"rx", "ry"}
    check(set(patch) <= legal, f"{name}: unsupported properties {sorted(set(patch) - legal)}")
    old = declarations(el.get("style", ""))
    css = [(k, v) for k, v in old if k not in patch]
    for k, v in patch.items():
        check(
            isinstance(v, (int, float, str))
            and str(v).strip()
            and not any(c in str(v) for c in ";{}!"),
            f"invalid {k} value {v!r}",
        )
        val = str(v).strip()
        clean_css(val)
        el.set(k, val)
        if k not in {"textLength", "lengthAdjust", "dx", "dy"}:
            flag = " !important" if important else ""
            css.append((k, val + flag))
    if css:
        el.set("style", ";".join(f"{k}:{v}" for k, v in css))
    else:
        el.attrib.pop("style", None)


def bounds(el, ix=None):
    style = dict(declarations(el.get("style", "")))

    def get(attr):
        return length(style.get(attr, el.get(attr, 0)))

    if tag(el) in {"circle", "ellipse"}:
        rx, ry = (get("r"), get("r")) if tag(el) == "circle" else (get("rx"), get("ry"))
        return box4((get("cx") - rx, get("cy") - ry, 2 * rx, 2 * ry))
    if tag(el) == "use" and ix is not None:
        ref = el.get("href") or el.get("{" + XLINK + "}href", "")
        check(ref.startswith("#"), "a use slot needs a local fragment")
        target = ix.by_id(ref[1:])
        if tag(target) in {"rect", "ellipse", "circle", "image"}:
            check(not target.get("transform"), "give an explicit box for transformed use artwork")
            x, y, w, h = bounds(target)
            return box4((x + get("x"), y + get("y"), w, h))
        check(tag(target) in {"svg", "symbol"}, "supply a local box for this use slot")
    return box4((get("x"), get("y"), get("width"), get("height")))


def namespace_asset(root, prefix):
    """Protect local paints, clip paths, markers and fragment links across repeats."""
    rename = {e.get("id"): prefix + "-" + e.get("id") for e in root.iter() if e.get("id")}

    def urls(value):
        return URL.sub(lambda m: "url(#" + rename[m[1][1:]] + ")", value)

    for el in root.iter():
        for k, v in list(el.attrib.items()):
            if k == "id":
                el.set(k, rename[v])
            elif k.rsplit("}", 1)[-1] == "href" and v.startswith("#"):
                el.set(k, "#" + rename[v[1:]])
            elif k in ("aria-labelledby", "aria-describedby"):
                el.set(k, " ".join(rename.get(x, x) for x in v.split()))
            elif "url" in v.lower():
                el.set(k, urls(v))


def make_icon(asset_data, suffix, prefix, box, attrs):
    x, y, width, height = box4(box)
    wrapper = element("g", {"id": prefix, **attrs})
    if suffix == ".svg":
        inner = parse(asset_data)
        namespace_asset(inner, prefix)
        left, top, w, h = viewbox(inner)
        scale = min(width / w, height / h)
        xx, yy = x + (width - w * scale) / 2, y + (height - h * scale) / 2
        # A <g> transform alone does not establish a viewport. Percentages in
        # artwork would resolve against the whole figure and paint over other nodes.
        group = element(
            "g",
            {
                "fill": "#000000",
                "stroke": "none",
                "color": "#000000",
                "stroke-width": "1",
                "stroke-dasharray": "none",
                "stroke-linecap": "butt",
                "stroke-linejoin": "miter",
                "fill-opacity": "1",
                "stroke-opacity": "1",
            },
        )
        frame = {
            "x": num(xx),
            "y": num(yy),
            "width": num(w * scale),
            "height": num(h * scale),
            "viewBox": " ".join(map(num, (left, top, w, h))),
            "preserveAspectRatio": "xMidYMid meet",
            "overflow": "hidden",
        }
        inner.attrib.update(frame)
        inline = [(k, v) for k, v in declarations(inner.get("style", "")) if k not in frame]
        if inline:
            inner.set("style", ";".join(f"{k}:{v}" for k, v in inline))
        else:
            inner.attrib.pop("style", None)
        group.append(inner)
        wrapper.append(group)
    else:
        check(
            suffix in {".png", ".jpg", ".jpeg"}
            and (
                asset_data.startswith(b"\x89PNG\r\n\x1a\n")
                if suffix == ".png"
                else asset_data.startswith(b"\xff\xd8\xff")
            ),
            f"invalid raster asset {suffix}",
        )
        mime = "png" if suffix == ".png" else "jpeg"
        uri = "data:image/" + mime + ";base64," + base64.b64encode(asset_data).decode("ascii")
        wrapper.append(
            element(
                "image",
                {
                    "x": num(x),
                    "y": num(y),
                    "width": num(width),
                    "height": num(height),
                    "preserveAspectRatio": "xMidYMid meet",
                    "{" + XLINK + "}href": uri,
                },
            )
        )
    return wrapper


def replace_or_add(ix, original, icon, mode):
    if mode == "append":
        check(tag(original) in {"svg", "g"}, "append requires a group or SVG")
        original.append(icon)
    else:
        check(mode == "replace" and original in ix.up, "replace only an existing icon slot")
        check(
            not any(tag(child) in {"text", "textPath", "tspan"} for child in original.iter()),
            "icon replacement would drop live text; target the graphic only",
        )
        parent = ix.up[original]
        n = list(parent).index(original)
        # Keep the target's coordinate system and fragment id, discard its old paint.
        layout = {"clip-path", "mask", "visibility", "display"}
        envelope = element(
            "g",
            {
                k: v
                for k, v in original.attrib.items()
                if k in {"transform", "id", "aria-label", "aria-labelledby", "role"} | layout
                or k.startswith("data-")
            },
        )
        envelope.attrib.update(
            {k: v for k, v in declarations(original.get("style", "")) if k in layout}
        )
        envelope.append(icon)
        envelope.tail = original.tail
        parent.remove(original)
        parent.insert(n, envelope)


def without_group(root, ident):
    trial = copy.deepcopy(root)
    ix = Index(trial)
    target = ix.by_id(ident)
    target.set("style", "display:none")
    target.set("display", "none")
    return xml(trial)
