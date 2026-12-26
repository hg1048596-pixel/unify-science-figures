"""Validate a case-specific result and stage a clean delivery, writing result.json last."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from xml.etree.ElementTree import ParseError

from preview import png_check
from series import check_stage
from svgkit import check, digest, json_bytes, parse, read_json, under

JSON_KEYS = {
    "required_fields",
    "required_keys",
    "required_result_fields",
    "result_required_fields",
    "result_json_fields",
    "result_json_required_fields",
    "result_json_required_keys",
    "required_result_keys",
    "required_json_fields",
    "result_fields",
    "required_result_json_fields",
}
FILES = {
    "required_files",
    "required_artifacts",
    "expected_files",
    "output_files",
    "required_paths",
    "required_outputs",
}
SCHEMAS = {"result_schema", "result_json_schema", "json_schema", "schema"}
NESTED = {"result_json", "result.json", "result", "metadata"}
TYPES = {
    "null": lambda x: x is None,
    "array": lambda x: isinstance(x, list),
    "object": lambda x: isinstance(x, dict),
    "string": lambda x: isinstance(x, str),
    "number": lambda x: type(x) in (int, float),
    "integer": lambda x: type(x) is int,
    "boolean": lambda x: type(x) is bool,
}


def field_role(key):
    k = re.sub(r"(?<=[a-z])([A-Z])", r"_\1", key).lower().strip()
    k = re.sub(r"(_paths?|_files?|_urls?|_name)$", "", k)
    k = re.sub(r"_(?:json|yaml)$", "", k)
    if k in ("case_id", "caseid"):
        return "case_id"
    if k in (
        "id",
        "ids",
        "figure_id",
        "figure_ids",
        "panel_id",
        "panel_ids",
        "key",
        "稿号",
        "图号",
        "figure",
    ):
        return "id"
    if k in (
        "config",
        "profile",
        "configuration",
        "reusable_style",
        "style",
        "style_guide",
        "style_config",
        "style_profile",
        "style_settings",
        "theme",
        "series_config",
        "reuse_config",
        "style_configuration",
        "style_spec",
        "style_rules",
        "reusable_config",
        "样式",
        "配置",
        "样式配置",
    ):
        return "config"
    if k in (
        "atlas",
        "asset_map",
        "assets_map",
        "mapping",
        "map",
        "asset_mapping",
        "stage_map",
        "stage_to_asset",
        "asset_to_stage",
        "asset_to_stage_map",
        "stage_to_asset_map",
        "asset_stage_map",
        "asset_stage_mapping",
        "asset_bindings",
        "素材",
        "映射",
        "素材映射",
    ):
        return "mapping"
    if k in (
        "svg",
        "svgs",
        "vector",
        "vectors",
        "editable_svg",
        "output_svg",
        "output_svgs",
        "figure_svg",
        "svg_figures",
        "editable_svgs",
        "unified_svgs",
        "svg_output",
        "矢量图",
        "图稿",
    ):
        return "svg"
    if k in (
        "png",
        "pngs",
        "preview",
        "previews",
        "preview_png",
        "png_preview",
        "output_png",
        "output_pngs",
        "figure_png",
        "preview_pngs",
        "png_previews",
        "预览",
        "预览图",
    ):
        return "png"
    if k in (
        "figures",
        "panels",
        "diagrams",
        "figure_outputs",
        "figure_results",
        "unified_figures",
        "图组",
        "images",
        "series",
        "outputs",
        "artifacts",
        "files",
    ):
        return "figures"


def get_all(obj, path):
    if isinstance(obj, dict) and path in obj:
        return [obj[path]]
    parts = (
        path[1:].split("/")
        if path.startswith("/")
        else re.sub(r"\[(\*|\d*)\]", lambda m: "." + (m[1] or "*"), path).split(".")
    )
    if parts[:1] == ["$"]:
        parts = parts[1:]
    values = [obj]
    for raw in parts:
        part = raw.replace("~1", "/").replace("~0", "~")
        found = []
        for val in values:
            if part == "*" and isinstance(val, (dict, list)):
                check(val, f"empty collection at {path!r}")
                found.extend(val.values() if isinstance(val, dict) else val)
            elif isinstance(val, list) and part.isdigit() and int(part) < len(val):
                found.append(val[int(part)])
            else:
                check(
                    isinstance(val, dict) and part in val,
                    f"missing required field {path!r}",
                )
                found.append(val[part])
        values = found
    return values


def shape(value, spec, at, notes):
    if isinstance(spec, bool):
        check(spec, f"schema forbids {at}")
        return
    check(isinstance(spec, dict), f"invalid schema at {at}")
    type_spec = spec.get("type")
    if type_spec:
        types = [type_spec] if isinstance(type_spec, str) else type_spec
        check(
            any(t in TYPES and TYPES[t](value) for t in types),
            f"{at} expected {type_spec!r}",
        )
    if "enum" in spec:
        check(value in spec["enum"], f"{at} not one of permitted values")
    if "const" in spec:
        check(value == spec["const"], f"wrong value at {at}")
    if isinstance(value, dict):
        props = spec.get("properties", {})
        check(
            not set(spec.get("required", [])) - set(value),
            f"{at} missing {sorted(set(spec.get('required', [])) - set(value))}",
        )
        if spec.get("additionalProperties") is False:
            check(
                set(value) <= set(props),
                f"extra fields in {at}: {set(value) - set(props)}",
            )
        for name, child in value.items():
            if name in props:
                shape(child, props[name], f"{at}.{name}", notes)
            elif isinstance(spec.get("additionalProperties"), dict):
                shape(child, spec["additionalProperties"], f"{at}.{name}", notes)
    if isinstance(value, list):
        check(
            spec.get("minItems", 0) <= len(value) <= spec.get("maxItems", len(value)),
            f"wrong item count at {at}",
        )
        if "items" in spec:
            for n, child in enumerate(value):
                shape(child, spec["items"], f"{at}[{n}]", notes)
    if isinstance(value, str):
        check(
            spec.get("minLength", 0) <= len(value) <= spec.get("maxLength", len(value)),
            f"wrong string length at {at}",
        )
        if "pattern" in spec:
            check(re.search(spec["pattern"], value), f"{at} does not match pattern")
    known = {
        "$schema",
        "title",
        "description",
        "type",
        "properties",
        "required",
        "items",
        "minItems",
        "maxItems",
        "minLength",
        "maxLength",
        "pattern",
        "enum",
        "const",
        "additionalProperties",
    }
    extra = set(spec) - known
    if extra:
        notes.add(f"review schema keywords {sorted(extra)} at {at}")


def inline_refs(schema):
    """Expand simple local pointers used for per-figure structures, without external fetches."""
    remaining = 4096

    def resolve(node, seen=()):
        nonlocal remaining
        remaining -= 1
        check(remaining >= 0, "schema too large for automatic expansion")
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            ref = node["$ref"]
            check(
                isinstance(ref, str) and ref.startswith("#/"),
                "expected a local schema pointer",
            )
            check(
                ref not in seen and len(seen) < 32,
                "recursive schema needs manual interpretation",
            )
            check(
                set(node)
                <= {"$ref", "title", "description", "$defs", "definitions", "$schema"},
                f"review sibling constraints for {ref}",
            )
            target = schema
            for segment in ref[2:].split("/"):
                key = segment.replace("~1", "/").replace("~0", "~")
                check(
                    isinstance(target, dict) and key in target,
                    f"missing schema pointer {ref}",
                )
                target = target[key]
            return resolve(target, seen + (ref,))
        obj = {k: v for k, v in node.items() if k not in {"$defs", "definitions"}}
        if "properties" in node:
            obj["properties"] = {
                k: resolve(v, seen) for k, v in node["properties"].items()
            }
        for key in ("items", "additionalProperties"):
            if key in node:
                obj[key] = resolve(node[key], seen)
        return obj

    return resolve(schema)


def validate_schema(value, spec, notes):
    def no_remote(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if k in {"$ref", "$dynamicRef", "$recursiveRef"}:
                    check(
                        isinstance(v, str) and v.startswith("#"),
                        "only local schema refs supported",
                    )
                no_remote(v)
        elif isinstance(node, list):
            for child in node:
                no_remote(child)

    no_remote(spec)
    try:
        import jsonschema
    except ImportError:
        shape(value, inline_refs(spec), "result", notes)
    else:
        try:
            jsonschema.validate(value, spec)
        except (jsonschema.ValidationError, jsonschema.SchemaError) as e:
            raise ValueError(
                f"JSON schema: {list(e.absolute_path)} {e.message[:400]}"
            ) from e


def relative(name):
    return name.removeprefix("/app/output/").removeprefix("./")


def check_pairs(result, ledger, pair_fields=None, id_field=None):
    """Existence alone cannot detect a pair of swapped previews."""
    planned = {
        it["svg"]: (it["png"], it["id"]) for it in ledger["figures"] if it.get("png")
    }
    confirmed = set()

    def one(svg, png, key=None):
        check(
            isinstance(svg, str) and isinstance(png, str), "expected two figure paths"
        )
        source, preview = relative(svg), relative(png)
        check(source in planned, f"unrecognized SVG in figure pair: {svg}")
        target, figure_id = planned[source]
        check(
            preview == target, f"wrong preview for {svg}: expected {target}, got {png}"
        )
        if key is not None:
            check(
                str(key) == str(figure_id), f"{svg} belongs to {figure_id}, got {key}"
            )
        confirmed.add(source)

    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)
        if not isinstance(value, dict):
            return
        for left, right in (
            ("svg", "png"),
            ("svg_path", "png_path"),
            ("svg", "preview_png"),
            ("svg_path", "preview_path"),
            ("svg", "preview"),
            ("svg_paths", "png_paths"),
            ("svg_files", "png_files"),
            ("svgs", "pngs"),
            ("svg_paths", "preview_paths"),
        ):
            a, b = value.get(left), value.get(right)
            if isinstance(a, str) and isinstance(b, str) and relative(a) in planned:
                one(a, b, value.get("figure_id", value.get("id")))
            elif (
                isinstance(a, list)
                and isinstance(b, list)
                and a
                and all(
                    isinstance(item, str) and relative(item) in planned for item in a
                )
            ):
                check(len(a) == len(b), "unequal SVG and PNG lists")
                for s, p in zip(a, b):
                    one(s, p)
        for child in value.values():
            visit(child)

    if pair_fields:
        left, right = pair_fields
        svgs, pngs = field_values(result, left), field_values(result, right)
        ids = field_values(result, id_field) if id_field else [None] * len(svgs)
        check(
            len(svgs) == len(pngs) == len(ids) == len(planned),
            "figure pair count differs from plan",
        )
        for s, p, i in zip(svgs, pngs, ids):
            one(s, p, i)
        check(confirmed == set(planned), "duplicate or missing figure pairs")
    else:
        check(not id_field, "use --id-field with --pair-fields")
        visit(result)
    return sorted(confirmed), sorted(set(planned) - confirmed)


def file_entry(entry):
    """A mixed required list can hold both files and paths to JSON fields."""
    if isinstance(entry, dict):
        return any(k in entry for k in ("filename", "file", "path")) and not any(
            k in entry for k in ("field", "key")
        )
    if not isinstance(entry, str):
        return False
    if entry.startswith(("$.", "/")) and not entry.startswith("/app/output/"):
        return False
    if re.search(r"\[(?:\*|\d*)\]|\.\*\.", entry):
        return False
    stem, _, ext = entry.lower().rpartition(".")
    if field_role(stem) == "figures":
        return False
    return bool(stem) and ext in {
        "png",
        "svg",
        "json",
        "csv",
        "yaml",
        "yml",
        "toml",
        "txt",
        "md",
        "css",
        "pdf",
        "jpg",
        "jpeg",
        "webp",
        "tiff",
    }


def preserve_order(note):
    return (type(note) is str and re.fullmatch(
        r"(?:(?:keep|preserve|maintain) (?:the )?(?:original|input)(?: figure| panel)? order|"
        r"(?:保留|保持)(?:原始?|输入)(?:图号|图稿|图)?顺序)[.。]?",
        " ".join(note.split()), re.I) is not None)


def requirements(contract):
    """Use the same file/field classification for planning and for delivery."""
    notes, fields, files, schemas = set(), [], ["result.json"], []

    def collect(value, is_file, key):
        if isinstance(value, dict):
            if any(k in value for k in ("path", "filename", "field", "key")):
                value = [value]
            elif is_file and not all(Path(k).suffix for k in value):
                for section in value.values():
                    collect(section, True, key)
                return
            else:
                value = list(value)
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            notes.add(f"interpret {key} manually")
            return
        for item in value:
            if isinstance(item, dict) and item.get("required") is False:
                continue
            if isinstance(item, dict):
                candidate = (
                    ("path", "filename", "file", "name")
                    if is_file
                    else ("field", "key", "name", "path")
                )
                item = next((item[c] for c in candidate if c in item), None)
            if not isinstance(item, str) or not item:
                notes.add(f"unrecognized entry in {key}")
            elif is_file:
                if any(c in item for c in "*?{}<>") or not Path(item).suffix:
                    notes.add(f"resolve file specification {item!r}")
                else:
                    files.append(relative(item))
            else:
                fields.append(item)

    def visit(obj, path):
        if not isinstance(obj, dict):
            notes.add(f"read {path} directly")
            return
        structured = (
            "properties" in obj or obj.get("type") == "object" or "$schema" in obj
        )
        if structured:
            schemas.append((path, obj))
        for key, val in obj.items():
            if path == "output_contract" and key == "notes" and preserve_order(val):
                continue
            if path == "output_contract" and key == "preview_scale":
                check(type(val) in (int, float) and 0 < val < float("inf"), "invalid preview scale")
                continue
            elif key in FILES:
                collect(val, True, key)
            elif key in JSON_KEYS:
                collect(val, False, key)
            elif key == "required" and not structured:
                for entry in val if isinstance(val, list) else [val]:
                    collect([entry], file_entry(entry), key)
            elif key == "required":
                continue  # Schema required contains literal property names, not paths.
            elif key in SCHEMAS and isinstance(val, dict):
                if {"$schema", "$ref", "properties", "type", "required"} & set(val):
                    schemas.append((path + "." + key, val))
                else:
                    notes.add(f"interpret {path}.{key} manually")
            elif key in NESTED:
                if isinstance(val, list):
                    collect(val, False, key)
                else:
                    visit(val, path + "." + key)
            elif key not in {
                "$schema",
                "title",
                "description",
                "type",
                "properties",
                "additionalProperties",
                "$defs",
                "definitions",
            }:
                notes.add(f"inspect {path}.{key}")

    visit(contract or {}, "output_contract")
    if not contract:
        notes.add("check task.md for all deliverables")
    return list(dict.fromkeys(files)), list(dict.fromkeys(fields)), schemas, notes


def field_values(result, path):
    values = get_all(result, path)
    if len(values) == 1 and isinstance(values[0], list):
        return values[0]
    return values


def check_contract(case, result, names, *, required=(), file_fields=(), preview_verified=False):
    check(
        isinstance(result, dict)
        and "case_id" in case
        and "case_id" in result
        and type(case["case_id"]) is type(result["case_id"])
        and case["case_id"] == result["case_id"],
        "case_id must match the input, including its type",
    )
    contract = case.get("output_contract")
    for key in [
        "config",
        "style_config",
        "mapping",
        "asset_mapping",
        "asset_map",
        "style_path",
        "mapping_path",
    ]:
        val = result.get(key)
        if not isinstance(val, str):
            continue
        ref = relative(val)
        check(
            ref in names
            and Path(ref).suffix.lower()
            in {".json", ".yaml", ".yml", ".toml", ".csv", ".txt", ".css"},
            f"wrong reference for {key}: {val!r}",
        )
        stem = Path(ref).stem.lower()
        check(
            not (
                key in {"config", "style_config", "style_path"}
                and stem in {"map", "mapping", "asset_mapping", "assets_map"}
                and "mapping" in result
                and result.get("mapping") != val
            ),
            f"config points at mapping: {val}",
        )
    paths, keys, schemas, notes = requirements(contract)
    if isinstance(contract, dict) and "preview_scale" in contract and not preview_verified:
        notes.add("verify actual PNG sizes against preview_scale")
    if isinstance(contract, dict) and preserve_order(contract.get("notes")):
        def ids(seq):
            if not isinstance(seq, list) or not seq or any(not isinstance(row, dict) for row in seq):
                return None
            keys = [[v for k, v in row.items() if field_role(k) == "id"] for row in seq]
            if any(len(v) != 1 or type(v[0]) not in (str, int) for v in keys):
                return None
            return [(type(v[0]), v[0]) for v in keys]
        source = ids(case.get("figures", case.get("panels")))
        actual = ids(result.get("figures", result.get("panels")))
        if source is None or actual is None:
            notes.add("check original figure order against input IDs")
        else:
            check(source == actual and len(source) == len(set(source)), "wrong original figure order")
    fields, files = set(keys) | set(required), set(paths)
    for _, schema in schemas:
        validate_schema(result, schema, notes)
    for field in fields:
        get_all(result, field)

    def figure_paths(node):
        if isinstance(node, list):
            for child in node:
                figure_paths(child)
        elif isinstance(node, dict):
            for key, val in node.items():
                role = field_role(key)
                if role in {"svg", "png"} and isinstance(val, (str, list)):
                    items = val if isinstance(val, list) else [val]
                    check(items, f"empty figure paths in {key}")
                    for ref in items:
                        check(
                            isinstance(ref, str) and ref.lower().endswith("." + role),
                            f"wrong {role} file at {key}: {ref!r}",
                        )
                        files.add(relative(ref))
                else:
                    figure_paths(val)

    figure_paths(result)
    for pointer in file_fields:
        refs = field_values(result, pointer)
        check(refs, f"empty path list in {pointer}")
        for val in refs:
            check(isinstance(val, str) and val, f"invalid path in {pointer}")
            files.add(relative(val))
    missing = files - names
    check(not missing, f"missing files: {sorted(missing)}")
    return {
        "checked_fields": sorted(fields),
        "checked_files": sorted(files),
        "schemas": [key for key, _ in schemas],
        "manual_review": sorted(notes),
    }


def inspect_file(path):
    check(path.stat().st_size, f"empty file {path}")
    ext = path.suffix.lower()
    if ext == ".svg":
        parse(path)
    elif ext == ".png":
        png_check(path.read_bytes())
    elif ext == ".json":
        read_json(path)
    elif ext == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            check(next(csv.reader(f), None), f"empty CSV {path}")


def collect_delivery(args):
    stage = Path(args.stage).resolve()
    ledger, case, result = map(read_json, (args.report, args.case, args.result))
    check_stage(stage, ledger, strict=False)
    names = set(ledger["files"]) | set(args.extra)
    check("result.json" not in names, "put result.json outside draft")
    check(not any(p.is_symlink() for p in stage.rglob("*")), "symlinks in draft")
    actual = {p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file()}
    check(
        names == actual,
        f"draft mismatch: extra {actual - names}, missing {names - actual}",
    )
    bundle = {}
    for name in sorted(names):
        p = under(stage, name)
        inspect_file(p)
        bundle[name] = p.read_bytes()
    bundle["result.json"] = json_bytes(result)
    report = check_contract(
        case, result, set(bundle), required=args.require, file_fields=args.path_field
    )
    checked, remaining = check_pairs(result, ledger, args.pair_fields, args.id_field)
    report["checked_pairs"] = checked
    if remaining:
        report["manual_review"].append(
            f"verify output references for {remaining} or supply --pair-fields"
        )
    return bundle, report


def deliver(bundle, output, *, draft=False):
    check(
        ("result.json" in bundle) != draft, "only a working draft may omit result.json"
    )
    # Handle a mounted directory without replacing or deleting the mount point.
    path = Path(output)
    check(not path.is_symlink(), "output directory is a symlink")
    path.mkdir(parents=True, exist_ok=True)
    existing = {f.relative_to(path).as_posix() for f in path.rglob("*") if f.is_file()}
    check(not any(f.is_symlink() for f in path.rglob("*")), "output contains symlinks")
    check(
        existing <= set(bundle),
        f"unexpected existing outputs {existing - set(bundle)}; inspect first",
    )
    for name in existing:
        check(
            under(path, name).read_bytes() == bundle[name],
            f"different file already exists: {name}; inspect before replacing",
        )
    for name in [n for n in bundle if n != "result.json"] + (
        [] if draft else ["result.json"]
    ):
        dst = under(path, name)
        if name not in existing:
            dst.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as tmp:
                tmp.write(bundle[name])
            os.replace(tmp.name, dst)
        check(
            digest(dst.read_bytes()) == digest(bundle[name]),
            f"readback failed at {name}",
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", default="/input/case.json")
    parser.add_argument("--stage", default="draft")
    parser.add_argument("--report", default="audit.json")
    parser.add_argument("--result", default="result.json")
    parser.add_argument(
        "--extra", action="append", default=[], help="case-specific extra file in draft"
    )
    parser.add_argument(
        "--require",
        action="append",
        default=[],
        help="additional mandatory key (dot path or JSON pointer)",
    )
    parser.add_argument(
        "--path-field",
        action="append",
        default=[],
        help="key whose value names an output; supports figures[].svg",
    )
    parser.add_argument(
        "--pair-fields",
        nargs=2,
        metavar=("SVG_FIELD", "PNG_FIELD"),
        help="check every SVG and PNG pair, including completeness",
    )
    parser.add_argument(
        "--id-field", help="also match each pair to the expected figure id"
    )
    parser.add_argument("--out", help="copy after validation; default is check only")
    parser.add_argument(
        "--reviewed",
        action="store_true",
        help="confirm manual comparison to case and task",
    )
    args = parser.parse_args()
    bundle, report = collect_delivery(args)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.out:
        check(
            args.reviewed,
            "review the actual task, manual checks, rendered figures and result before --reviewed",
        )
        deliver(bundle, args.out)
        print("readback OK", sorted(bundle))
    else:
        print("automatic checks passed; no delivery written")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, ParseError, TypeError, IndexError) as exc:
        sys.exit("deliver: " + str(exc))
