"""Resolve declared resources and apply only authorized changes to object outlines and empty slots."""

from __future__ import annotations

import re
from pathlib import Path

from originals import (
    declared,
    dotted,
    frame_label,
    input_file,
    layout,
    read_style,
    translate,
    tree,
)
from svgkit import (
    Index,
    bounds,
    box4,
    check,
    declarations,
    element,
    num,
    read_json,
    tag,
    under,
)


def resource(root, case, guide, kind):
    aliases, default, ext = {
        "style": (
            ("style", "style_file", "style_path", "style_json", "style_config"),
            "style.json",
            ".json",
        ),
        "terms": (
            (
                "terms",
                "terms_file",
                "terms_csv",
                "terminology",
                "terms_path",
                "glossary",
            ),
            "terms.csv",
            (".csv", ".tsv"),
        ),
        "assets": (
            (
                "assets_map",
                "asset_map",
                "assets_map_file",
                "assets_file",
                "asset_mapping",
                "assets_map_path",
            ),
            "assets_map.json",
            ".json",
        ),
    }[kind]
    explicit = set()
    for owner in (case, case.get("inputs"), guide):
        if not isinstance(owner, dict):
            continue
        for key in aliases:
            val = owner.get(key)
            if isinstance(val, dict):
                val = next(
                    (val.get(k) for k in ("path", "src", "file") if val.get(k)), None
                )
            if not isinstance(val, str) or not val.lower().endswith(ext):
                continue
            name = val.removeprefix("/input/").removeprefix("./")
            path = under(root, name)
            if not path.is_file() and "/" not in name and "/" not in val:
                path = input_file(root, name, True)
            check(path.is_file(), f"missing declared {kind}: {val}")
            explicit.add(path.resolve())
    check(len(explicit) <= 1, f"conflicting {kind} references {explicit}")
    if explicit:
        return explicit.pop()
    return input_file(root, default, kind == "style")


def role_options(style, guide):
    """Keep reusable settings separate from page-specific source selectors."""
    opts = {
        k: v
        for k, v in guide.items()
        if k
        in (
            "legend_rules",
            "term_columns",
            "selectors",
            "labels",
            "glyph_box",
            "stage_sizes",
            "icon_boxes",
            "term_mode",
            "preview",
            "size_space",
            "span_targets",
            "join_plain_spans",
            "master_px",
            "style_keys",
            "reviewed_style",
            "frame_shape",
            "insets",
        )
    }
    for path in (
        "roles.frame.shape",
        "styles.node.shape",
        "node.shape",
        "frame.shape",
        "node_shape",
        "nodeShape",
        "frame_shape",
    ):
        val = dotted(style, path)
        if val:
            check(
                opts.setdefault("frame_shape", val) == val,
                "conflicting shape instructions",
            )
    return opts


def shape_frame(e, ix, wanted):
    name = re.sub("[-_ ]", "", str(wanted).lower())
    name = {
        "rectangle": "rect",
        "roundedrect": "rect",
        "roundedrectangle": "rect",
        "oval": "ellipse",
    }.get(name, name)
    check(name in {"rect", "ellipse", "circle"}, f"inspect requested shape {wanted}")
    if tag(e) == name:
        return
    check(
        tag(e) in {"rect", "circle", "ellipse"} and not e.get("data-preserve-shape"),
        f"inspect {ix.key(e)}. Only ordinary frame primitives can change outline.",
    )
    x, y, w, h = bounds(e, ix)
    geom = {"x", "y", "cx", "cy", "r", "rx", "ry", "width", "height"}
    for key in geom:
        e.attrib.pop(key, None)
    css = [(k, v) for k, v in declarations(e.attrib.pop("style", "")) if k not in geom]
    if css:
        e.set("style", ";".join(k + ":" + v for k, v in css))
    if name == "rect":
        values = dict(x=x, y=y, width=w, height=h)
    else:
        values = dict(cx=x + w / 2, cy=y + h / 2)
        if name == "circle":
            check(abs(w - h) < 1e-6, "a circle would change frame bounds")
            values.update(r=w / 2)
        else:
            values.update(rx=w / 2, ry=h / 2)
    e.tag = element(name).tag
    e.attrib.update({k: num(v) for k, v in values.items()})


def source_tree(file, ident, guide, style, terms):
    """Make a working copy. A pictured icon must use replacement, never an overlaid second copy."""
    ix = tree(file)
    from rules import preserve, auto_bounds

    preserve(ix, guide)
    auto_bounds(ix, ident, guide)
    opts = role_options(style, guide)
    shapes = opts.get("frame_shape")
    insets = opts.get("insets", {})
    boxes = guide.get("empty_slots", {}).get(str(ident), {})
    if not (shapes or insets or boxes):
        return ix
    roles = layout(ix, guide)
    pending = set(boxes)
    sequence = 0
    for e, role in roles.items():
        if role != "frame":
            continue
        ref = frame_label(ix, roles, e)
        label = (
            translate(
                ref[1], terms, "label", str(ident), guide.get("term_mode", "exact")
            ).strip()
            if ref
            else ""
        )
        stage = declared(ix, e) or guide.get("labels", {}).get(label, label)
        if not stage:
            continue
        wanted = (
            shapes.get(stage, shapes.get("*")) if isinstance(shapes, dict) else shapes
        )
        if wanted:
            shape_frame(e, ix, wanted)
        key = ix.key(e)
        if key not in boxes and stage not in insets:
            continue
        group = next((p for p in ix.ancestors(e) if roles.get(p) == "node"), None)
        occupied = group is not None and any(
            roles.get(o) in {"slot", "icon"} for o in group.iter()
        )
        if occupied and key not in boxes:
            continue
        check(not occupied, f"{key}: use the existing icon or slot")
        x, y, w, h = bounds(e, ix)
        if key in boxes:
            pending.remove(key)
            px, py, pw, ph = box4(boxes[key])
        else:
            dx, dy, pw, ph = box4(insets[stage])
            px, py = x + dx, y + dy
        check(
            px >= x and py >= y and px + pw <= x + w and py + ph <= y + h,
            f"{key}: slot outside frame",
        )
        sequence += 1
        attrs = {
            "data-role": "slot",
            "data-stage": stage,
            "id": f"series-inset-{sequence}",
            "x": num(px),
            "y": num(py),
            "width": num(pw),
            "height": num(ph),
        }
        if e.get("transform"):
            attrs["transform"] = e.get("transform")
        if ref:
            (lab,) = ix.select(ref[0], 1)
            if not lab.get("id"):
                lab.set("id", f"series-caption-{sequence}")
            attrs["data-label-id"] = lab.get("id")
        elif group is None:
            raise ValueError("unlinked slot, name the node's label")
        parent = ix.up[e]
        parent.insert(list(parent).index(e) + 1, element("rect", attrs))
    check(not pending, f"{ident} no frame for {pending}")
    return Index(ix.root)


def describe(root, case, guide):
    files = {k: resource(root, case, guide, k) for k in ("style", "terms", "assets")}
    style = read_json(files["style"])
    ledger = {}
    read_style(style, guide.get("style_keys"), ledger=ledger)
    return {
        "field_review": ledger,
        "sources": {
            k: str(v.relative_to(Path(root).resolve())) if v else None
            for k, v in files.items()
        },
        "source_style": style,
        "applied_roles": read_style(style, guide.get("style_keys")),
        "options": role_options(style, guide),
    }
