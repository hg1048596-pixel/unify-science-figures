"""Resolve document identities and contract fields without consulting generated files."""

from __future__ import annotations

import re
from copy import deepcopy
from pathlib import Path

from deliver import field_role, inline_refs, relative, requirements
from originals import art_map, input_file
from svgkit import check, read_json, under


def output_shape(fields, schema):
    """Combine declared paths with required schema leaves, preserving types and enums."""
    root = inline_refs(deepcopy(schema or {}))
    for path in fields:
        node = root
        if path.startswith("/"):
            parts = [
                p.replace("~1", "/").replace("~0", "~") for p in path[1:].split("/")
            ]
        else:
            parts = re.sub(r"\[(?:\*|\d*)\]", ".*", path.removeprefix("$.")).split(".")
        for key in parts:
            check(key and isinstance(node, dict), f"unresolved result path {path}")
            if key == "*" or key.isdigit():
                check(
                    node.get("type", "array") == "array", f"expected an array in {path}"
                )
                node["type"] = "array"
                node = node.setdefault("items", {})
            else:
                props = node.setdefault("properties", {})
                if "required" in node and key not in node["required"]:
                    node["required"].append(key)
                node = props.setdefault(key, {})
    return root


def required_roles(node, guide, path=""):
    if not isinstance(node, dict):
        return set()
    props = node.get("properties", {})
    roles = set()
    for key in node.get("required", list(props)):
        label = (path + "." + key).strip(".")
        roles.add(guide.get("fields", {}).get(label, field_role(key)))
        roles.update(required_roles(props.get(key), guide, label))
    if "items" in node:
        roles.update(required_roles(node["items"], guide, path + "[]"))
    return roles


def source_rows(root, guide):
    root = Path(root).resolve()
    case = read_json(under(root, "case.json"))

    def locate(raw):
        name = raw.removeprefix("/input/").removeprefix("./")
        if under(root, name).is_file():
            return name
        check(
            "/" not in raw and not any(c in raw for c in "*?[]"),
            f"missing declared input {raw}",
        )
        f = input_file(root, name, True)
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
                r"(?:series|fig(?:ure)?|panel|diagram|draft|slide)[_-]?\w+",
                f.stem,
                re.IGNORECASE,
            )
        )
        if not paths:
            from sources import resource

            m = resource(root, case, guide, "assets")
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
            {"id": k, **(x if isinstance(x, dict) else {"src": x})}
            for k, x in source.items()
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
                    "source_file",
                    "svg_path",
                    "input_path",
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
                item.get(
                    "figureId",
                    item.get(
                        "panel_id",
                        re.sub(
                            r"^(?:series|figure|panel|fig)[_-]",
                            "",
                            Path(src).stem,
                            flags=re.IGNORECASE,
                        ),
                    ),
                ),
            ),
        )
        check(type(ident) in (str, int) and str(ident).strip(), "invalid figure id")
        rows.append({"id": ident, "src": src})
    check(len({str(r["id"]) for r in rows}) == len(rows), "ambiguous figure id")
    return case, rows


def spec(root, guide):
    case, rows = source_rows(root, guide)
    return destinations(case, rows, guide)


def working_set(root, guide):
    """Intermediate locations only. No result.json and no claim about the case contract."""
    case, rows = source_rows(root, guide)
    for i, row in enumerate(rows, 1):
        row.update(svg=f"art/page-{i}.svg", png=f"art/page-{i}.png")
    return dict(rows=rows, case=case, config="profile.json", mapping="atlas.json")


def destinations(case, rows, guide):
    contract = case.get("output_contract", {})
    check(
        isinstance(contract, dict) and "case_id" in case,
        "read case_id and output_contract",
    )
    files, fields, schemas, notes = requirements(contract)
    files.remove("result.json")
    supplemental = guide.get("attachments", {})
    check(
        isinstance(supplemental, dict) and set(supplemental) <= set(files),
        "attachments must be declared by the contract",
    )
    files = [f for f in files if f not in supplemental]
    audit_text = [
        f
        for f in files
        if Path(f).stem.lower() in {"audit", "verification", "review"}
        and Path(f).suffix.lower() in {".md", ".txt"}
    ]
    files = [f for f in files if f not in audit_text]
    schema = output_shape(fields, schemas[0][1] if schemas else None)
    roles = required_roles(schema, guide)

    paths = guide.get("paths", {})
    preview_paths = any(paths.get(str(row["id"]), {}).get("png") for row in rows)
    for ext in ("svg", "png"):
        names = [f for f in files if f.lower().endswith("." + ext)]
        if (
            not names
            and ext == "png"
            and (files or "svg" in roles or guide.get("png") is False)
            and not preview_paths
            and "png" not in roles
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
                            r"(?:^|[_-])" + re.escape(k) + r"(?:$|[_-])",
                            Path(n).stem.lower(),
                        )
                        for k in stems
                    )
                ]
                if len(found) == 1:
                    selected = found[0]
                elif not found and len(names) == len(rows):
                    selected = names[i]
                else:
                    raise ValueError(f"declare paths for {row['id']} and {ext}")
            row[ext] = relative(selected) if selected else f"figures/{row['id']}.{ext}"
            check(row[ext].lower().endswith("." + ext), f"wrong extension: {row[ext]}")
    jsons = [f for f in files if f.lower().endswith(".json")]
    maps = [
        p
        for p in jsons
        if re.search(
            r"asset|mapping|bindings|素材|映射|(^|[_-])map([_.-]|$)",
            Path(p).name,
            re.IGNORECASE,
        )
    ]
    configs = [p for p in jsons if p not in maps]
    config = paths.get(
        "config", configs[0] if len(configs) == 1 else "style_config.json"
    )
    mapping = paths.get("mapping", maps[0] if len(maps) == 1 else None)
    if not mapping and (not jsons or "mapping" in roles):
        mapping = "asset_mapping.json"
    config = relative(config)
    mapping = relative(mapping) if mapping else None
    for name in (config, mapping):
        check(
            not name or name.lower().endswith(".json"),
            "profile and mapping must be JSON",
        )
    deliveries = (
        [r[k] for r in rows for k in ("svg", "png") if k in r]
        + [config]
        + audit_text
        + list(supplemental)
        + ([mapping] if mapping else [])
    )
    check(
        len({p.casefold() for p in deliveries + ["result.json"]})
        == len(deliveries) + 1,
        "output path collision",
    )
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
        "schema": schema,
        "files": deliveries,
        "audit_text": audit_text,
        "attachments": supplemental,
        "review": sorted(notes),
    }


def expected_result(contract, guide):
    """Use names and shapes from the case. Unknown leaves need explicit task evidence."""
    rows = contract["rows"]

    def basic(row):
        return {
            "figure_id": row["id"],
            **{k: row[k] for k in ("svg", "png") if row.get(k)},
        }

    def construct(key, schema, row=None, path=""):
        check(isinstance(schema, dict), f"unsupported schema at {path}.{key}")
        label = (path + "." + key).strip(".")
        kind = guide.get("fields", {}).get(label, field_role(key))
        if kind == "case_id":
            return contract["case"]["case_id"]
        if key in {"status", "state"} and "enum" in schema:
            success = next(
                (
                    s
                    for s in schema["enum"]
                    if s in {"success", "ok", "complete", "completed"}
                ),
                None,
            )
            check(success, "no declared success value")
            return success
        if (
            key in {"status", "state"}
            and "const" not in schema
            and schema.get("type", "string") == "string"
        ):
            return "success"
        if (
            label in guide.get("metadata", {})
            and kind not in ("id", "figures", "svg", "png", "config", "mapping")
            and key != "model_use"
        ):
            return guide["metadata"][label]
        if "const" in schema and kind not in (
            "config",
            "mapping",
            "svg",
            "png",
            "id",
            "figures",
        ):
            return schema["const"]
        if "properties" in schema or "required" in schema:
            props = schema.get("properties", {})
            required = schema.get("required", list(props))
            return {k: construct(k, props.get(k, {}), row, label) for k in required}
        if schema.get("type") == "array" or "items" in schema:
            item = schema.get("items", {})
            if "properties" in item or "required" in item:
                return [construct("", item, r, label + "[]") for r in rows]
            if kind in ("svg", "png", "id"):
                return [r[kind] for r in ([row] if row else rows)]
            if kind == "figures" and item.get("type") == "string":
                return [r["svg"] for r in rows]
        if kind == "figures":
            return list(map(basic, rows))
        if kind in ("config", "mapping") and contract.get(kind):
            return contract[kind]
        if row and kind in ("id", "svg", "png") and kind in row:
            return row[kind]
        if kind in ("svg", "png", "id"):
            values = [r[kind] for r in rows]
            if schema.get("type") in ("string", "integer"):
                check(
                    len(values) == 1,
                    f"{label} requires a single value, specify the figure",
                )
                return values[0]
            return values
        raise ValueError(
            f"unresolved result field {label}. Use fields adapter or complete the result manually."
        )

    schema = contract["schema"] or output_shape(contract["fields"], None)
    if schema.get("properties") or schema.get("required"):
        result = construct("", schema)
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
