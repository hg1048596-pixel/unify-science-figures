"""Publish a new full set from a verified prior delivery and one supplied add/replace SVG."""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from contract import destinations, expected_result
from deliver import check_contract, deliver
from folio import extend, page_index
from inspect_series import enforce_counts, profile_fingerprint, validate_portable
from originals import art_map
from provenance import drawing
from relations import palette
from sight import verify_pixels
from svgkit import check, digest, json_bytes, read_json, under


def change(a):
    prior = a.previous.resolve()
    case = read_json(a.case)
    guide = read_json(a.adapt) if a.adapt else {}
    profile = under(prior, a.profile)
    p = read_json(profile)
    validate_portable(p)
    pages = {str(r["id"]): r for r in p["pages"]}
    check(
        list(pages) == [r["id"] for r in p["panel_history"]]
        and len(pages) == len(p["pages"]),
        "bad page index",
    )
    check(
        (a.id in pages) == (a.action == "replace"),
        "add needs an unused ID, replace needs a current ID",
    )
    check(
        all(isinstance(r["id"], str) for r in pages.values()),
        "use a full rebuild for numeric IDs",
    )
    check(
        a.id and "/" not in a.id and a.id not in (".", ".."), "use a portable figure ID"
    )
    check(
        not case.get("requires_image_generation"),
        "a new generation requirement needs a full build",
    )
    ids = list(pages)
    if a.action == "add":
        ids.append(a.id)
    requested = case.get("figures")
    if requested:
        supplied = (
            [x.get("id", x.get("figure_id")) for x in requested]
            if isinstance(requested, list)
            else list(requested)
        )
        check(sorted(supplied) == sorted(ids), "expected full post-change figure IDs")
        ids = supplied
    rows = [
        {
            "id": i,
            "src": a.source.name if i == a.id else pages[i]["files"]["svg"]["path"],
        }
        for i in ids
    ]
    from finish import preflight, resolve_notes, finish_files, check_ledger

    if "preview" in p["options"]:
        guide.setdefault("preview", p["options"]["preview"])
    c = destinations(case, rows, guide)
    preflight(c, guide)
    check_ledger(p, prior)
    check(not c["attachments"], "regenerate attached files against original sources")
    old = {r["id"]: r for r in p["panel_history"]}
    graphs = {g["figure"]: g for g in p["graphs"]}
    prior_data = {}
    for ident, page in pages.items():
        data = {}
        for ext, record in page["files"].items():
            data[ext] = under(prior, record["path"]).read_bytes()
            check(
                digest(data[ext]) == record["sha256"],
                f"prior file changed: {ident}.{ext}",
            )
        check(
            drawing(data["svg"]) == old[ident]["delivery"],
            f"wrong previous SVG {ident}",
        )
        prior_data[ident] = data
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        extend(
            SimpleNamespace(
                profile=profile,
                source=a.source,
                id=a.id,
                output=tmp,
                engine=a.engine,
                adapt=a.locators,
            )
        )
        fresh = read_json(tmp / "result.json")
        new_data = {k: under(tmp, a.id + "." + k).read_bytes() for k in ("svg", "png")}
    fresh["uses"] = [dict(figure=a.id, **use) for use in fresh["uses"]]
    graphs[a.id] = fresh["graph"]
    old[a.id] = {
        "id": a.id,
        "source": fresh["source_comparison"]["source"],
        "delivery": drawing(new_data["svg"]),
    }
    files = {}
    for row in rows:
        i = row["id"]
        data = new_data if i == a.id else prior_data[i]
        for k in ("svg", "png"):
            if k in row:
                check(
                    k in data,
                    "missing prior format, rebuild this page from the original",
                )
                files[row[k]] = data[k]
        verify_pixels(
            data["svg"], data.get("png"), a.engine, guide=p["options"], style=p["style"]
        )
    atlas = p["atlas"]

    def merge(key):
        return [
            v
            for i in ids
            for v in (fresh[key] if i == a.id else atlas[key])
            if v["figure"] == i
        ]

    uses = merge("uses")
    native = merge("native_instances")
    p["graphs"] = atlas["graphs"] = [graphs[i] for i in ids]
    p["native_instances"] = atlas["native_instances"] = native
    for row in native:
        p["native"][row["stage"]] = {"role": row["role"], "shape": row["shape"]}
    atlas["native"] = p["native"]
    atlas["native_counts"] = dict(Counter(n["stage"] for n in native))
    atlas["uses"] = uses
    atlas["counts"] = dict(Counter(u["asset"] for u in uses))
    p["protected_paint"] = atlas["protected_paint"] = palette(p["graphs"])
    p["panel_history"] = [old[i] for i in ids]
    p["pages"] = page_index(rows, files)
    # Freeze asset identities across editions, not the number of occurrences in an older edition.
    if p.get("source_map"):
        p.setdefault("initial_asset_requirements", p["source_map"])
        pairs, paths = art_map(p["source_map"])
        p["source_map"] = {"stage_to_asset": pairs, "assets": paths}
    enforce_counts(p.get("source_map", {}), uses, case, native)
    p["content_sha256"] = profile_fingerprint(p)
    validate_portable(p)
    if c["mapping"]:
        files[c["mapping"]] = json_bytes(atlas)
    files[c["config"]] = json_bytes(p)
    idx = expected_result(c, guide)
    finish_files(c, guide, None, p, files)
    status = check_contract(case, idx, set(files))
    resolve_notes(status, c, guide)
    check(
        not status["manual_review"],
        f"inspect the full contract: {status['manual_review']}",
    )
    check(set(files) == set(c["files"]) | {"result.json"}, "incomplete delivery")
    check(
        prior != a.output.resolve() and prior not in a.output.resolve().parents,
        "write a separate edition",
    )
    deliver(files, a.output)
    validate_portable(read_json(under(a.output, c["config"])))
    print(
        json.dumps(
            dict(action=a.action, figures=ids, updated=a.id, files=len(files)),
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["add", "replace"])
    for name in ["previous", "case", "source", "output"]:
        cli.add_argument("--" + name, type=Path, required=True)
    cli.add_argument("--id", required=True)
    cli.add_argument(
        "--profile", required=True, help="relative path within previous delivery"
    )
    cli.add_argument("--locators", type=Path, help="new SVG selectors, as for extend")
    cli.add_argument(
        "--adapt", type=Path, help="fields and paths of the updated contract"
    )
    cli.add_argument("--engine", default="auto")
    try:
        change(cli.parse_args())
    except (ValueError, KeyError, OSError, TypeError, ImportError, IndexError) as exc:
        cli.error(str(exc))
