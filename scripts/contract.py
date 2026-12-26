"""Resolve document identities and contract fields without consulting generated files."""

from __future__ import annotations

import re
from pathlib import Path

from deliver import FILES, JSON_KEYS, NESTED, SCHEMAS, relative
from originals import art_map, input_file
from svgkit import check, read_json, under


def field_role(key):
    k = re.sub(r"(?<=[a-z])([A-Z])", r"_\1", key).lower().strip()
    k = re.sub(r"(_paths?|_files?|_urls?|_name)$", "", k)
    if k in ("case_id", "caseid"):
        return "case_id"
    if k in ("id", "figure_id", "panel_id", "key", "稿号", "图号", "figure"):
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
        "series_config",
        "reuse_config",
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
        "预览",
        "预览图",
    ):
        return "png"
    if k in (
        "figures",
        "panels",
        "diagrams",
        "图组",
        "images",
        "series",
        "outputs",
        "artifacts",
        "files",
    ):
        return "figures"


def spec(root, guide):
    root = Path(root).resolve()
    case = read_json(under(root, "case.json"))
    contract = case.get("output_contract", {})
    check(isinstance(contract, dict) and "case_id" in case, "read case_id and output_contract")
    files = []
    fields = []
    schemas = []

    def visit(obj):
        for key, val in obj.items():
            if key in FILES:
                for f in [val] if isinstance(val, str) else val:
                    if isinstance(f, dict):
                        if not f.get("required", True):
                            continue
                        f = next(
                            (f[n] for n in ("path", "filename", "file", "name") if n in f), None
                        )
                    check(f and isinstance(f, str), "ambiguous list of required files")
                    name = relative(f)
                    if name != "result.json" and name not in files:
                        files.append(name)
            elif key in JSON_KEYS or key == "required":
                for f in [val] if isinstance(val, str) else val:
                    if isinstance(f, dict):
                        f = f.get("field", f.get("key", f.get("name")))
                    if f:
                        fields.append(f)
            elif key in NESTED:
                if isinstance(val, dict):
                    visit(val)
                elif isinstance(val, list):
                    fields.extend(val)
            elif key in SCHEMAS and isinstance(val, dict):
                schemas.append(val)

    visit(contract)
    if "properties" in contract:
        schemas.append(contract)

    def locate(raw):
        name = raw.removeprefix("/input/").removeprefix("./")
        if under(root, name).is_file():
            return name
        f = input_file(root, Path(name).name, True)
        return f.relative_to(root).as_posix()

    source = case.get("figures", case.get("panels", case.get("drawings", [])))
    if not source and isinstance(case.get("inputs"), dict):
        source = case["inputs"].get("figures", [])
    if not source:
        source = guide.get("sources", [])
    if not source:
        paths = sorted(
            f
            for f in root.rglob("*.svg")
            if re.match(
                r"(?:series|fig(?:ure)?|panel|diagram|draft|slide)[_-]?\w+", f.stem, re.IGNORECASE
            )
        )
        if not paths:
            m = input_file(root, "assets_map.json")
            a, b = art_map(read_json(m)) if m else ({}, {})
            paths = sorted(
                f
                for f in root.rglob("*.svg")
                if f.stem not in a.values()
                and f.name not in {Path(v).name for v in b.values()}
                and f.stem.lower() not in {"reference", "example", "template"}
            )
        source = [f.relative_to(root).as_posix() for f in paths]
    if isinstance(source, dict):
        source = [
            {"id": k, **(x if isinstance(x, dict) else {"src": x})} for k, x in source.items()
        ]
    check(isinstance(source, list) and source, "give sources explicitly in the adapter")
    rows = []
    for item in source:
        if isinstance(item, str):
            item = {"src": item}
        src = next(
            (
                item[k]
                for k in (
                    "src",
                    "input",
                    "source",
                    "source_svg",
                    "input_svg",
                    "file",
                    "path",
                    "svg",
                )
                if isinstance(item.get(k), str)
            ),
            None,
        )
        check(src, "unrecognized figure input")
        src = locate(src)
        ident = item.get(
            "id",
            item.get(
                "figure_id",
                re.sub(
                    r"^(?:series|figure|panel|fig)[_-]", "", Path(src).stem, flags=re.IGNORECASE
                ),
            ),
        )
        check(isinstance(ident, (str, int)) and str(ident).strip(), "invalid figure id")
        rows.append({"id": ident, "src": src})
    check(len({str(r["id"]) for r in rows}) == len(rows), "ambiguous figure id")
    paths = guide.get("paths", {})
    for ext in ("svg", "png"):
        names = [f for f in files if f.lower().endswith("." + ext)]
        if (
            not names
            and ext == "png"
            and files
            and not any("png" in f.lower() or "preview" in f.lower() for f in fields)
            and not guide.get("png")
        ):
            continue
        for i, row in enumerate(rows):
            selected = paths.get(str(row["id"]), {}).get(ext)
            if selected is None and names:
                stems = [str(row["id"]).lower(), Path(row["src"]).stem.lower()]
                exact = [n for n in names if Path(n).stem.lower() in stems]
                found = exact or [
                    n
                    for n in names
                    if any(
                        re.search(
                            r"(?:^|[_-])" + re.escape(k) + r"(?:$|[_-])", Path(n).stem.lower()
                        )
                        for k in stems
                    )
                ]
                if len(found) == 1:
                    selected = found[0]
                elif len(names) == len(rows):
                    selected = names[i]
                else:
                    raise ValueError(f"declare paths for {row['id']} and {ext}")
            row[ext] = selected or f"figures/{row['id']}.{ext}"
    jsons = [f for f in files if f.endswith(".json")]
    maps = [
        p
        for p in jsons
        if re.search(
            r"asset|mapping|bindings|素材|映射|(^|[_-])map([_.-]|$)", Path(p).name, re.IGNORECASE
        )
    ]
    configs = [p for p in jsons if p not in maps]
    config = paths.get("config", configs[0] if len(configs) == 1 else "style_config.json")
    mapping = paths.get("mapping", maps[0] if len(maps) == 1 else None)
    if not mapping and (
        not jsons or any(field_role(f.split(".")[-1]) == "mapping" for f in fields)
    ):
        mapping = "asset_mapping.json"
    deliveries = (
        [r[k] for r in rows for k in ("svg", "png") if k in r]
        + [config]
        + ([mapping] if mapping else [])
    )
    check(len({p.casefold() for p in deliveries}) == len(deliveries), "output path collision")
    check(
        set(files) <= set(deliveries),
        f"extra required files need case-specific support: {sorted(set(files) - set(deliveries))}",
    )
    return {
        "rows": rows,
        "config": config,
        "mapping": mapping,
        "case": case,
        "fields": fields,
        "schema": schemas[0] if schemas else None,
        "files": deliveries,
    }


def expected_result(contract, guide):
    """Use names and shapes from the case. Unknown leaves need explicit task evidence."""
    rows = contract["rows"]

    def basic(row):
        return {"figure_id": row["id"], **{k: row[k] for k in ("svg", "png") if row.get(k)}}

    def construct(key, schema, row=None, path=""):
        label = (path + "." + key).strip(".")
        kind = guide.get("fields", {}).get(label, field_role(key))
        if kind == "case_id":
            return contract["case"]["case_id"]
        if key in {"status", "state"} and "enum" in schema:
            success = next(
                (s for s in schema["enum"] if s in {"success", "ok", "complete", "completed"}),
                None,
            )
            check(success, "no declared success value")
            return success
        if "const" in schema:
            return schema["const"]
        if "properties" in schema:
            props = schema["properties"]
            required = schema.get("required", list(props))
            return {k: construct(k, props.get(k, {}), row, label) for k in required}
        if schema.get("type") == "array" or "items" in schema:
            item = schema.get("items", {})
            if "properties" in item:
                return [construct("", item, r, label + "[]") for r in rows]
            if kind in ("svg", "png"):
                return [r[kind] for r in rows]
        if kind == "figures":
            return list(map(basic, rows))
        if kind in ("config", "mapping") and contract.get(kind):
            return contract[kind]
        if row and kind in ("id", "svg", "png") and kind in row:
            return row[kind]
        if kind in ("svg", "png"):
            return [r[kind] for r in rows]
        raise ValueError(
            f"unresolved result field {label}. Use fields adapter or complete the result manually."
        )

    schema = contract["schema"] or {}
    if schema.get("properties"):
        result = construct("", schema)
    elif contract["fields"]:
        s = {"properties": {}}
        for field in contract["fields"]:
            target = s
            for key in field.removeprefix("$.").split("."):
                sub = target.setdefault("properties", {}).setdefault(
                    key.removesuffix("[]").removesuffix("[*]"), {}
                )
                if key.endswith(("[]", "[*]")):
                    sub["type"] = "array"
                    sub = sub.setdefault("items", {})
                target = sub
        result = construct("", s)
    else:
        result = {
            "case_id": contract["case"]["case_id"],
            "figures": list(map(basic, rows)),
            "config": contract["config"],
        }
        if contract.get("mapping"):
            result["mapping"] = contract["mapping"]
    result.setdefault("case_id", contract["case"]["case_id"])
    return result
