"""Prepare a portable figure style and atlas, render a draft, verify the actual files, then deliver."""

from __future__ import annotations

import argparse
import base64
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

from appearance import local_patch, prop, target_scale
from branches import apply_shared
from contract import spec, working_set
from deliver import deliver
from labels import standardize
from masters import extract
from originals import (
    plain_run,
    art_map,
    check_scientific_palette,
    coded,
    flow,
    identify,
    layout,
    native_map,
    read_style,
    state_overrides,
    style_for,
    term_rows,
    translate,
    tree,
)
from preview import render, render_size
from provenance import classify, drawing
from rules import prepare, model_records
from relations import PROFILE, READABLE, check_extension, graph, locate, palette
from sources import resource, role_options, source_tree
from svgkit import (
    Index,
    bounds,
    box4,
    check,
    digest,
    json_bytes,
    make_icon,
    paint,
    parse,
    read_json,
    replace_or_add,
    safe_tree,
    tag,
    textof,
    under,
    write_json,
    xml,
)
from svgroute import geometry_policy

FORMAT = PROFILE


def slot_box(ix, e, opts, adapter):
    pos = opts.get("box", adapter.get("icon_boxes", {}).get(ix.key(e)))
    if not pos and e.get("data-box"):
        pos = e.get("data-box").replace(",", " ").split()
    if not pos and tag(e) == "g":
        pos = adapter.get("glyph_box")
    try:
        return box4(pos) if pos else bounds(e, ix)
    except (ValueError, TypeError, KeyError) as exc:
        raise ValueError(
            f"measure local icon bounds of {ix.key(e)}. Supply instances.<figure>.<selector>.box"
        ) from exc


def asset_record(data, src, origin, **extra):
    suffix = Path(src).suffix.lower()
    check(suffix in (".svg", ".jpg", ".jpeg", ".png"), f"unsupported master {src}")
    clean = xml(tree(data).root) if suffix == ".svg" else data
    return dict(
        source=src,
        kind=suffix,
        origin=origin,
        source_sha256=digest(data),
        sha256=digest(clean),
        artwork=clean.decode("utf-8")
        if suffix == ".svg"
        else base64.b64encode(clean).decode("ascii"),
        **extra,
    )


def recover(obj):
    blob = (
        obj["artwork"].encode()
        if obj["kind"] == ".svg"
        else base64.b64decode(obj["artwork"], validate=True)
    )
    check(digest(blob) == obj["sha256"], f"changed master {obj['source']}")
    return blob


def profile_for(root, c, guide, art=None):
    st = resource(root, c["case"], guide, "style")
    style = read_json(st)
    roles = read_style(style, guide.get("style_keys"))
    check(roles, "no paint identified. Map source keys with style_keys")
    terms = term_rows(
        resource(root, c["case"], guide, "terms"), guide.get("term_columns")
    )
    mapping = resource(root, c["case"], guide, "assets")
    original_map = read_json(mapping) if mapping else {}
    bindings, files = art_map(original_map)
    masters = {}
    for name in sorted(set(bindings.values())):
        src = files.get(name, name + ".svg")
        path = under(mapping.parent, src)
        if not path.is_file():
            path = under(root, src)
        masters[name] = asset_record(
            path.read_bytes(),
            path.relative_to(Path(root).resolve()).as_posix(),
            "provided",
        )
    generated = {}
    for stage, receipt in guide.get("generated", {}).items():
        check(
            art and stage not in bindings,
            "generated evidence needs --art and a stage without prescribed artwork",
        )
        ev = read_json(under(art, receipt))
        check(
            ev.get("status") == "generated"
            and all(
                ev.get(k) for k in ["file", "prompt", "tool", "event_id", "sha256"]
            ),
            "incomplete model call evidence",
        )
        blob = under(art, ev["file"]).read_bytes()
        check(
            digest(blob) == ev["sha256"],
            f"generated {stage} does not match the call artifact",
        )
        key = "generated-" + ev["sha256"][:16]
        generated[stage] = {
            k: ev[k] for k in ("tool", "event_id", "sha256", "file", "prompt")
        }
        bindings[stage] = key
        masters[key] = asset_record(
            blob, ev["file"], "generated", receipt=ev["event_id"]
        )
    chosen = guide.get("master_panels", {})
    check(
        not set(chosen).intersection(bindings),
        "a panel cannot override supplied or generated assets",
    )
    native = {}
    occurrences = []
    graphs = []
    for row in c["rows"]:
        ix = source_tree(under(root, row["src"]), row["id"], guide, style, terms)
        roles_in = layout(ix, guide)
        hits = identify(ix, roles_in, terms, str(row["id"]), guide, bindings)
        for e, stage, label, info in hits:
            if stage in bindings or (
                stage in chosen and str(chosen[stage]) != str(row["id"])
            ):
                continue
            check(
                (roles_in[e] == "icon" and not e.get("data-placeholder"))
                or info.get("approved_master"),
                f"{stage!r} has no approved artwork. Link the correct source.",
            )
            box = slot_box(ix, e, info, guide)
            raw = extract(
                xml(ix.root),
                {"select": ix.key(e), "viewBox": box},
            )
            vector = tree(raw)
            if roles.get("icon"):
                for part in vector.nodes:
                    if tag(part) in {
                        "rect",
                        "path",
                        "circle",
                        "ellipse",
                        "polygon",
                        "line",
                        "polyline",
                    }:
                        patch = style_for(vector, part, "icon", roles)
                        if patch:
                            paint(part, patch)
            blob = xml(vector.root)
            key = "master-" + digest(blob)[:14]
            bindings[stage] = key
            masters[key] = asset_record(
                blob,
                key + ".svg",
                "extracted",
                basis={"src": row["src"], "selector": ix.key(e), "box": box},
            )
        start = len(occurrences)
        for name, record in native_map(
            ix, roles_in, terms, row["id"], guide, occurrences
        ).items():
            check(
                native.setdefault(name, record) == record,
                f"{name}: frame types differ. Inspect the evidence.",
            )
        graphs.append(
            graph(ix, roles_in, row["id"], occurrences[start:], hits, terms, guide)
        )
    check(set(chosen) <= set(bindings), "missing requested reference panel or icon")
    opts = role_options(style, guide)
    return {
        "schema": FORMAT,
        "style": style,
        "roles": roles,
        "terms": terms,
        "stage_to_asset": bindings,
        "masters": masters,
        "native": native,
        "native_instances": occurrences,
        "graphs": graphs,
        "geometry_equivalence": geometry_policy(style, c.get("case", {})),
        "protected_paint": palette(graphs),
        "options": opts,
        "model_events": generated,
        "source_map": original_map,
    }


def frame_for(ix, e, info, guide, stage):
    x, y, w, h = slot_box(ix, e, info, guide)
    px = guide.get("master_px") or guide.get("stage_sizes", {}).get(stage)
    if px is not None:
        d = float(px) / target_scale(ix, e)
        check(d <= min(w, h) + 1e-6, "master too big for source slot")
        return [(x + (w - d) / 2), (y + (h - d) / 2), d, d]
    return [x, y, w, h]


def redraw(file, ident, profile, guide, engine, png=True):
    ix = source_tree(file, ident, guide, profile["style"], profile["terms"])
    roles = layout(ix, guide)
    bindings = profile["stage_to_asset"]
    terms = profile["terms"]
    hits = identify(ix, roles, terms, str(ident), guide, bindings)
    native = []
    native_map(ix, roles, terms, ident, guide, native)
    v4 = profile.get("schema") == PROFILE
    if v4:
        topology = graph(ix, roles, ident, native, hits, terms, guide)
    overrides = state_overrides(ix, roles, profile, topology if v4 else None)
    handled = {e for e, *_ in hits}
    check(
        not any(
            r in {"icon", "slot"}
            and e not in handled
            and not handled.intersection(ix.ancestors(e))
            for e, r in roles.items()
        ),
        "unbound artwork. Identify from source, supply figure selector and label or stage.",
    )
    space = guide.get("size_space", profile["style"].get("size_space", "viewport"))
    for e, role in roles.items():
        if e in handled or handled.intersection(ix.ancestors(e)):
            continue
        if tag(e) == "text" and terms:
            word = textof(e)
            desired = translate(
                word, terms, role, str(ident), guide.get("term_mode", "exact")
            )
            if desired != word:
                # Retain individual runs. Replace only approved spans, once.
                applicable = {
                    r["from"]: r["to"]
                    for r in terms
                    if translate(r["from"], [r], role, str(ident)) != r["from"]
                }
                standardize(
                    ix,
                    {
                        "select": ix.key(e),
                        "mode": guide.get("term_mode", "exact"),
                        "span_targets": guide.get("span_targets", {}),
                        "join_plain_spans": guide.get("join_plain_spans", False),
                    },
                    applicable,
                )
                check(textof(e) == desired, f"check structured edits for {word}")
        patch = style_for(ix, e, role, profile["roles"], overrides)
        if patch:
            paint(e, local_patch(ix, e, patch, space, None))
            if tag(e) == "text":
                for span in e.iter():
                    if tag(span) != "tspan":
                        continue
                    updates = {
                        k: v
                        for k, v in patch.items()
                        if prop(span, k) is not None
                        and (
                            k in ("fill", "font-family", "font-weight")
                            or (k == "font-size" and plain_run(ix, span))
                        )
                        and (k != "fill" or not coded(ix, span) or span in overrides)
                    }
                    if updates:
                        paint(span, local_patch(ix, span, updates, space, None))
    used = []
    for number, (e, stage, label, info) in enumerate(hits, 1):
        check(stage in bindings, f"unrecognized stage {stage}. Confirm new master.")
        key = bindings[stage]
        a = profile["masters"][key]
        box = frame_for(ix, e, info, guide, stage)
        prefix = "part-" + str(number) + "-" + a["sha256"][:10]
        icon = make_icon(
            recover(a),
            a["kind"],
            prefix,
            box,
            {"data-stage": stage, "data-asset-id": key, "data-sha256": a["sha256"]},
        )
        replace_or_add(ix, e, icon, "replace")
        used.append(
            {
                "target": ix.key(e),
                "output_target": "#" + prefix,
                "stage": stage,
                "asset": key,
                "label": label,
                "box": box,
            }
        )
    if v4:
        apply_shared(ix, roles)
    mapped = Index(ix.root)
    address = {ix.key(e): mapped.key(e) for e in ix.nodes if e in mapped.ord}
    for n in native:
        n["output_target"] = address[n["target"]]
        n["output_label_ref"] = address[n["label_ref"]] if n["label_ref"] else None
    safe_tree(ix.root)
    svg = xml(ix.root)
    pix = guide.get("preview", profile["style"].get("preview", {"scale": 2}))
    if not isinstance(pix, dict):
        pix = {"scale": 2}
    bitmap, actual = (
        render(svg, render_size(ix.root, pix), engine) if png else (None, None)
    )
    return (
        svg,
        bitmap,
        {
            "id": ident,
            "flow": flow(ix),
            "uses": used,
            "native_instances": native,
            "renderer": actual,
            **({"graph": locate(topology, address, used)} if v4 else {}),
        },
    )


def page_index(rows, files):
    return [
        {
            "id": r["id"],
            "files": {
                ext: {"path": r[ext], "sha256": digest(files[r[ext]])}
                for ext in ("svg", "png")
                if ext in r
            },
        }
        for r in rows
    ]


def generate(root, c, guide, art, engine, *, draft=False):
    refs = model_records(c["case"], guide, art, draft=draft)
    p = profile_for(root, c, guide, art)
    p["reference_events"] = refs
    p["evidence"] = {
        "files": guide.get("_inputs", {}),
        "style_fields": guide.get("_styles", {}),
        "reviewed": guide.get("reviewed_style", {}),
    }
    p["model_policy"] = guide.get("_model", "optional")
    p["source_choices"] = guide.get("master_panels", {})
    p["locked_panels"] = guide.get("locked_panels", [])
    p["adaptation"] = {
        k: v
        for k, v in guide.items()
        if k
        in {
            "instances",
            "empty_slots",
            "labels",
            "selectors",
            "style_keys",
            "term_columns",
            "state_colors",
            "master_panels",
            "master_px",
            "glyph_box",
            "icon_boxes",
            "insets",
            "frame_shape",
            "locked_panels",
            "term_mode",
        }
    }
    files = {}
    rows = []
    for row in c["rows"]:
        svg, png, info = redraw(
            under(root, row["src"]), row["id"], p, guide, engine, "png" in row
        )
        files[row["svg"]] = svg
        if png:
            files[row["png"]] = png
        rows.append(info)
    p["native_instances"] = [n for info in rows for n in info["native_instances"]]
    p["graphs"] = [r["graph"] for r in rows]
    check(
        p["protected_paint"] == palette(p["graphs"]),
        "state inventory changed during rendering",
    )
    p["master_display"] = {}
    for row, info in zip(c["rows"], rows):
        ix = source_tree(
            under(root, row["src"]), row["id"], guide, p["style"], p["terms"]
        )
        for u in info["uses"]:
            (el,) = ix.select(u["target"], 1)
            w, h = u["box"][2:]
            ent = p["masters"][u["asset"]]
            if ent["kind"] == ".svg":
                from svgkit import viewbox

                _, _, mw, mh = viewbox(parse(recover(ent)))
                displayed = min(w / mw, h / mh) * min(mw, mh)
            else:
                displayed = min(w, h)
            p["master_display"].setdefault(u["stage"], displayed * target_scale(ix, el))
    usage = [dict(figure=r["id"], **item) for r in rows for item in r["uses"]]
    atlas = {
        "selectors": {
            "target": "source SVG after style and node-reference expansion",
            "label_ref": "source SVG after style and node-reference expansion",
            "output_target": "delivered SVG",
            "output_label_ref": "delivered SVG",
            "syntax": "#id or @N, zero-based document order including the root",
        },
        "stage_to_asset": p["stage_to_asset"],
        "native": p["native"],
        "uses": usage,
        "native_instances": p["native_instances"],
        "protected_paint": p["protected_paint"],
        "graphs": p["graphs"],
        "native_counts": dict(Counter(o["stage"] for o in p["native_instances"])),
        "counts": dict(Counter(item["asset"] for item in usage)),
        "assets": {
            key: {k: v for k, v in entry.items() if k != "artwork"}
            for key, entry in p["masters"].items()
        },
    }
    if c["mapping"]:
        files[c["mapping"]] = json_bytes(atlas)
    p["atlas"] = atlas
    p["panel_history"] = [
        {
            "id": str(r["id"]),
            "source": drawing(under(root, r["src"]).read_bytes()),
            "delivery": drawing(files[r["svg"]]),
        }
        for r in c["rows"]
    ]
    from inspect_series import profile_fingerprint

    p["pages"] = page_index(c["rows"], files)
    p["content_sha256"] = profile_fingerprint(p)
    files[c["config"]] = json_bytes(p)
    if not draft:
        from finish import finish_files

        finish_files(c, guide, art, p, files)
    return files


def extend(args):
    """Process one supplied SVG against a delivered profile and compare with its history."""
    p = read_json(args.profile)
    check(p.get("schema") in READABLE, "expected a portable series profile")
    from inspect_series import validate_portable

    validate_portable(p)
    check(
        p["roles"] == read_style(p["style"], p["options"].get("style_keys")),
        "profile roles disagree with the stored style",
    )
    guide = dict(p["options"])
    if args.adapt:
        change = read_json(args.adapt)
        check(
            set(change)
            <= {"instances", "selectors", "labels", "icon_boxes", "empty_slots"},
            "extend only accepts source locators",
        )
        guide.update(change)
    original = Path(args.source).read_bytes()
    receipt = classify(p, original)
    if getattr(args, "require_distinct", False):
        check(
            receipt["relation"] == "different_unconfirmed",
            "source comparison inconclusive: "
            + receipt["relation"]
            + " "
            + receipt["scope"],
        )
    ix = source_tree(Path(args.source), args.id, guide, p["style"], p["terms"])
    roles = layout(ix, guide)
    fresh = []
    shapes = native_map(ix, roles, p["terms"], args.id, guide, fresh)
    check_scientific_palette(p, fresh)
    if p["schema"] == PROFILE:
        hits = identify(ix, roles, p["terms"], str(args.id), guide, p["stage_to_asset"])
        check_extension(p, graph(ix, roles, args.id, fresh, hits, p["terms"], guide))
    for stage, native in shapes.items():
        check(
            stage not in p["native"] or p["native"][stage] == native,
            f"new panel changes shape for {stage}. Restore approved artwork.",
        )
    svg, png, info = redraw(Path(args.source), args.id, p, guide, args.engine)
    from inspect_series import check_graph, check_label_bindings, verify_pixels

    report = check_graph(Path(args.source), svg, args.id, p, guide)
    check(report["uses"] or shapes, "no recognized stages in the new panel")
    check_label_bindings(p, fresh, report["uses"], report.get("graph"))
    if p["schema"] == PROFILE:
        check(info["graph"] == report["graph"], "extension graph changed")
    check(
        info["native_instances"] == report["native_instances"],
        "new panel frame index differs",
    )
    check(
        [dict(figure=args.id, **u) for u in info["uses"]] == report["uses"],
        "new panel usage differs",
    )
    expected_sizes = p["master_display"]
    for name, size in report["master_px"]:
        if p["style"].get("size_space") != "local":
            check(
                name in expected_sizes
                and abs(size - expected_sizes[name]) < max(0.6, size * 0.025),
                f"unexpected master size in the added panel for {name}",
            )
    verify_pixels(svg, png, args.engine, guide=guide, style=p["style"])
    check(original == Path(args.source).read_bytes(), "source changed during run")
    check(p == read_json(args.profile), "profile changed during run")
    receipt.update(
        svg_sha256=digest(svg),
        png_sha256=digest(png),
        profile_sha256=digest(Path(args.profile).read_bytes()),
    )
    info["source_comparison"] = receipt
    files = {
        args.id + ".svg": svg,
        args.id + ".png": png,
        "result.json": json_bytes(info),
    }
    deliver(files, args.output)
    for path, blob in files.items():
        check(
            under(args.output, path).read_bytes() == blob,
            "extension changed after writing",
        )
    print(
        json.dumps(
            {
                "state": "checked",
                "id": args.id,
                "placements": len(info["uses"]),
                "source_comparison": receipt,
            },
            ensure_ascii=False,
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["inspect", "run", "verify", "extend", "draft", "finalize"]
    )
    parser.add_argument("--input", type=Path, default=Path("/input"))
    parser.add_argument("--output", type=Path, default=Path("/app/output"))
    parser.add_argument("--work", type=Path, default=Path("/app/work"))
    parser.add_argument("--engine", default="auto")
    parser.add_argument("--adapt", type=Path)
    parser.add_argument("--art", type=Path)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--id", default="addition")
    parser.add_argument(
        "--require-distinct",
        action="store_true",
        help="Require different local content features. Does not attest independent provenance.",
    )
    a = parser.parse_args()
    if a.action == "extend":
        return extend(a)
    check(not a.require_distinct, "--require-distinct is only for extend")
    guide = read_json(a.adapt) if a.adapt else {}
    a.work.mkdir(parents=True, exist_ok=True)
    from contract import source_rows

    raw_case, raw_rows = source_rows(a.input, guide)
    guide = prepare(a.input, raw_case, raw_rows, guide)
    write_json(
        a.work / "requirements.json",
        {
            "figures": raw_rows,
            "model_policy": guide["_model"],
            "legend_rules": guide.get("legend_rules", {}),
            "styles": guide["_styles"],
            "masters": guide.get("master_panels", {}),
            "locked": guide["locked_panels"],
        },
    )
    if a.action == "inspect":
        from series import scan
        from sources import describe

        write_json(a.work / "inventory.json", scan(a.input))
        case = read_json(under(a.input, "case.json"))
        write_json(a.work / "style_review.json", describe(a.input, case, guide))
        c = spec(a.input, guide)
        from finish import preflight

        c["model_policy"] = guide["_model"]
        c["future_terms"] = guide.get("_future_terms", [])
        c["master_panels"] = guide.get("master_panels", {})
        c["unmapped"] = guide["_styles"]["unmapped"]
        try:
            c["review"] = preflight(c, guide)
        except ValueError as error:
            c["review"] = [str(error)]
        print(
            json.dumps(
                {k: v for k, v in c.items() if k not in {"case", "schema"}},
                ensure_ascii=False,
            )
        )
        return
    from inspect_series import verify

    if a.action == "draft":
        from inspect_series import (
            check_graph,
            enforce_counts,
            validate_portable,
            verify_pixels,
        )

        c = working_set(a.input, guide)
        files = generate(a.input, c, guide, a.art, a.engine, draft=True)
        p = json.loads(files[c["config"]])
        validate_portable(p)
        enforce_counts(
            p["source_map"], p["atlas"]["uses"], c["case"], p["native_instances"]
        )
        for r in c["rows"]:
            check_graph(under(a.input, r["src"]), files[r["svg"]], r["id"], p, guide)
            verify_pixels(
                files[r["svg"]],
                files[r["png"]],
                a.engine,
                guide=guide,
                style=p["style"],
            )
        draft = a.work / "draft"
        deliver(files, draft, draft=True)
        print(
            json.dumps(
                {
                    "state": "draft",
                    "directory": str(draft),
                    "rows": c["rows"],
                    "remaining": "Verify the actual contract, model requirements, formats, internal paths and result.json before delivery.",
                },
                ensure_ascii=False,
            )
        )
        return
    c = spec(a.input, guide)
    if a.action in ("run", "finalize"):
        from finish import preflight, from_draft

        preflight(c, guide)
        files = (
            from_draft(a.work / "draft", a.input, c, guide, a.art)
            if a.action == "finalize"
            else generate(a.input, c, guide, a.art, a.engine)
        )
        with tempfile.TemporaryDirectory(dir=a.work) as temp:
            draft = Path(temp) / "draft"
            deliver(files, draft)
            outcome = verify(a.input, draft, guide, a.engine, a.art)
            check(outcome["state"] == "checked", "incomplete evidence")
            deliver(files, a.output)
            for path, blob in files.items():
                check(
                    under(a.output, path).read_bytes() == blob, "changed after delivery"
                )
    if a.action == "verify":
        outcome = verify(a.input, a.output, guide, a.engine, a.art)
    outcome["scope"] = (
        "已按原稿、合同与最终文件复核。工具回执只做内容核对。请另查调用日志、新稿复用与目视效果。"
    )
    write_json(a.work / "verification.json", outcome)
    print(
        json.dumps(
            {
                "state": outcome["state"],
                "figures": len(outcome["figures"]),
                "files": len(outcome["hashes"]),
                "audit": str(a.work / "verification.json"),
                "scope": outcome["scope"],
                "review": "Inspect each delivered PNG. Report only checks actually performed. Reusing any input from this batch is a replay, even under a new filename or ID.",
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, TypeError, ImportError, IndexError) as e:
        print("folio: " + str(e), file=sys.stderr)
        raise SystemExit(2)
