"""Inventory, transform, render and replay a collection of editable figures."""

from __future__ import annotations

import argparse
import copy
import csv
import sys
from collections import Counter
from pathlib import Path
from xml.etree.ElementTree import ParseError

from appearance import inspect_roles, local_patch, primitive_sequence, review_series
from labels import labels, slots, standardize, table
from masters import compile_css, extract
from preview import Image, png_check, render, render_size, visible_groups
from svgkit import (
    Index,
    bounds,
    box4,
    check,
    digest,
    dimensions,
    explicit_transform,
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
    viewbox,
    write_json,
    xml,
)

VERSION = "figure-series/1"


def scan(root):
    root = Path(root)
    check(root.is_dir(), f"missing input root {root}")
    report = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        name = path.relative_to(root).as_posix()
        under(root, name)
        info = report[name] = {"bytes": path.stat().st_size}
        suffix = path.suffix.lower()
        if suffix not in (".json", ".csv", ".svg", ".md", ".txt", ".yaml", ".yml"):
            continue
        info["sha256"] = digest(path.read_bytes())
        try:
            if suffix == ".svg":
                image = parse(path)
                info.update(
                    {
                        "canvas": dimensions(image),
                        "viewBox": viewbox(image),
                        "labels": labels(image),
                        "nodes": Index(image).summary(),
                    }
                )
            elif suffix == ".json":
                info["data"] = read_json(path)
            elif suffix == ".csv":
                with path.open(encoding="utf-8-sig", newline="") as handle:
                    info["rows"] = list(csv.reader(handle))
            else:
                info["text"] = path.read_text(encoding="utf-8-sig")
        except (ParseError, ValueError, KeyError, OSError) as exc:
            info["inspect_manually"] = str(exc)
    return report


def resolve(obj, sources):
    if isinstance(obj, str) and obj.startswith(("$style.", "$map.")):
        result = sources
        for part in obj[1:].split("."):
            result = result[int(part)] if isinstance(result, list) else result[part]
        return copy.deepcopy(result)
    if isinstance(obj, list):
        return [resolve(v, sources) for v in obj]
    if isinstance(obj, dict):
        return {k: resolve(v, sources) for k, v in obj.items()}
    return obj


def load_locked(root, spec, key):
    data = under(root, spec[key]).read_bytes()
    sha = digest(data)
    check(
        not spec.get("sha256") or spec["sha256"] == sha,
        f"changed source {spec[key]!r}; inspect before refreshing the lock",
    )
    spec["sha256"] = sha
    return data


def apply_rules(ix, roles, rules, important, space="local", display_width=None):
    applied, native = [], []
    for rule in rules:
        role = rule.get("role")
        patch = {**(roles[role] if role else {}), **rule.get("set", {})}
        targets = ix.select(rule["select"], rule.get("count"))
        check(targets or rule.get("optional"), f"unmatched rule {rule['select']}")
        for el in targets:
            local = local_patch(ix, el, patch, rule.get("size_space", space), display_width)
            paint(el, local, important=important)
            if "stage" in rule:
                check(
                    isinstance(rule["stage"], str) and rule["stage"] and role,
                    "a native stage needs a stable stage string and a named role",
                )
                native.append((el, rule["stage"], role, local))
        applied.append(
            {
                "role": role,
                "select": rule["select"],
                "set": patch,
                "matched": [ix.key(el) for el in targets],
            }
        )
    return applied, native


def native_usage(ix, native, fig, sha):
    """Credit original editable marks even when there is no separate icon file."""
    entries, attached, seen = [], set(ix.root.iter()), set()
    for el, stage, role, patch in native:
        check(el in attached, f"native stage {stage} was replaced; map the placed asset instead")
        check(el not in seen, f"duplicate native stage binding at {ix.key(el)}")
        check(
            not any(
                tag(p) in {"defs", "clipPath", "marker", "mask", "symbol"}
                for p in [el, *ix.ancestors(el)]
            ),
            f"{stage} must point to a visible instance",
        )
        check(
            all(el.get(k) == str(v).strip() for k, v in patch.items()),
            f"another rule changed {stage}; combine its final properties in one rule",
        )
        seen.add(el)
        entries.append(
            {
                "figure": fig["id"],
                "stage": stage,
                "role": role,
                "properties": patch,
                "target": ix.key(el),
                "shape": tag(el),
                "primitives": primitive_sequence(ix, el),
                "source": fig["src"],
                "sha256": sha,
            }
        )
    return entries


def probe_tree(ix, native, uses, fig):
    """Assign anonymous source marks IDs only in a disposable checking copy."""
    targets = [el for el, *_ in native]
    if fig.get("probe_select"):
        extra = ix.select(fig["probe_select"])
        check(extra, "probe_select found no targets")
        targets.extend(extra)
    ids = [p["element_id"] for p in uses] + list(fig.get("probe_ids", []))
    copy_root = copy.deepcopy(ix.root)
    copies = dict(zip(ix.root.iter(), copy_root.iter()))
    taken = {el.get("id") for el in copy_root.iter()}
    generated = {}
    for el in targets:
        check(el in copies, f"probe target {ix.key(el)} is no longer in the output")
        current = copies[el]
        ident = current.get("id")
        if not ident:
            ident = f"probe-{ix.ord[el]}"
            while ident in taken:
                ident += "x"
            taken.add(ident)
            current.set("id", ident)
            generated[ident] = ix.key(el)
        ids.append(ident)
    stages = {item["element_id"]: item["stage"] for item in uses}
    stages.update({copies[el].get("id"): stage for el, stage, *_ in native})
    return copy_root, list(dict.fromkeys(ids)), generated, stages


def visual_position(ix, el):
    return {
        "at": ix.key(el),
        "tag": tag(el),
        "geometry": {
            k: el.get(k)
            for k in (
                "d",
                "points",
                "x",
                "y",
                "cx",
                "cy",
                "r",
                "rx",
                "ry",
                "width",
                "height",
                "x1",
                "x2",
                "y1",
                "y2",
                "transform",
                "marker-start",
                "marker-mid",
                "marker-end",
            )
            if k in el.attrib
        },
        "ancestors": [e.get("transform") for e in ix.ancestors(el) if e.get("transform")],
    }


def proof(ix, expected):
    snapshots = {}
    for selector, count in expected.items():
        check(type(count) is int and count >= 0, "counts must be non-negative integers")
        snapshots[selector] = [visual_position(ix, e) for e in ix.select(selector, count)]
    return snapshots


def assert_protected(before, after):
    # Only box corners and explicitly styled label positions may change.
    def fixed(row):
        geom = dict(row["geometry"])
        if row["tag"] == "rect":
            geom.pop("rx", None)
            geom.pop("ry", None)
        if row["tag"] in {"text", "tspan", "textPath"}:
            geom.pop("x", None)
            geom.pop("y", None)
        return (row["tag"], row["at"], geom, row["ancestors"])

    for selector, rows in before.items():
        check(
            [fixed(a) for a in rows] == [fixed(b) for b in after[selector]],
            f"protected geometry or order changed for {selector}",
        )


def from_nodes(ix, spec):
    """Bind by an explicit dictionary of original labels, never by reading order."""
    if spec is None:
        return [], {}
    nodes = ix.select(spec["nodes"], spec.get("count"))
    check(nodes and all(tag(e) == "g" for e in nodes), "node_map.nodes must select source groups")
    labels_in = set(ix.select(spec["labels"]))
    targets = set(ix.select(spec["slots"])) if "slots" in spec else None
    check(targets is not None or "box" in spec, "node_map requires slots or an append box")
    mapping = spec["by_label"]
    check(
        isinstance(mapping, dict) and mapping, "node_map requires an explicit by_label dictionary"
    )
    calls, sources = [], {}
    for node in nodes:
        check(not set(ix.ancestors(node)).intersection(nodes), "node_map groups overlap")

        def only(pool, name, node=node):
            found = [e for e in node.iter() if e in pool]
            check(len(found) == 1, f"{ix.key(node)} needs one {name}, found {len(found)}")
            return found[0]

        label = only(labels_in, "label")
        check(tag(label) in {"text", "tspan", "textPath"}, "expected editable node label")
        value = "".join(run for _, _, run in slots(label)).strip()
        check(value and value in mapping, f"{ix.key(node)}: unmapped source label {value!r}")
        stage = mapping[value]
        if stage is None:
            continue
        target = only(targets, "slot") if targets is not None else node
        attr = spec.get("stage_attr")
        if attr:
            declared = {ix.key(e): e.get(attr) for e in (node, target) if e.get(attr) is not None}
            check(
                declared and all(v == stage for v in declared.values()),
                f"{ix.key(node)}: {attr} disagrees with label {value!r}: {declared}",
            )
        key = ix.key(target)
        sources[key] = {
            "source_node": ix.key(node),
            "source_label": value,
            "label_target": ix.key(label),
        }
        calls.append(
            {
                "stage": stage,
                "select": key,
                "mode": "replace" if targets is not None else "append",
                **{k: spec[k] for k in ("box", "pad") if k in spec},
            }
        )
    return calls, sources


def place_icons(ix, spec, assets, data, bindings, *, fig_id):
    removed, uses, touched = set(), [], set()
    for place in spec:
        stage = place["stage"]
        check(
            isinstance(stage, str) and stage, "each placement needs a non-empty stage identifier"
        )
        key = place.get("asset", bindings.get(stage))
        check(key in assets, f"missing asset binding for {stage!r}: {key!r}")
        check(key == bindings.setdefault(stage, key), f"inconsistent binding for {stage}")
        asset, mode = assets[key], place.get("mode", "replace")
        targets = ix.select(place["select"], place.get("count", 1))
        check(targets, "empty placement")
        for target in targets:
            check(
                target not in removed and not set(ix.ancestors(target)) & removed,
                "detached target",
            )
            if mode == "replace":
                check(not set(target.iter()) & touched, "overlapping icon replacement targets")
                removed.add(target)
            touched.add(target)
            frame = box4(place["box"]) if "box" in place else bounds(target, ix)
            pad = float(place.get("pad", 0))
            check(pad >= 0, "negative padding")
            x, y, w, h = frame
            frame = box4((x + pad, y + pad, w - 2 * pad, h - 2 * pad))
            prefix = "sf-" + str(len(uses) + 1) + "-" + asset["artwork_sha256"][:10]
            attrs = {
                "data-stage": stage,
                "data-asset-id": key,
                "data-source": asset["src"],
                "data-sha256": asset["sha256"],
                "data-artwork-sha256": asset["artwork_sha256"],
            }
            icon = make_icon(
                data[key],
                Path(asset["src"]).suffix.lower(),
                prefix,
                frame,
                attrs,
            )
            replace_or_add(ix, target, icon, mode)
            uses.append(
                {
                    "figure": fig_id,
                    "stage": stage,
                    "asset": key,
                    "target": ix.key(target),
                    "mode": mode,
                    "box": frame,
                    "element_id": prefix,
                    "source": asset["src"],
                    "sha256": asset["sha256"],
                    "artwork_sha256": asset["artwork_sha256"],
                }
            )
    return uses


def process_figure(fig, plan, source, assets, data, bindings, terms, *, engine, probe):
    root = parse(source)
    if not fig.get("keep_css", False):
        compile_css(root)
        for el in root.iter():
            explicit_transform(el)
    else:
        check(
            not (fig.get("places") or plan.get("places")),
            "scope complex host CSS before inserting artwork",
        )
    ix = Index(root)
    counts = fig.get("counts", {})
    starting = proof(ix, counts)
    original = labels(root)
    from_labels, sources = from_nodes(ix, fig.get("node_map", plan.get("node_map")))
    check(
        not (from_labels and fig.get("keep_css")),
        "scope complex host CSS before inserting artwork",
    )
    important = any(
        "!important" in str(e.get("style", ""))
        or tag(e) == "style"
        and "!important" in (e.text or "")
        for e in root.iter()
    )
    rules = plan.get("rules", []) + fig.get("rules", [])
    changes, native = apply_rules(
        ix,
        plan.get("roles", {}),
        rules,
        important,
        fig.get("size_space", plan.get("size_space", "local")),
        fig.get("display_width"),
    )
    term_spec = {**plan.get("terms", {}), **fig.get("term_scope", {})}
    edited, hits = standardize(ix, term_spec, terms if fig.get("apply_terms", True) else {})
    final_text = labels(root)
    if "expect_labels" in fig:
        check(
            final_text == fig["expect_labels"],
            f"label sequence mismatch in {fig['id']}: {final_text}",
        )
    places = from_labels + plan.get("places", []) + fig.get("places", [])
    uses = place_icons(ix, places, assets, data, bindings, fig_id=fig["id"])
    for placement in uses[: len(from_labels)]:
        placement.update(sources[placement["target"]])
    retained = native_usage(ix, native, fig, digest(source))
    if "expect_stages" in fig:
        got = Counter(item["stage"] for item in uses + retained)
        expected = fig["expect_stages"]
        check(
            isinstance(expected, dict)
            and all(isinstance(k, str) and type(v) is int and v >= 0 for k, v in expected.items()),
            "expect_stages needs per-stage integer counts",
        )
        check(
            dict(got) == {k: v for k, v in expected.items() if v},
            f"stage counts {dict(got)} differ from expected {expected}",
        )
    safe_tree(root)
    # Preserve source object identity even if replacement removed several nested
    # descendants. A later @index must never start pointing at a different node.
    survivors = Index(root, original=ix)
    check(
        [textof(t) for t in survivors.select("text")] == final_text,
        "live source text changed while placing icons",
    )
    assert_protected(starting, proof(survivors, counts))
    svg = xml(root)
    summary = {
        "id": fig["id"],
        "src": fig["src"],
        "source_sha256": digest(source),
        "svg": fig["svg"],
        "viewport": dimensions(root),
        "viewBox": viewbox(root),
        "original_labels": original,
        "labels": final_text,
        "term_edits": edited,
        "protected": starting,
        "applied": changes,
        "appearance": inspect_roles(survivors, changes, fig.get("display_width")),
        "placements": uses,
        "native_instances": retained,
    }
    if "orientation" in fig:
        summary["declared_orientation"] = fig["orientation"]
    png = None
    if fig.get("png") or probe != "off":
        size = render_size(root, fig.get("pixels", plan.get("pixels")))
        png, which = render(svg, size, engine)
        summary["renderer"] = which
        summary["px"] = size
        if fig.get("png"):
            summary["png"] = fig["png"]
        if probe != "off":
            trial, group_ids, generated, stages = probe_tree(ix, native, uses, fig)
            summary["probe_sources"] = generated
            summary["stage_probes"] = stages
            summary["display_width"] = fig.get("display_width")
            summary["visibility"] = visible_groups(
                trial, png, size, which, group_ids, {p["element_id"]: p["box"] for p in uses}
            )
    return svg, png, summary, hits


def build(plan, root, art, *, engine="auto", probe="off"):
    plan = copy.deepcopy(plan)
    check(plan.get("schema", VERSION) == VERSION, "unknown plan schema")
    plan["schema"] = VERSION
    check(isinstance(plan.get("figures"), list) and plan["figures"], "no figures")
    root, art = Path(root), Path(art)
    artifacts, evidence, ids, terms_used = {}, [], set(), Counter()
    sources, raw_assets = {}, {}

    def add(name, content, extension=None):
        under(Path.cwd(), name)
        check(
            not extension or Path(name).suffix.lower() == extension,
            f"expected {extension}: {name}",
        )
        check(
            name.casefold() not in {s.casefold() for s in artifacts}
            and name.casefold() != "result.json",
            f"duplicate or reserved output {name}",
        )
        check(content, f"empty output {name}")
        artifacts[name] = content

    for kind in ["style", "map"]:
        src = plan.get(kind + "_source")
        if src:
            if isinstance(src, str):
                src = plan[kind + "_source"] = {"src": src}
            load_locked(root, src, "src")
            sources[kind] = read_json(under(root, src["src"]))
        else:
            sources[kind] = plan.get(kind, {})
    plan["style"] = sources["style"]
    if plan.get("map_source"):
        plan["map"] = sources["map"]
    terms, term_spec = table(plan.get("terms"), root)
    if terms:
        plan["terms"] = term_spec
    raw = plan.get("assets", {})
    for key, item in raw.items():
        origin = item.get("origin", "provided")
        check(origin in {"provided", "generated", "derived"}, f"unknown asset origin {origin}")
        if origin == "generated":
            check(
                item.get("tool") and item.get("prompt"), f"record actual tool and prompt for {key}"
            )
        if origin == "derived":
            check(item.get("basis"), f"state the source and edit for {key}")
        blob = load_locked(root if origin == "provided" else art, item, "src")
        if item.get("extract"):
            check(item["src"].lower().endswith(".svg"), "only SVG supports extraction")
            blob = extract(blob, item["extract"])
        asset_rules = resolve(item.get("rules", []), sources)
        if item["src"].lower().endswith(".svg"):
            parsed = parse(blob)
            compile_css(parsed)
            for el in parsed.iter():
                explicit_transform(el)
            if asset_rules:
                # Freeze the approved appearance once. The exported master, its
                # digest and all inlined instances refer to this same artwork.
                check(
                    all("stage" not in r for r in asset_rules),
                    "bind stages in figures, not master parts",
                )
                apply_rules(
                    Index(parsed), resolve(plan.get("roles", {}), sources), asset_rules, False
                )
                safe_tree(parsed)
                blob = xml(parsed)
            raw_assets[key] = xml(parsed)
        else:
            check(not asset_rules, "raster icons cannot have SVG paint rules")
            raw_assets[key] = blob
        check(
            not item.get("artwork_sha256") or item["artwork_sha256"] == digest(blob),
            f"master {key} has changed; review the source or paint before refreshing artwork_sha256",
        )
        item["artwork_sha256"] = digest(blob)
        if item.get("export"):
            add(item["export"], blob, Path(item["src"]).suffix.lower())
    active = resolve(plan, sources)
    assets = active.get("assets", {})
    bindings = active.setdefault("bindings", {})
    check(all(a in assets for a in bindings.values()), "binding refers to an undeclared asset")
    for n, fig in enumerate(active["figures"]):
        key = fig["id"]
        check(
            isinstance(key, str) and key and key not in ids,
            f"duplicate or blank figure id {key!r}",
        )
        ids.add(key)
        source = load_locked(root, plan["figures"][n], "src")
        try:
            svg, png, rec, hits = process_figure(
                fig,
                active,
                source,
                assets,
                raw_assets,
                bindings,
                terms,
                engine=engine,
                probe=probe,
            )
        except Exception as exc:
            raise ValueError(f"{key}: {exc}") from exc
        terms_used.update(hits)
        add(fig["svg"], svg, ".svg")
        if fig.get("png"):
            add(fig["png"], png, ".png")
        evidence.append(rec)
    for term, count in term_spec.get("counts", {}).items():
        check(terms_used[term] == count, f"term {term}: expected {count}, got {terms_used[term]}")
    uses = [p for row in evidence for p in row["placements"]]
    used = Counter(p["asset"] for p in uses)
    for name, asset in assets.items():
        if "count" in asset:
            check(
                asset["count"] == used[name],
                f"asset {name}: expected {asset['count']}, got {used[name]}",
            )
        check(
            used[name] or asset.get("optional") or asset.get("count") == 0, f"unused asset {name}"
        )
    plan["bindings"] = bindings
    from originals import original_guard

    original_guard(plan, root, art, raw, evidence)
    # Reusable settings are distinct from figure-specific measurements and the QA record.
    native = [item for record in evidence for item in record["native_instances"]]
    atlas = {
        "bindings": bindings,
        "assets": assets,
        "uses": uses,
        "counts": dict(used),
        "native_instances": native,
        "native_counts": dict(Counter(e["stage"] for e in native)),
    }
    if plan.get("map_out"):
        add(plan["map_out"], json_bytes(atlas), ".json")
    plan["resolved"] = {
        "roles": active.get("roles", {}),
        "usage": uses,
        "terms": terms,
        "native_instances": native,
        "term_counts": dict(terms_used),
    }
    if plan.get("config"):
        add(plan["config"], json_bytes(plan), ".json")
    ledger = {
        "schema": VERSION,
        "series_review": review_series(evidence),
        "figures": evidence,
        "assets": atlas,
        "term_counts": dict(terms_used),
        "style": sources["style"],
        "roles": active.get("roles", {}),
        "model_use": plan.get("model_use"),
        "files": {
            name: {"bytes": len(buf), "sha256": digest(buf)} for name, buf in artifacts.items()
        },
    }
    return artifacts, ledger, plan


def check_stage(stage, ledger, *, strict=True):
    stage = Path(stage)
    expected = set(ledger["files"])
    present = {p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file()}
    if strict:
        check(
            present == expected,
            f"missing {sorted(expected - present)}; unexpected {sorted(present - expected)}",
        )
    for item, metadata in ledger["files"].items():
        file = under(stage, item)
        check(
            file.is_file()
            and not file.is_symlink()
            and digest(file.read_bytes()) == metadata["sha256"],
            f"missing, changed or stale {item}",
        )
        if item.lower().endswith(".svg"):
            parse(file)
        if item.lower().endswith(".png"):
            png_check(file.read_bytes())
        if item.lower().endswith(".json"):
            read_json(file)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    s = sub.add_parser("scan", help="read case, style, labels, selectors, transforms and files")
    s.add_argument("--input", default="/input")
    s.add_argument("--save")
    for command in ("build", "replay"):
        p = sub.add_parser(
            command,
            help="create a fresh draft"
            if command == "build"
            else "regenerate in memory and compare every planned file",
        )
        p.add_argument("plan")
        p.add_argument("--input", default="/input")
        p.add_argument("--art", default=".")
        p.add_argument("--stage", default="draft")
        p.add_argument("--report", default="audit.json")
        p.add_argument("--recipe", help="save the full locked recipe outside the draft")
        p.add_argument("--engine", default="auto")
        p.add_argument("--probe", action="store_true", help="test each placed element by ablation")
        p.add_argument(
            "--check-series",
            action="store_true",
            help="stop on cross-figure appearance or mapping warnings",
        )
    args = parser.parse_args()
    if args.action == "scan":
        inventory = scan(args.input)
        if args.save:
            check(
                Path(args.input).resolve() not in Path(args.save).resolve().parents,
                "inventory must not modify the input directory",
            )
            write_json(args.save, inventory)
            for path, info in inventory.items():
                print(
                    path,
                    info.get("canvas", ""),
                    info.get("labels", ""),
                    info.get("inspect_manually", ""),
                )
        else:
            print(json_bytes(inventory).decode())
        return
    if args.probe:
        check(Image is not None, "--probe needs Pillow")
    stage = Path(args.stage).resolve()
    check(Path(args.input).resolve() not in (stage, *stage.parents), "draft must be outside input")
    auxiliary = [Path(p).resolve() for p in [args.report, args.recipe] if p]
    check(len(set(auxiliary)) == len(auxiliary), "use separate audit and recipe paths")
    for path in auxiliary:
        check(
            stage not in (path, *path.parents) and Path(args.input).resolve() not in path.parents,
            "write the audit and recipe outside the draft and input",
        )
        check(path != Path(args.plan).resolve(), "do not overwrite the source plan")
    if args.action == "build":
        check(
            not stage.exists() or not any(stage.iterdir()),
            "use an empty new draft for every build",
        )
    files, ledger, locked = build(
        read_json(args.plan),
        args.input,
        args.art,
        engine=args.engine,
        probe="on" if args.probe else "off",
    )
    for issue in ledger["series_review"][:20]:
        print("Review:", issue, file=sys.stderr)
    if args.check_series:
        check(not ledger["series_review"], "review or repair inconsistent artwork before delivery")
        from sight import verify_pixels

        for rec in ledger["figures"]:
            png = files.get(rec.get("png"))
            opts = (
                {"preview": {"width": rec["px"][0], "height": rec["px"][1]}}
                if rec.get("px")
                else {}
            )
            rec["visual_readback"] = verify_pixels(files[rec["svg"]], png, args.engine, guide=opts)
    if args.action == "build":
        for name, blob in files.items():
            path = under(stage, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(blob)
    check_stage(stage, ledger)
    if args.action == "build":
        write_json(args.report, ledger)
        if args.recipe:
            write_json(args.recipe, locked)
    for f in ledger["figures"]:
        print(
            f["id"],
            "labels",
            f["labels"],
            "icons",
            len(f["placements"]),
            f.get("renderer", "SVG"),
            f.get("px", ""),
        )
    print(args.action, "OK", len(files), "files", "terms", ledger["term_counts"])


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, TypeError, ParseError, IndexError) as exc:
        sys.exit("series: " + str(exc))
