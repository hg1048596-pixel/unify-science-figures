"""Measure comparable lengths in the intended displayed SVG, not the export sampling grid."""

from __future__ import annotations

import math
import re
from collections import defaultdict

from svgkit import (
    XLINK,
    check,
    declarations,
    dimensions,
    length,
    num,
    tag,
    viewbox,
)

SIZES = {
    "font-size",
    "letter-spacing",
    "word-spacing",
    "stroke-width",
    "stroke-dasharray",
    "stroke-dashoffset",
    "rx",
    "ry",
}
UNIT = (1.0, 0.0, 0.0, 1.0)
NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?")
OPS = re.compile(r"([a-zA-Z]+)\s*\(([^()]*)\)")


def multiply(a, b):
    x, y, u, v = a
    p, q, r, s = b
    return x * p + u * q, y * p + v * q, x * r + u * s, y * r + v * s


def linear(value):
    """Linear component of a static transform list, in SVG order."""
    if not value or value.strip() == "none":
        return UNIT
    total = UNIT
    rest = OPS.sub("", value).strip(" \t\r\n,")
    check(not rest, f"inspect transform {value!r}")
    for name, raw in OPS.findall(value):
        check(not NUMBER.sub("", raw).strip(" \n\t\r,"), f"inspect transform {value!r}")
        v = [float(x) for x in NUMBER.findall(raw)]
        check(v and all(map(math.isfinite, v)), f"bad transform {value!r}")
        if name == "translate" and len(v) in (1, 2):
            continue
        if name == "scale" and len(v) in (1, 2):
            op = (v[0], 0, 0, v[-1])
        elif name == "rotate" and len(v) in (1, 3):
            t = math.radians(v[0])
            op = (math.cos(t), math.sin(t), -math.sin(t), math.cos(t))
        elif name == "matrix" and len(v) == 6:
            op = v[:4]
        elif name in ("skewX", "skewY") and len(v) == 1:
            slope = math.tan(math.radians(v[0]))
            op = (1, 0, slope, 1) if name == "skewX" else (1, slope, 0, 1)
        else:
            raise ValueError(f"inspect transform {value!r}")
        total = multiply(total, op)
    return total


def prop(el, key, default=None):
    return dict(declarations(el.get("style", ""))).get(key, el.get(key, default))


def target_scale(ix, el, display_width=None):
    """Return displayed CSS pixels per user unit. Ignore rotation and translation,
    but refuse to compress nonuniform scaling or shear into a misleading scalar."""
    width, height = dimensions(ix.root)
    factor = 1.0 if display_width is None else length(display_width) / width
    check(math.isfinite(factor) and factor > 0, "invalid display_width")
    mat = (factor, 0, 0, factor)
    chain = list(reversed(list(ix.ancestors(el)))) + [el]
    for parent in chain:
        mat = multiply(mat, linear(prop(parent, "transform")))
        if tag(parent) != "svg":
            continue
        if parent is not ix.root:
            w, h = prop(parent, "width"), prop(parent, "height")
            check(w and h and "%" not in w + h, "inspect nested percentage viewport")
            width, height = length(w), length(h)
        else:
            style = dict(declarations(parent.get("style", "")))
            check(not ({"width", "height"} & set(style)), "resolve root CSS viewport size first")
        if "viewBox" in parent.attrib:
            _, _, uw, uh = viewbox(parent)
            x, y = width / uw, height / uh
            aspect = parent.get("preserveAspectRatio", "xMidYMid meet").split()
            if "none" not in aspect:
                x = y = (max if "slice" in aspect else min)(x, y)
            mat = multiply(mat, (x, 0, 0, y))
    x, y, u, v = mat
    a, b = math.hypot(x, y), math.hypot(u, v)
    check(
        a > 1e-10
        and math.isfinite(a)
        and math.isclose(a, b, rel_tol=1e-6)
        and abs(x * u + y * v) <= 1e-6 * a * b,
        f"{ix.key(el)} has anisotropic scaling or shear; review per axis",
    )
    return a


def measure(key, value, factor):
    if key not in SIZES or str(value).strip() in ("normal", "none"):
        return value
    if key == "stroke-dasharray":
        return " ".join(num(length(x) * factor) for x in re.split(r"[\s,]+", str(value).strip()))
    return num(length(value) * factor)


def local_patch(ix, el, patch, space, display_width):
    check(space in {"local", "viewport"}, "size_space must be local or viewport")
    if space == "local" or not SIZES.intersection(patch):
        return patch
    scale = target_scale(ix, el, display_width)
    non_scaling = patch.get("vector-effect", prop(el, "vector-effect")) == "non-scaling-stroke"
    check(
        not (non_scaling and any(key.startswith("stroke-") and key in SIZES for key in patch)),
        f"{ix.key(el)} uses non-scaling-stroke; review its stroke in local mode",
    )
    return {k: measure(k, v, 1 / scale) for k, v in patch.items()}


def ordinary_run(ix, span):
    """Apply the text size only to ordinary absolute-size runs.

    A relative size or shifted baseline is meaningful for formulae. Inspect
    enclosing runs as well, since CSS baseline-shift is not inherited.
    """
    for e in [span, *ix.ancestors(span)]:
        if tag(e) == "text":
            return True
        if tag(e) != "tspan":
            continue
        if str(prop(e, "baseline-shift", "baseline")).strip().casefold() not in {
            "baseline", "0", "0px", "0%", "normal"
        } or prop(e, "dy") not in (None, "0", "0px"):
            return False
        if set(re.split(r"\s+", e.get("class", "").lower())) & {
            "sub", "sup", "subscript", "superscript", "exponent", "index"
        }:
            return False
        size = prop(e, "font-size")
        if size is not None and not re.fullmatch(r"\s*(?:\d+(?:\.\d*)?|\.\d+)(?:px|pt)?\s*", str(size)):
            return False
    return False


def use_target(ix, el):
    ref = el.get("href") or el.get("{" + XLINK + "}href", "")
    check(ref.startswith("#"), "resolve the local <use> target")
    return ix.by_id(ref[1:])


def primitive_sequence(ix, el):
    """Lightweight structural warning. It cannot certify equal outlines."""

    def primitive(obj):
        name = tag(obj)
        if name == "rect":
            rounded = any(
                prop(obj, k, "0") not in {"0", "0px", "0.0", "auto"} for k in ("rx", "ry")
            )
            return "round-rect" if rounded else name
        if name == "path":
            return (
                name + "(" + "".join(re.findall("[a-df-zA-DF-Z]", obj.get("d", ""))).upper() + ")"
            )
        if name in {"polyline", "polygon"}:
            return name + str(len(NUMBER.findall(obj.get("points", ""))) // 2)
        if name in {"circle", "ellipse", "line", "image", "use"}:
            return name
        return None

    root = use_target(ix, el) if tag(el) == "use" else el
    return [name for item in root.iter() if item in ix.ord and (name := primitive(item))]


def override_notes(ix, el, paint, explicit, details):
    """A declaration on a container cannot override paint specified by its children."""
    keys = set(paint) & {"fill", "stroke", "color", "font-family", "font-weight", "font-size"}
    if not keys or tag(el) not in {"use", "g", "text", "svg", "tspan"}:
        return []
    children = [use_target(ix, el)] if tag(el) == "use" else list(el)
    issues = []
    for child in children:
        for obj in child.iter():
            if obj not in ix.ord or tag(obj) in {"title", "desc", "defs", "marker", "style"}:
                continue
            if tag(obj) == "use":
                issues.append("nested use: inspect the referenced painting or use a master")
            for name in sorted(keys):
                value = prop(obj, name)
                if value is None or value in ("inherit", "unset") or value == prop(el, name):
                    continue
                if name == "font-size" and tag(obj) == "tspan" and prop(obj, "baseline-shift"):
                    continue
                note = f"{tag(el)} {ix.key(el)}: {tag(obj)} {ix.key(obj)} sets {name}={value}, overriding {prop(el, name)}"
                if tag(el) != "use" and (ix.key(obj), name) in explicit:
                    details.append(note)
                else:
                    issues.append(note)
    return sorted(set(issues))


def inspect_roles(ix, changes, display_width):
    """Measure the final, surviving source elements. Unresolvable cases require inspection."""
    samples, issues, details = [], [], []
    explicit = {(t, k) for r in changes for t in r["matched"] for k in r["set"]}
    by_key = {ix.key(el): el for el in ix.nodes}
    for rule in changes:
        role = rule.get("role")
        if not role:
            continue
        for target in rule["matched"]:
            el = by_key.get(target)
            if el is None:
                continue
            if any(
                tag(p) in {"defs", "marker", "mask", "clipPath", "pattern", "symbol"}
                for p in ix.ancestors(el)
            ):
                continue
            try:
                issues.extend(override_notes(ix, el, rule["set"], explicit, details))
                scale = (
                    target_scale(ix, el, display_width) if SIZES.intersection(rule["set"]) else 1
                )
                values = {}
                for name in rule["set"]:
                    value = prop(el, name)
                    if value is None or name in {
                        "x",
                        "y",
                        "dx",
                        "dy",
                        "textLength",
                        "lengthAdjust",
                    }:
                        continue
                    if (
                        name in SIZES
                        and name.startswith("stroke-")
                        and prop(el, "vector-effect") == "non-scaling-stroke"
                    ):
                        issues.append(f"{target}: inspect non-scaling stroke in final units")
                        continue
                    actual = measure(name, re.sub(r"\s*!important$", "", value), scale)
                    values[name] = actual.lower() if actual.startswith("#") else actual
                samples.append({"role": role, "at": target, "display": values})
            except ValueError as exc:
                issues.append(f"{target}: {exc}")
    return {
        "samples": samples,
        "inspect": sorted(set(issues)),
        "explicit_child_styles": sorted(set(details)),
    }


def compare_probes(evidence):
    """Compare the visible extents and normalized masks of like stages at display scale."""
    reference = {}
    issues = []
    for row in evidence:
        if not row.get("stage_probes"):
            continue
        width, height = row["viewport"]
        width_px, height_px = row["px"]
        factor = (
            length(row["display_width"]) / width if row.get("display_width") is not None else 1
        )
        sx, sy = width * factor / width_px, height * factor / height_px
        for ident, stage in row["stage_probes"].items():
            data = row["visibility"][ident]
            x0, y0, x1, y1 = data["bbox_xyxy"]
            w, h = (x1 - x0) * sx, (y1 - y0) * sy
            path = row["id"] + "/" + ident
            grid = int(data["mask_24"], 16)
            data["display_wh"] = [round(w, 3), round(h, 3)]
            if stage not in reference:
                reference[stage] = (path, w, h, sx, sy, grid)
                continue
            sample, ref_w, ref_h, ref_sx, ref_sy, baseline = reference[stage]
            label = f"stage {stage}: {sample} vs {path}"
            if any(
                abs(a - b) > max(2 * max(u, v), 0.08 * max(a, b))
                for a, b, u, v in [(w, ref_w, sx, ref_sx), (h, ref_h, sy, ref_sy)]
            ):
                issues.append(
                    f"{label}: visible size {ref_w:.2f} x {ref_h:.2f} vs {w:.2f} x {h:.2f}"
                )
            # Keep compatibility with Python 3.9, which predates int.bit_count.
            union = format(grid | baseline, "b").count("1")
            if union:
                similarity = format(grid & baseline, "b").count("1") / union
                data["mask_iou_vs_first"] = round(similarity, 4)
                if similarity < 0.68:
                    issues.append(
                        f"{label}: inspect silhouette or occlusion (mask IoU {similarity:.2f})"
                    )
            else:
                issues.append(f"{label}: insufficient mask resolution, inspect manually")
    return issues


def review_series(evidence):
    issues = []
    stage_forms = defaultdict(dict)
    seen = defaultdict(dict)
    for row in evidence:
        figure = row["id"]
        if not (row["placements"] or row["native_instances"]):
            issues.append(f"{figure}: no stage-to-art mapping; add places or a native stage rule")
        for place in row["placements"]:
            stage_forms[place["stage"]]["master " + place["asset"]] = figure
        for host in row["native_instances"]:
            form = (
                "native "
                + host["shape"]
                + " role "
                + host["role"]
                + " "
                + "/".join(host["primitives"])
            )
            stage_forms[host["stage"]][form] = figure
        for message in row["appearance"]["inspect"]:
            issues.append(f"{figure}: {message}")
        for sample in row["appearance"]["samples"]:
            for key, value in sample["display"].items():
                seen[(sample["role"], key)].setdefault(value, figure + "/" + sample["at"])
    for name, forms in stage_forms.items():
        if len(forms) > 1:
            issues.append(
                f"stage {name} changes artwork {forms}; reuse a master or distinguish scientific variants"
            )
    for (role, key), instances in seen.items():
        if len(instances) > 1:
            examples = list(instances.items())[:4]
            # Use a small numeric tolerance for matrices represented as decimal text.
            if key in SIZES and all(NUMBER.fullmatch(v) for v in instances):
                values = list(map(float, instances))
                if math.isclose(min(values), max(values), rel_tol=1e-5, abs_tol=1e-6):
                    continue
            issues.append(f"role {role}: displayed {key} differs {examples}")
    return sorted(set(issues + compare_probes(evidence)))
