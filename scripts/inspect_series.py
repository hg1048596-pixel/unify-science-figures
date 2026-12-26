"""Read back a delivered series against its original inputs. Never use a build report."""

from __future__ import annotations

import base64
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from appearance import SIZES, measure, prop, target_scale
from branches import verify_shared
from contract import expected_result, spec
from deliver import check_contract
from masters import extract
from originals import (
    plain_run,
    art_map,
    coded,
    flow,
    identify,
    layout,
    native_map,
    read_style,
    scientific_palette,
    state_overrides,
    style_for,
    term_rows,
    translate,
    tree,
)
from provenance import drawing
from provenance import validate as validate_history
from relations import PROFILE, READABLE, graph, locate, validate_graphs
from sight import verify_pixels
from sources import resource, role_options, source_tree
from svgkit import (
    XLINK,
    bounds,
    box4,
    check,
    declarations,
    digest,
    length,
    namespace_asset,
    paint,
    parse,
    read_json,
    tag,
    textof,
    under,
    viewbox,
    xml,
)
from svgroute import canonical_d, geometry_policy


def compare(actual, expected, where):
    if isinstance(expected, dict):
        check(isinstance(actual, dict), f"wrong object type {where}")
        if where == "result" or where.startswith("result."):
            check(
                set(actual) == set(expected),
                f"unexpected or missing output field(s) in {where}: {set(actual) ^ set(expected)}",
            )
        for k, v in expected.items():
            check(k in actual, f"missing {where}.{k}")
            compare(actual[k], v, where + "." + str(k))
    elif isinstance(expected, list):
        check(
            isinstance(actual, list) and len(actual) == len(expected),
            f"wrong count at {where}",
        )
        for i, (a, b) in enumerate(zip(actual, expected)):
            compare(a, b, f"{where}[{i}]")
    else:
        check(
            type(actual) == type(expected) and actual == expected,
            f"{where} differs from original requirement {str(expected)[:110]}",
        )


def master_data(entry):
    data = (
        entry["artwork"].encode()
        if entry["kind"] == ".svg"
        else base64.b64decode(entry["artwork"], validate=True)
    )
    check(digest(data) == entry["sha256"], "stored master digest mismatch")
    return data


def mark(e):
    return (
        tag(e),
        tuple(sorted(e.attrib.items())),
        (e.text or "").strip(),
        tuple(mark(child) for child in e),
    )


def certify_art(root, profile, guide, rows, art):
    provided = resource(root, read_json(under(root, "case.json")), guide, "assets")
    check(
        profile.get("source_map") == (read_json(provided) if provided else {}),
        "profile contradicts original asset map",
    )
    bindings, paths = art_map(read_json(provided)) if provided else ({}, {})
    compare(profile["stage_to_asset"], bindings, "stage_to_asset")
    check(
        set(profile["masters"]) == set(profile["stage_to_asset"].values()),
        "unreferenced or absent master",
    )
    for name, a in profile["masters"].items():
        data = master_data(a)
        if name in bindings.values():
            path = paths.get(name, name + ".svg")
            source = under(provided.parent, path)
            if not source.is_file():
                source = under(root, path)
            check(
                a["origin"] == "provided" and source == under(root, a["source"]),
                f"wrong required source {name}",
            )
            source_data = source.read_bytes()
            check(a["source_sha256"] == digest(source_data), f"source hash for {name}")
            original = (
                xml(tree(source_data).root)
                if source.suffix.lower() == ".svg"
                else source_data
            )
            check(original == data, f"altered required master {name}")
        elif a["origin"] == "extracted":
            basis = a["basis"]
            check(
                basis["src"] in {row["src"] for row in rows},
                "unidentified source panel",
            )
            src = under(root, basis["src"])
            ix = source_tree(
                src,
                next(r["id"] for r in rows if r["src"] == basis["src"]),
                guide,
                profile["style"],
                profile["terms"],
            )
            ids = layout(ix, guide)
            (source,) = ix.select(basis["selector"], 1)
            rid = next(str(r["id"]) for r in rows if r["src"] == basis["src"])
            stages = [
                s
                for el, s, _, _ in identify(
                    ix, ids, profile["terms"], rid, guide, profile["stage_to_asset"]
                )
                if el == source
            ]
            check(
                len(stages) == 1 and profile["stage_to_asset"][stages[0]] == name,
                f"wrong basis for {name}",
            )
            check(
                str(guide.get("master_panels", {}).get(stages[0], rid)) == rid,
                f"unapproved panel for {name}",
            )
            obj = tree(
                extract(
                    xml(ix.root),
                    {"select": basis["selector"], "viewBox": basis["box"]},
                )
            )
            if "icon" in profile["roles"]:
                for part in obj.nodes:
                    if tag(part) in {
                        "rect",
                        "path",
                        "circle",
                        "ellipse",
                        "polygon",
                        "line",
                        "polyline",
                    }:
                        attrs = style_for(obj, part, "icon", profile["roles"])
                        if attrs:
                            paint(part, attrs)
            check(
                data == xml(obj.root), f"art no longer matches source specimen {name}"
            )
        elif a["origin"] == "generated":
            check(
                bool(art),
                "generated art requires the original returned tool file and event",
            )
            stages = [k for k, v in profile["stage_to_asset"].items() if v == name]
            for k in stages:
                event = read_json(under(art, guide["generated"][k]))
                ev = profile["model_events"][k]
                compare(event, ev, "model event")
                check(
                    event.get("status") == "generated"
                    and event["event_id"] == a["receipt"]
                    and event["tool"]
                    and event["prompt"],
                    "unsupported generation claim",
                )
                raw = under(art, event["file"]).read_bytes()
                clean = xml(tree(raw).root) if a["kind"] == ".svg" else raw
                check(
                    clean == data
                    and a["source"] == event["file"]
                    and digest(raw) == event["sha256"] == a["source_sha256"],
                    "generated file mismatch",
                )
        else:
            raise ValueError(f"{name} has no recognized source")
    check(
        set(profile["model_events"]) == set(guide.get("generated", {})),
        "unexpected model-use statement",
    )


def inspect_icon(ix, e, shell, stage, key, entry, guide, info, where):
    check(
        tag(shell) == "g"
        and len(shell) == 1
        and shell.get("id") == e.get("id")
        and shell.get("transform") == e.get("transform"),
        f"{where} wrong location",
    )
    inheritance = {
        "transform",
        "id",
        "aria-label",
        "aria-labelledby",
        "role",
        "clip-path",
        "mask",
        "visibility",
        "display",
    }
    permitted = {
        k: v for k, v in e.attrib.items() if k.startswith("data-") or k in inheritance
    }
    permitted.update(
        {
            k: v
            for k, v in declarations(e.get("style", ""))
            if k in {"clip-path", "mask", "visibility", "display"}
        }
    )
    check(
        shell.attrib == permitted,
        f"{where} source reference, transform or visibility changed on artwork wrapper",
    )
    # A correct embedded body may still be faded by a parent outside the asset.
    for parent in ix.ancestors(e):
        opacity = str(prop(parent, "opacity", "1")).strip()
        amount = float(opacity.removesuffix("%")) / (
            100 if opacity.endswith("%") else 1
        )
        check(
            amount >= 0.985 or coded(ix, parent),
            f"{where} parent opacity {opacity} affects the master. Resolve intentional state paint first.",
        )
    obj = shell[0]
    check(
        obj.get("data-stage") == stage
        and obj.get("data-asset-id") == key
        and obj.get("data-sha256") == entry["sha256"],
        f"{where} expected {stage}/{key}",
    )
    check(
        not set(obj.attrib) - {"id", "data-stage", "data-asset-id", "data-sha256"}
        and len(obj) == 1,
        f"{where} unsafe extra icon style",
    )
    dims = (
        info.get("box")
        or guide.get("icon_boxes", {}).get(ix.key(e))
        or e.get("data-box")
    )
    if not dims and tag(e) == "g":
        dims = guide.get("glyph_box")
    x, y, w, h = box4(dims) if dims else bounds(e, ix)
    desired = guide.get("master_px") or guide.get("stage_sizes", {}).get(stage)
    if desired:
        n = desired / target_scale(ix, e)
        check(0 < n <= min(w, h) + 1e-5, f"{where} oversized")
        x += (w - n) / 2
        y += (h - n) / 2
        w = h = n
    blob = master_data(entry)
    if entry["kind"] == ".svg":
        check(
            tag(obj[0]) == "g" and len(obj[0]) == 1 and tag(obj[0][0]) == "svg",
            f"{where} requires embedded vector artwork",
        )
        wrapper = obj[0]
        check(
            wrapper.attrib
            == {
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
            f"{where} inherited-paint wrapper changed",
        )
        src = parse(blob)
        namespace_asset(src, obj.get("id"))
        a, b, c, d = viewbox(src)
        scale = min(w / c, h / d)
        dst = wrapper[0]
        expected = (
            x + (w - c * scale) / 2,
            y + (h - d * scale) / 2,
            c * scale,
            d * scale,
        )
        check(
            viewbox(dst) == [a, b, c, d] or tuple(viewbox(dst)) == (a, b, c, d),
            f"{where} changed viewBox",
        )
        check(dst.get("overflow") == "hidden", f"{where} changed clipping")
        layout_keys = {
            "x",
            "y",
            "width",
            "height",
            "viewBox",
            "preserveAspectRatio",
            "overflow",
        }
        css = [
            (k, v)
            for k, v in declarations(src.get("style", ""))
            if k not in layout_keys
        ]
        if css:
            src.set("style", ";".join(f"{k}:{v}" for k, v in css))
        else:
            src.attrib.pop("style", None)
        src.attrib.update({k: dst.get(k) for k in layout_keys})
        check(
            mark(src) == mark(dst),
            f"{where} wrong actual artwork despite declared asset ID",
        )
    else:
        dst = obj[0]
        expected = (x, y, w, h)
        href = dst.get("{" + XLINK + "}href", "")
        check(
            tag(dst) == "image"
            and "," in href
            and base64.b64decode(href.split(",", 1)[1], validate=True) == blob,
            f"{where} wrong raster",
        )
        check(
            set(dst.attrib)
            <= {
                "x",
                "y",
                "width",
                "height",
                "preserveAspectRatio",
                "{" + XLINK + "}href",
            },
            f"{where} altered raster",
        )
    check(
        dst.get("preserveAspectRatio") == "xMidYMid meet"
        and all(
            math.isclose(float(dst.get(k)), v, abs_tol=1e-5, rel_tol=1e-6)
            for k, v in zip(("x", "y", "width", "height"), expected)
        ),
        f"{where} wrong icon size or origin",
    )
    return [x, y, w, h], min(expected[2:]) * target_scale(ix, e)


def check_graph(source, svg, ident, p, guide):
    start = source_tree(source, ident, guide, p["style"], p["terms"])
    end = tree(svg)
    roles = layout(start, guide)
    v4 = p.get("schema") == PROFILE
    if v4:
        verify_shared(end, guide)
    stages = identify(start, roles, p["terms"], str(ident), guide, p["stage_to_asset"])
    native = []
    native_map(start, roles, p["terms"], ident, guide, native)
    topology = (
        graph(start, roles, ident, native, stages, p["terms"], guide) if v4 else None
    )
    overrides = state_overrides(start, roles, p, topology)
    slots = {e: (stage, label, info) for e, stage, label, info in stages}
    labels = []
    uses = []
    actual_sizes = []
    edges = []
    observed = []
    output_keys = {}
    space = guide.get("size_space", p["style"].get("size_space", "viewport"))

    def match(a, b, parent_text=False):
        pos = f"{ident} {start.key(a)}"
        output_keys[start.key(a)] = end.key(b)
        if a in slots:
            stage, label, info = slots[a]
            check(stage in p["stage_to_asset"], f"{pos} no master for {stage}")
            key = p["stage_to_asset"][stage]
            box, size = inspect_icon(
                start, a, b, stage, key, p["masters"][key], guide, info, pos
            )
            uses.append(
                {
                    "figure": ident,
                    "target": start.key(a),
                    "output_target": end.key(b[0]),
                    "stage": stage,
                    "asset": key,
                    "label": label,
                    "box": box,
                }
            )
            actual_sizes.append((stage, size))
            return
        check(
            tag(a) == tag(b) and len(a) == len(b),
            f"{pos} missing, reordered or extra element",
        )
        if any(
            a.get(t)
            for t in (
                "data-state",
                "data-condition",
                "data-category",
                "data-value",
                "data-color-role",
                "data-preserve-color",
                "data-series",
            )
        ):
            for k in (
                "stroke",
                "fill",
                "color",
                "stroke-opacity",
                "fill-opacity",
                "stroke-dasharray",
            ):
                check(
                    prop(a, k) == prop(b, k),
                    f"{pos} changed protected scientific color {k}",
                )
        kind = roles.get(a)
        patch = style_for(start, a, kind, p["roles"], overrides)
        if tag(a) == "text":
            wanted = translate(
                textof(a), p["terms"], kind, str(ident), guide.get("term_mode", "exact")
            )
            check(
                textof(b) == wanted,
                f"{pos} expected exact text {wanted!r}, found {textof(b)!r}",
            )
            labels.append(wanted)
            if wanted == textof(a):
                check(
                    [(e.text, e.tail if e is not a else None) for e in a.iter()]
                    == [(e.text, e.tail if e is not b else None) for e in b.iter()],
                    f"{pos} changed formatted runs",
                )
        if tag(a) == "tspan":
            outer = next(e for e in start.ancestors(a) if tag(e) == "text")
            patch = {
                k: v
                for k, v in style_for(
                    start, outer, roles[outer], p["roles"], overrides
                ).items()
                if (
                    k in ("font-family", "fill", "font-weight")
                    or (k == "font-size" and plain_run(start, a))
                )
                and prop(a, k) is not None
                and (k != "fill" or not coded(start, a) or a in overrides)
            }
        if kind == "route":
            edges.append(start.key(a))

        def stable(o):
            attrs = {
                k: v for k, v in o.attrib.items() if k != "style" and k not in patch
            }
            css = {k: v for k, v in declarations(o.get("style", "")) if k not in patch}
            if v4 and o is b and b.get("data-shared-stem"):
                check(
                    kind == "route"
                    and all(
                        prop(a, k) is None and k not in patch
                        for k in ("data-shared-stem", "stroke-dasharray")
                    ),
                    f"{pos} cannot mask original styling with a shared stem",
                )
                attrs.pop("data-shared-stem", None)
                attrs.pop("stroke-dasharray", None)
            if (
                v4
                and kind == "route"
                and tag(o) == "path"
                and p.get("geometry_equivalence") == "path-commands"
            ):
                attrs["d"] = canonical_d(attrs.get("d"))
            return attrs, css

        check(
            stable(a) == stable(b),
            f"{pos} unexpected change in geometry, order, references or scientific coding",
        )
        for k, v in patch.items():
            value = prop(b, k)
            check(
                value is not None and str(b.get(k)) == str(value),
                f"{pos} inconsistent {k}",
            )
            if k in SIZES and str(v) not in ("none", "normal"):
                scale = 1 if space == "local" else target_scale(end, b)
                check(
                    measure(k, value, scale) == measure(k, v, 1)
                    or (
                        k != "stroke-dasharray"
                        and math.isclose(length(value) * scale, length(v), abs_tol=1e-4)
                    ),
                    f"{pos} wrong displayed {k} {value}, expected {v}",
                )
            else:
                check(str(value) == str(v), f"{pos} wrong {k}: expected {v}")
        if kind in ("frame", "route", "label", "heading", "note", "kicker"):
            observed.append(
                (
                    kind,
                    tag(b),
                    start.key(a),
                    {
                        k: prop(b, k)
                        for k in (
                            "font-family",
                            "font-weight",
                            "font-size",
                            "fill",
                            "stroke",
                            "stroke-width",
                            "rx",
                            "ry",
                        )
                        if prop(b, k) is not None
                    },
                )
            )
        for x, y in zip(a, b):
            match(x, y, parent_text or tag(a) == "text")

    match(start.root, end.root)
    check(len(uses) == len(stages), f"{ident} unaccounted instances")
    for n in native:
        n["output_target"] = output_keys[n["target"]]
        n["output_label_ref"] = output_keys[n["label_ref"]] if n["label_ref"] else None
    return {
        "id": ident,
        "labels": labels,
        "orientation": flow(start),
        "edges": edges,
        "uses": uses,
        "master_px": actual_sizes,
        "native_instances": native,
        "observed": observed,
        **(
            {
                "graph": locate(
                    topology,
                    output_keys,
                    uses,
                )
            }
            if v4
            else {}
        ),
    }


def verify(root, out, guide=None, engine="auto", art=None):
    root, out = Path(root).resolve(), Path(out).resolve()
    guide = guide or {}
    c = spec(root, guide)
    from rules import prepare, model_records
    from finish import resolve_notes, finish_files, check_ledger

    guide = prepare(root, c["case"], c["rows"], guide)
    check(not any(f.is_symlink() for f in out.rglob("*")), "no links in delivery")
    hashes = {
        f.relative_to(out).as_posix(): digest(f.read_bytes())
        for f in out.rglob("*")
        if f.is_file()
    }
    check(
        set(hashes) == set(c["files"]) | {"result.json"}, "missing or unrequested files"
    )
    result = read_json(under(out, "result.json"))
    status = check_contract(c["case"], result, set(hashes))
    resolve_notes(status, c, guide)
    check(
        not status["manual_review"], f"contract needs review: {status['manual_review']}"
    )
    compare(result, expected_result(c, guide), "result")
    p = read_json(under(out, c["config"]))
    check(p["schema"] in READABLE, "invalid style profile")
    check(
        p.get("evidence")
        == {
            "files": guide["_inputs"],
            "style_fields": guide["_styles"],
            "reviewed": guide.get("reviewed_style", {}),
        },
        "source files or authorized style decisions changed",
    )
    style = read_json(resource(root, c["case"], guide, "style"))
    terms = term_rows(
        resource(root, c["case"], guide, "terms"), guide.get("term_columns")
    )
    if p["schema"] == PROFILE:
        check(
            p.get("geometry_equivalence") == geometry_policy(style, c["case"]),
            "geometry equivalence not authorized by source",
        )
    check(
        p["style"] == style
        and p["roles"] == read_style(style, guide.get("style_keys")),
        "stored style differs from source",
    )
    check(p["terms"] == terms, "stored terms differ from original")
    opts = role_options(style, guide)
    check(opts == p["options"], "unexpected reusable options")
    certify_art(root, p, guide, c["rows"], art)
    atlas = read_json(under(out, c["mapping"])) if c["mapping"] else p["atlas"]
    check(
        atlas == p["atlas"] and atlas["stage_to_asset"] == p["stage_to_asset"],
        "atlas and profile disagree",
    )
    check(
        atlas["assets"]
        == {
            name: {k: v for k, v in a.items() if k != "artwork"}
            for name, a in p["masters"].items()
        },
        "incorrect inventory",
    )
    refs = model_records(c["case"], guide, art)
    check(
        p.get("reference_events") == refs and p.get("model_policy") == guide["_model"],
        "incorrect model policy or references",
    )
    check(
        p.get("source_choices") == guide.get("master_panels", {})
        and p.get("locked_panels") == guide["locked_panels"],
        "authorization mismatch",
    )
    expected = {}
    finish_files(c, guide, art, p, expected)
    for key, blob in expected.items():
        if key != "result.json":
            check(under(out, key).read_bytes() == blob, "attachment changed: " + key)
    check_ledger(p, out)
    from evidence import review

    evaluated = review(
        root,
        c["rows"],
        guide,
        resource(root, c["case"], guide, "style"),
        resource(root, c["case"], guide, "terms"),
        out,
        engine,
    )
    for obj in (atlas, p, result):
        if "model_use" in obj:
            raise ValueError("unverified model-use assertion")
    reports = []
    usage = []
    sizes = defaultdict(list)
    native = {}
    located = []
    for r in c["rows"]:
        src = source_tree(under(root, r["src"]), r["id"], guide, style, terms)
        for stage, record in native_map(
            src, layout(src, guide), terms, r["id"], guide
        ).items():
            check(
                native.setdefault(stage, record) == record,
                f"{stage}: inconsistent frame type",
            )
        vector = under(out, r["svg"]).read_bytes()
        preview = under(out, r["png"]).read_bytes() if r.get("png") else None
        report = check_graph(under(root, r["src"]), vector, r["id"], p, guide)
        usage.extend(report["uses"])
        located.extend(report["native_instances"])
        for name, n in report["master_px"]:
            sizes[name].append(n)
        try:
            report["visual"] = verify_pixels(
                vector, preview, engine, guide=guide, style=style
            )
        except ValueError as ex:
            raise ValueError(f"{r['id']} {ex}") from ex
        reports.append(report)
    check(
        located == p["native_instances"] == atlas["native_instances"],
        "wrong native locations",
    )
    check(
        dict(Counter(a["stage"] for a in located)) == atlas["native_counts"],
        "native stage counts",
    )
    check(native == p["native"] == atlas["native"], "wrong native stage keys")
    if p["schema"] == PROFILE:
        check(
            [r["graph"] for r in reports] == p["graphs"] == atlas["graphs"],
            "profile graph disagrees with source instances or delivered addresses",
        )
    check(
        usage or native,
        "cannot resolve any stage to visible artwork. Supply explicit selectors.",
    )
    history = []
    for row in c["rows"]:
        source = drawing(under(root, row["src"]).read_bytes())
        final = drawing(under(out, row["svg"]).read_bytes())
        history.append({"id": str(row["id"]), "source": source, "delivery": final})
    check(
        history == p.get("panel_history"),
        "comparison inventory differs from delivered or source pages",
    )
    pages = [
        {
            "id": r["id"],
            "files": {
                ext: {"path": r[ext], "sha256": hashes[r[ext]]}
                for ext in ("svg", "png")
                if ext in r
            },
        }
        for r in c["rows"]
    ]
    check(p.get("pages") == pages, "page index differs from delivered files")
    validate_portable(p)
    enforce_counts(p.get("source_map", {}), usage, c["case"], located)
    check(
        atlas["uses"] == usage
        and atlas["counts"] == dict(Counter(u["asset"] for u in usage)),
        "actual usage differs from atlas",
    )
    check(set(p["master_display"]) == set(sizes), "missing display sizes")
    for stage, n in sizes.items():
        check(
            math.isclose(p["master_display"][stage], n[0], abs_tol=1e-4),
            f"{stage} incorrect portable size",
        )
        check(
            max(n) - min(n) < max(0.6, max(n) * 0.025)
            or style.get("size_space") == "local",
            f"{stage} inconsistent displayed width {n}. Set master_px to fit all slots.",
        )
    for k in guide.get("generated", {}):
        check(any(u["stage"] == k for u in usage), f"no adopted model asset for {k}")
    return {
        "state": "checked",
        "source_checks": evaluated,
        "contract": status,
        "figures": reports,
        "hashes": hashes,
    }


def profile_fingerprint(profile):
    clean = {k: v for k, v in profile.items() if k != "content_sha256"}
    return digest(
        json.dumps(
            clean,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    )


def enforce_counts(source, uses, case, native=()):
    from originals import asset_fields

    pairs, _paths = art_map(source)

    def confirm(expected, items, where, frames=native):
        if expected is None:
            return
        counts = Counter(u["asset"] for u in items)
        by_stage = Counter(u["stage"] for u in items)
        base = Counter(u["stage"].split(" [", 1)[0] for u in items)
        by_frame = Counter(n["stage"] for n in frames)
        check(isinstance(expected, dict), f"{where} inspect quantity rules")
        for k, v in expected.items():
            if isinstance(v, dict):
                confirm(
                    v,
                    [u for u in items if str(u["figure"]) == k],
                    where + " " + k,
                    [f for f in frames if str(f["figure"]) == k],
                )
                continue
            if where.split()[0] == "stage_counts":
                # A frame and its linked icon describe the same object. Sum the
                # larger count per figure to include stages drawn without a master.
                ids = {str(u["figure"]) for u in (*items, *frames)}
                got = sum(
                    max(
                        sum(
                            str(u["figure"]) == i
                            and k in (u["stage"], u["stage"].split(" [", 1)[0])
                            for u in items
                        ),
                        sum(str(n["figure"]) == i and n["stage"] == k for n in frames),
                    )
                    for i in ids
                )
            elif (
                k in pairs.values()
                or where.split()[0]
                in {"assets", "asset_counts", "required_asset_counts"}
                and k in counts
            ):
                got = counts[k]
            else:
                got = by_stage.get(
                    k,
                    base.get(
                        k, by_frame.get(k, 0) if where.split()[0] == "counts" else 0
                    ),
                )
            check(
                type(v) is int and v >= 0 and got == v,
                f"{where} {k} requires {v}, observed {got}",
            )

    if isinstance(source, dict):
        for key in (
            "counts",
            "asset_counts",
            "required_counts",
            "counts_by_figure",
            "stage_counts",
        ):
            confirm(source.get(key), uses, key)

    # Check a catalogue total against all placements of the asset. A count on a
    # binding is narrower: another stage using the same file cannot satisfy it.
    def quantity(entry, asset, stage=None):
        entry = asset_fields(entry)
        if not isinstance(entry, dict) or "count" not in entry:
            return
        panel = entry.get("figure_id", entry.get("figure", entry.get("panel")))
        expected = entry["count"]
        got = sum(
            u["asset"] == asset
            and (panel is None or str(panel) == str(u["figure"]))
            and (stage is None or stage in (u["stage"], u["stage"].split(" [", 1)[0]))
            for u in uses
        )
        where = f"assets {asset}"
        if stage is not None:
            where += f" at {stage}"
        if panel is not None:
            where += f" in {panel}"
        check(
            type(expected) is int and expected >= 0 and got == expected,
            f"{where} requires {expected}, observed {got}",
        )

    entries = source
    if isinstance(source, dict):
        assets = source.get("assets", {})
        if isinstance(assets, dict):
            for key, entry in assets.items():
                quantity(entry, key)
        elif isinstance(assets, list):
            for entry in assets:
                entry = asset_fields(entry)
                if isinstance(entry, dict) and "count" in entry:
                    stage = entry.get("stage", entry.get("label"))
                    asset = pairs.get(stage)
                    if not asset:
                        # Resolve a catalogue-only item with the same parser used
                        # for placing this artwork, including filename-only IDs.
                        asset = art_map({"mapping": {"_": entry}})[0]["_"]
                    quantity(entry, asset, stage)
        entries = next(
            (
                source[k]
                for k in (
                    "stage_to_asset",
                    "stage_assets",
                    "stage_to_icon",
                    "asset_map",
                    "mapping",
                    "bindings",
                    "assignments",
                    "stages",
                    "map",
                )
                if k in source
            ),
            source,
        )
    if isinstance(entries, dict):
        for stage, entry in entries.items():
            if stage in pairs:
                quantity(entry, pairs[stage], stage)
    elif isinstance(entries, list):
        for entry in entries:
            entry = asset_fields(entry)
            if isinstance(entry, dict) and "count" in entry:
                stage, asset = next(iter(art_map([entry])[0].items()))
                quantity(entry, asset, stage)
    for key in ("asset_counts", "stage_counts", "required_asset_counts"):
        confirm(case.get(key), uses, key)


def check_label_bindings(profile, fresh, uses, fresh_graph=None):
    """Check each physical frame using stage identity, independent of label spelling."""
    base = profile["atlas"]["uses"]
    association = defaultdict(set)
    for u in base:
        if u["label"]:
            association[u["label"]].add(u["stage"].split(" [", 1)[0])
    for label, keys in association.items():
        check(
            len(keys) == 1,
            f"conflicting artwork bindings for {label}. Resolve distinct source labels.",
        )
    for u in uses:
        if u["label"] in association:
            check(
                u["stage"].split(" [", 1)[0] in association[u["label"]],
                f"wrong stage for {u['label']}",
            )

    def identity(row):
        return row["stage"].split(" [", 1)[0]

    source = profile.get("source_map", {})
    prescribed, _ = art_map(source)
    per_page = source.get("counts_by_figure", {}) if isinstance(source, dict) else {}
    known = {identity(u) for u in base} | set(prescribed)
    # The instance graph provides the correspondence even if neither the
    # printed label nor its translation matches the frame stage.
    linked = defaultdict(set)
    graphs = profile.get("graphs", [])
    for g in graphs:
        for n in g["nodes"]:
            if n["role"] == "frame":
                linked[n["stage"]].update(identity(a) for a in n["art"])

    def binding(f):
        name = f["stage"]
        if name in known:
            return name
        matches = linked.get(name) or association.get(f.get("source_label"))
        if matches and len(matches) == 1:
            return next(iter(matches))
        return profile.get("options", {}).get("labels", {}).get(name)

    def verify(frames, rows, drawings):
        def omitted(fig, stage):
            # Permit an explicitly icon-free page, not an unmarked missing
            # slot. Old totals cannot prescribe the layout of a replacement.
            if frames is not profile["native_instances"]:
                return False
            counts = per_page.get(fig, {})
            return counts.get(stage) == 0 or counts.get(prescribed.get(stage)) == 0

        index = {}
        for r in rows:
            if r.get("target") is not None:
                key = (str(r["figure"]), r["target"])
                check(key not in index, f"{key}: duplicate artwork instance")
                index[key] = identity(r)
        # Older profiles lack the graph. Compare per-figure stage counts as
        # a fallback, never mixing a frame key with a display label.
        if not drawings:
            got = Counter((str(r["figure"]), identity(r)) for r in rows)
            required = Counter((str(f["figure"]), binding(f)) for f in frames)
            for (fig, stage), n in required.items():
                if stage in known:
                    count = got[fig, stage]
                    desired = 0 if omitted(fig, stage) else n
                    check(
                        count == desired,
                        f"{fig}: {stage} linked masters, {count} for {desired}",
                    )
            return
        nodes = {
            (str(g["figure"]), n["target"]): n
            for g in drawings
            for n in g["nodes"]
            if n["role"] == "frame"
        }
        assigned = set()
        for f in frames:
            fig, stage = str(f["figure"]), binding(f)
            key = (fig, f["target"])
            check(key in nodes, f"{key}: missing frame instance")
            local = []
            for art in nodes[key]["art"]:
                loc = (fig, art["target"])
                check(
                    loc not in assigned and index.get(loc) == identity(art),
                    f"{key}: missing, duplicated or mismatched artwork at {loc}",
                )
                assigned.add(loc)
                local.append(identity(art))
            if stage in known:
                empty = omitted(fig, stage)
                check(
                    local.count(stage) == (0 if empty else 1),
                    f"{key}: expected {'no' if empty else 'one'} linked {stage} artwork, got {local}. "
                    "Identify the source slot and its owning node or label.",
                )

    verify(profile["native_instances"], base, graphs)
    if fresh is not profile["native_instances"] or uses is not base:
        verify(fresh, uses, [fresh_graph] if fresh_graph else [])


def validate_portable(p):
    """Check a cold start without any original inputs or working directory."""
    check(p.get("schema") in READABLE, "unknown portable profile")
    atlas = p["atlas"]
    if "panel_history" in p:
        validate_history(p["panel_history"])
        tracked = {i["id"] for i in p["panel_history"]}
        previous = {str(i["figure"]) for i in atlas["uses"] + atlas["native_instances"]}
        check(previous <= tracked, "comparison inventory misses an earlier figure")
    bindings = p["stage_to_asset"]
    check(
        atlas.get("selectors")
        == {
            "target": "source SVG after style and node-reference expansion",
            "label_ref": "source SVG after style and node-reference expansion",
            "output_target": "delivered SVG",
            "output_label_ref": "delivered SVG",
            "syntax": "#id or @N, zero-based document order including the root",
        },
        "missing or changed source/output selector definitions",
    )
    check(
        bindings == atlas["stage_to_asset"] and atlas["native"] == p["native"],
        "profile binding or native map differs from atlas",
    )
    native = p["native_instances"]
    check(
        native == atlas["native_instances"]
        and Counter(n["stage"] for n in native) == atlas["native_counts"],
        "native inventory differs from atlas",
    )
    if p["schema"] == PROFILE:
        validate_graphs(p)
    else:
        check(
            scientific_palette(native)
            == p["protected_paint"]
            == atlas["protected_paint"],
            "missing or contradictory scientific paint",
        )
    pairs, paths = art_map(p["source_map"])
    compare(bindings, pairs, "source asset binding")
    check(
        p["roles"] == read_style(p["style"], p["options"].get("style_keys")),
        "style inconsistent with reference",
    )
    check(
        set(atlas["assets"]) == set(p["masters"]) == set(bindings.values()),
        "profile asset inventory",
    )
    for a, entry in p["masters"].items():
        check(
            atlas["assets"][a] == {k: v for k, v in entry.items() if k != "artwork"},
            f"atlas differs for {a}",
        )
        master_data(entry)
        if a in pairs.values():
            check(
                entry["origin"] == "provided"
                and Path(entry["source"]).name == Path(paths.get(a, a + ".svg")).name,
                "incorrect source file",
            )
    for u in atlas["uses"]:
        check(
            bindings.get(u["stage"]) == u["asset"], "profile contradicts prior instance"
        )
    check(
        Counter(u["asset"] for u in atlas["uses"]) == atlas["counts"],
        "corrupt usage totals",
    )
    enforce_counts(p["source_map"], atlas["uses"], {}, native)
    check_label_bindings(p, native, atlas["uses"])
    check(
        profile_fingerprint(p) == p.get("content_sha256"),
        "profile changed since issue. Rebuild from the approved sources.",
    )
