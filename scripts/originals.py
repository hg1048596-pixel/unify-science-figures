"""Read requirements from untouched source material. No generated plan or audit needed."""

from __future__ import annotations

import copy
import csv
import re
import unicodedata
from pathlib import Path

from appearance import prop
from masters import compile_css
from svgkit import (
    URL,
    Index,
    bounds,
    check,
    declarations,
    element,
    explicit_transform,
    length,
    num,
    parse,
    read_json,
    safe_tree,
    tag,
    textof,
    under,
    viewbox,
)

STRUCT = {"defs", "marker", "clipPath", "pattern", "mask", "symbol", "metadata"}
STAGE_ATTR = (
    "data-stage",
    "data-meaning",
    "data-stage-id",
    "data-object",
    "data-semantic",
)
ROLE = {
    "legend": "legend colorbar colourbar legend-key legend-item",
    "heading": "title heading headline",
    "kicker": "kicker eyebrow",
    "note": "note unit caption value footnote annotation detail subtitle",
    "label": "label node-label stage-label name text node-text",
    "node": "node station stage process step module card",
    "frame": "frame box panel node-box node-bg stage-box container node-shape",
    "slot": "slot icon-slot placeholder asset-slot",
    "icon": "icon glyph symbol pictogram artwork node-icon asset-icon illustration",
    "route": "edge link line route connector connection arrow flow flow-line",
    "paper": "bg background paper canvas",
    "accent": "rule accent accent-line",
}
STYLE_KEYS = {
    "label.font-family": "typography.font_family typography.family fonts.family font.family type.family font_family fontFamily font",
    "label.font-size": "typography.font_size typography.font_size_px typography.size typography.label_size type.label_px font.size font.size_px fonts.size_px typography.label_size_px font_size fontSize label_size label_font_size font_size_px label",
    "label.font-weight": "typography.weight font.weight font_weight fontWeight",
    "label.fill": "colors.ink colors.text colors.text_color palette.text palette.ink palette.label text_color font_color label_color ink text",
    "heading.font-size": "type.heading_px typography.title_size title_font_size heading_size title_size",
    "note.font-size": "type.note_px typography.note_size note_size",
    "note.fill": "colors.muted palette.muted note_color",
    "kicker.fill": "colors.teal accent",
    "frame.fill": "colors.pale colors.node_fill colors.node palette.node_fill palette.fill palette.node palette.surface node_fill node_fill_color nodeFill box_fill fill surface",
    "frame.stroke": "colors.line colors.node_stroke palette.node_stroke palette.stroke palette.outline palette.border colors.border stroke_color node_border_color node_stroke nodeStroke border_color box_stroke outline",
    "frame.stroke-width": "node_stroke_width node_stroke_width_px node_border_width node_border_width_px border_width border_width_px",
    "frame.rx": "radius radius_px corner_radius corner_radius_px border_radius node_radius node_rx",
    "route.stroke": "colors.teal colors.arrow colors.edge palette.arrow palette.connector palette.edge palette.line arrow_color connector_color edge_color line_color arrow_stroke line",
    "route.stroke-width": "arrow_width arrow_width_px edge_width edge_width_px connector_width connector_width_px arrow_stroke_width arrow_stroke_width_px",
    "paper.fill": "colors.paper colors.background palette.background background background_color paper",
}
PROPS = {
    "fill",
    "stroke",
    "font-size",
    "font-family",
    "font-weight",
    "stroke-width",
    "rx",
    "ry",
    "stroke-linecap",
    "stroke-linejoin",
    "stroke-dasharray",
    "letter-spacing",
    "font-style",
    "fill-opacity",
    "stroke-opacity",
}


def dotted(obj, path):
    for key in path.split("."):
        if not isinstance(obj, dict) or key not in obj:
            return None
        obj = obj[key]
    return obj


def style_leaf(raw, path):
    """Case and separators are presentation differences. Do not conflate different units."""

    def norm(k):
        return re.sub(r"[-_ ]", "", k.casefold())

    obj = raw
    for part in path.split("."):
        if not isinstance(obj, dict):
            return None
        matches = [v for k, v in obj.items() if norm(k) == norm(part)]
        if not matches:
            return None
        check(
            all(v == matches[0] for v in matches),
            "conflicting style spellings for " + path,
        )
        obj = matches[0]
    return obj


def style_paths(raw):
    for key, val in raw.items():
        if isinstance(val, dict):
            for suffix, item in style_paths(val):
                yield key + "." + suffix, item
        else:
            yield key, val


def plain_run(ix, e):
    for node in [e, *ix.ancestors(e)]:
        if tag(node) != "tspan":
            break
        if (
            prop(node, "baseline-shift") not in (None, "baseline", "0", "0px")
            or node.get("dy") not in (None, "0", "0px")
            or names(node).intersection({"sup", "sub", "superscript", "subscript"})
        ):
            return False
    return True


def read_style(raw, aliases=None, *, ledger=None):
    """Only scalar source leaves can set paint. Unknown keys remain in the profile for review."""
    hints = aliases or {}
    roles = {}
    entries = {}

    def put(role, propname, key, value, priority):
        if propname not in PROPS or type(value) not in (str, int, float):
            return
        if propname in ("font-size", "stroke-width", "rx", "ry") and not re.fullmatch(
            r"[\d.]+(?:px|pt|mm|cm|in)?", str(value)
        ):
            return
        entries.setdefault(role + "." + propname, {})[key] = (priority, value)

    def norm(key):
        return re.sub(r"[-_ ]", "", key.casefold())

    leaves = dict(style_paths(raw))
    for key, val in leaves.items():
        for field, candidates in STYLE_KEYS.items():
            if norm(key) in {norm(p) for p in candidates.split()}:
                put(*field.split("."), key, val, 2)
        if norm(key) in ("linewidth", "strokewidth", "strokewidthpx", "linewidthpx"):
            for role in ("route", "frame"):
                put(role, "stroke-width", key, val, 1)
        if norm(key) == "stroke":
            put("route", "stroke-width", key, val, 1)
    for prefix in ["", "styles", "roles"]:
        base = raw.get(prefix, {}) if prefix else raw
        if not isinstance(base, dict):
            continue
        for label, attrs in base.items():
            if not isinstance(attrs, dict):
                continue
            name = {
                "node": "frame",
                "box": "frame",
                "edge": "route",
                "line": "route",
                "arrow": "route",
                "connector": "route",
                "text": "label",
                "title": "heading",
                "background": "paper",
                "glyph": "icon",
                "arrowhead": "tip",
                "labels": "label",
                "nodes": "frame",
                "edges": "route",
                "nodeLabel": "label",
            }.get(label, label)
            if name not in set(ROLE) | {"tip"}:
                continue
            for k, v in attrs.items():
                key = re.sub(r"([a-z])([A-Z])", r"\1-\2", k).lower().replace("_", "-")
                key = {
                    "color": "stroke" if name == "route" else "fill",
                    "font-size-px": "font-size",
                    "size-px": "font-size",
                    "text-color": "fill",
                    "border-color": "stroke",
                    "stroke-color": "stroke",
                    "fill-color": "fill",
                    "line-width": "stroke-width",
                    "width": "stroke-width" if name == "route" else "width",
                    "width-px": "stroke-width" if name == "route" else "width",
                    "border-width": "stroke-width",
                    "border-width-px": "stroke-width",
                    "stroke-width-px": "stroke-width",
                    "corner-radius": "rx",
                    "corner-radius-px": "rx",
                    "radius": "rx",
                    "family": "font-family",
                    "size": "font-size",
                    "weight": "font-weight",
                }.get(key, key)
                if name == "frame" and re.sub("[-_]", "", k.lower()) == "textcolor":
                    put(
                        "label",
                        "fill",
                        ".".join(filter(None, [prefix, label, k])),
                        v,
                        3,
                    )
                elif name == "frame" and key in (
                    "font-size",
                    "font-family",
                    "font-weight",
                ):
                    put("label", key, ".".join(filter(None, [prefix, label, k])), v, 3)
                else:
                    put(name, key, ".".join(filter(None, [prefix, label, k])), v, 3)
    for dest, path in hints.items():
        role, propname = dest.split(".")
        check(
            role in set(ROLE) | {"tip"} and path in leaves and propname in PROPS,
            f"missing style leaf or property {dest} from {path}",
        )
        put(role, propname, path, leaves[path], 5)
        check(path in entries.get(dest, {}), f"incompatible style leaf {path}")
    used = set()
    for dest, options in entries.items():
        high = max(pr for pr, _ in options.values())
        candidates = [(k, v) for k, (pr, v) in options.items() if pr == high]
        chosen, value = candidates[0]
        check(
            all(v == value for _, v in candidates),
            f"conflicting {dest}: {candidates}. Resolve by explicit style_keys with task evidence.",
        )
        if dest in hints:
            check(
                all(
                    pr <= 1 or other == value or k == chosen
                    for k, (pr, other) in options.items()
                ),
                f"conflicting explicit sources for {dest}: {list(options)}",
            )
        role, key = dest.split(".")
        roles.setdefault(role, {})[key] = value
        used.update(options)
        if ledger is not None:
            ledger.setdefault("resolved", {})[dest] = {
                "source": chosen,
                "value": value,
                "other_inputs": [k for k in options if k != chosen],
            }
    if ledger is not None:
        ledger["unmapped"] = {
            k: v
            for k, v in leaves.items()
            if k not in used
            and not k.startswith(("states.", "preview."))
            and k not in {"size_space", "geometry_equivalence"}
            and not k.endswith(".shape")
        }
    for k in ["note", "heading", "kicker"]:
        if roles.get("label"):
            roles[k] = {**roles["label"], **roles.get(k, {})}
    if roles.get("note"):
        roles["legend"] = {
            **{k: v for k, v in roles["note"].items() if k.startswith("font-")},
            **roles.get("legend", {}),
        }
    if "rx" in roles.get("frame", {}):
        roles["frame"].setdefault("ry", roles["frame"]["rx"])
    edge = roles.get("route", {}).get("stroke")
    if edge:
        roles.setdefault("tip", {}).setdefault("fill", edge)
        roles.setdefault("accent", {}).setdefault("stroke", edge)
    return roles


def asset_fields(item):
    if not isinstance(item, dict):
        return item
    keys = {
        "stageid": "stage",
        "stagename": "stage",
        "objectid": "stage",
        "assetid": "asset_id",
        "assetpath": "asset_path",
        "figureid": "figure_id",
        "quantity": "count",
        "requiredcount": "count",
        "usagecount": "count",
        "数量": "count",
        "次数": "count",
        "阶段": "stage",
        "素材": "asset_id",
        "图号": "figure_id",
    }
    output = {}
    for k, v in item.items():
        name = keys.get(re.sub("[-_ ]", "", k.casefold()), k)
        check(output.setdefault(name, v) == v, f"conflicting asset declarations at {k}")
    return output


def art_map(raw):
    pairs, files = {}, {}

    def add(stage, val):
        val = asset_fields(val)
        if isinstance(val, dict):
            src = next(
                (
                    val[k]
                    for k in ["file", "path", "src", "svg", "filename", "asset_path"]
                    if k in val
                ),
                None,
            )
            name = next(
                (
                    val[k]
                    for k in ["asset_id", "asset", "icon", "id", "name"]
                    if k in val
                ),
                src,
            )
        else:
            name = val
            src = None
        check(
            isinstance(name, str) and name.strip(), f"ambiguous asset entry {stage!r}"
        )
        if name.lower().endswith((".svg", ".png", ".jpg", ".jpeg")):
            src = src or name
            name = Path(name).stem
        if src:
            check(files.setdefault(name, src) == src, f"conflicting asset files {name}")
        if stage is not None:
            check(
                isinstance(stage, str)
                and stage
                and pairs.setdefault(stage, name) == name,
                f"conflicting binding {stage}",
            )

    if not raw:
        return {}, {}
    if isinstance(raw, dict):
        assets = raw.get("assets", {})
        if isinstance(assets, dict):
            for k, v in assets.items():
                if isinstance(v, str):
                    files[k] = v
                elif isinstance(v, dict):
                    add(asset_fields(v).get("stage"), dict(v, asset_id=k))
        elif isinstance(assets, list):
            for item in assets:
                item = asset_fields(item)
                if isinstance(item, dict):
                    add(
                        item.get("stage", item.get("stage_id", item.get("label"))), item
                    )
        m = next(
            (
                raw[k]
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
                if k in raw
            ),
            None,
        )
        if m is None:
            m = {
                k: v
                for k, v in raw.items()
                if k
                not in {
                    "assets",
                    "version",
                    "description",
                    "metadata",
                    "counts",
                    "counts_by_figure",
                    "stage_counts",
                    "required_counts",
                    "asset_counts",
                    "labels",
                    "schema",
                }
            }
            if not m and not pairs and isinstance(assets, dict):
                m = assets
    else:
        m = raw
    if isinstance(m, dict):
        for k, v in m.items():
            add(k, v)
    elif isinstance(m, list):
        for item in m:
            item = asset_fields(item)
            key = next(
                (
                    item[k]
                    for k in ("stage", "stage_id", "object", "label", "stage_name")
                    if k in item
                ),
                None,
            )
            check(key is not None, "missing mapped stage")
            add(key, item)
    check(pairs, "no asset assignments could be read")
    return pairs, files


def term_rows(path, columns=None):
    if not path:
        return []

    def norm(s):
        return re.sub(r"[\s_\-]", "", s.casefold())

    with path.open(encoding="utf-8-sig", newline="") as f:
        head = f.readline()
        f.seek(0)
        rows = csv.DictReader(f, delimiter="\t" if "\t" in head else ",")
        cols = {norm(k): k for k in rows.fieldnames or ()}
        check(
            len(cols) == len(rows.fieldnames or ()),
            "ambiguous duplicate terminology headers",
        )

        def pick(kind, names):
            matches = {cols[norm(k)] for k in names.split() if norm(k) in cols}
            if columns and kind in columns:
                check(columns[kind] in cols.values(), f"unknown {kind} column")
                matches.add(columns[kind])
            check(len(matches) <= 1, f"conflicting columns for {kind}: {matches}")
            return next(iter(matches), None)

        keys = {
            "from": pick(
                "from",
                "old from source original raw variant old_term source_term alias before 原词 原术语 原文 原名称 旧名称 旧术语 原始术语",
            ),
            "to": pick(
                "to",
                "new to target canonical preferred standard new_term target_term replacement after standard_term 标准术语 规范词 规范术语 目标词 统一术语 新名称 标准名称 标准词 规范名称",
            ),
            "scope": pick(
                "scope",
                "scope role applies_to text_role target_role 作用域 适用范围 范围 角色 适用角色 对象类型",
            ),
            "figure": pick(
                "figure",
                "figure figure_id panel panel_id page page_id diagram_id 图号 图编号 适用图号 页码 图ID 限定图号",
            ),
        }
        check(keys["from"] and keys["to"], "unrecognized terminology columns")
        picked = [x for x in keys.values() if x]
        check(len(picked) == len(set(picked)), "one column assigned two glossary roles")
        ignored = {
            norm(k)
            for k in "notes note description comment comments memo 备注 说明".split()
        }
        extras = [
            k
            for k in cols.values()
            if k not in keys.values() and norm(k) not in ignored
        ]
        check(
            not extras,
            f"unresolved glossary columns {extras}. Map term_columns before editing",
        )
        items = []
        for row in rows:
            check(
                None not in row and None not in row.values(),
                "incomplete terminology row",
            )
            item = {k: (row[v].strip() if v else "") for k, v in keys.items()}
            check(item["from"] and item["to"], "empty terminology row")
            item["scope"] = {
                "节点": "label",
                "节点标签": "label",
                "节点名称": "label",
                "标签": "label",
                "标题": "heading",
                "title": "heading",
                "图例": "legend",
                "注释": "note",
                "全部": "*",
            }.get(item["scope"], item["scope"])
            if item["figure"].lower() in ("all", "全部", "所有"):
                item["figure"] = "*"
            for ident in re.split("[,，;；、|]", item["figure"]):
                check(
                    not item["figure"] or ident.strip(),
                    "empty figure in restricted list",
                )
                items.append(dict(item, figure=ident.strip()))
        return items


def translate(value, terms, role, figure, mode="exact"):
    allowed = {"", "*", "any", "all", "global", "text", role}
    if role == "label":
        allowed |= {"node", "stage", "node_label", "node-label", "labels"}
    pairs = {}
    for entry in terms:
        if entry["scope"].lower() not in allowed or str(
            entry["figure"]
        ).casefold() not in (
            "",
            "*",
            str(figure).casefold(),
        ):
            continue
        a, b = entry["from"], entry["to"]
        check(pairs.setdefault(a, b) == b, f"ambiguous source term {a}")
    if not pairs:
        return value
    if mode == "exact":
        t = value.strip()
        return value.replace(t, pairs[t], 1) if t in pairs else value
    check(mode in ("token", "literal"), "unsupported term mode")
    pat = "(?:" + "|".join(map(re.escape, sorted(pairs, key=len, reverse=True))) + ")"
    if mode == "token":
        pat = r"(?<!\w)" + pat + r"(?!\w)"
    return re.sub(pat, lambda m: pairs[m[0]], value)


def _use_reference(use):
    values = {
        use.get(k)
        for k in ("href", "{http://www.w3.org/1999/xlink}href")
        if k in use.attrib
    }
    check(len(values) == 1, "missing or conflicting local use references")
    ref = values.pop()
    check(ref.startswith("#") and len(ref) > 1, "use requires a local fragment")
    return ref[1:]


def _use_templates(root):
    """Measure the expanded dependency graph before cloning, including references inside art."""
    # Do not read previously rewritten visible nodes as templates. That would
    # make expansion and derived IDs depend on which sibling was visited first.
    snapshot = copy.deepcopy(root)
    ids = {}
    for o in snapshot.iter():
        if o.get("id"):
            check(o.get("id") not in ids, f"duplicate SVG id {o.get('id')}")
            ids[o.get("id")] = o
    memo = {}
    stack = set()

    def cost(e):
        if e in memo:
            return memo[e]
        check(e not in stack, "cyclic local use")
        check(len(stack) < 180, "excessive SVG nesting")
        stack.add(e)
        # The number of nodes alone does not bound repeated long path data.
        size = (
            len(e.text or "")
            + len(e.tail or "")
            + sum(len(k) + len(v) for k, v in e.attrib.items())
        )
        count, depth = 1, 0
        for child in e:
            n, d, b = cost(child)
            count += n
            depth = max(depth, d)
            size += b
        if tag(e) == "use":
            ref = _use_reference(e)
            check(ref in ids, f"unresolved local use #{ref}")
            target = ids[ref]
            check(
                tag(target)
                in {
                    "use",
                    "symbol",
                    "g",
                    "svg",
                    "a",
                    "path",
                    "polygon",
                    "polyline",
                    "rect",
                    "circle",
                    "ellipse",
                    "line",
                    "image",
                    "text",
                    "switch",
                },
                f"invalid local use target #{ref}",
            )
            n, d, b = cost(target)
            depth = max(depth, d + 1)
            count += n + 1  # additional translation wrapper
            size += b
        check(depth <= 12, "excessive local use depth")
        check(
            count <= 50000 and size <= 16000000,
            "too many referenced elements or excessive geometry",
        )
        stack.remove(e)
        memo[e] = count, depth, size
        return memo[e]

    cost(snapshot)
    return ids


def expand_instances(root):
    """Resolve semantic and nested uses without disturbing complete artwork slots."""
    if not any(tag(e) == "use" for e in root.iter()):
        return
    ix = Index(root)
    ids = _use_templates(root)
    used = set(ids) | {o.get("data-node") for o in ix.nodes if o.get("data-node")}
    sequence = 0

    def editable(index, e):
        return (
            tag(e) == "use"
            and not matches(e, "slot")
            and not matches(e, "icon")
            and not any(
                tag(a) in STRUCT
                or a.get("data-asset-id")
                or matches(a, "icon")
                or matches(a, "slot")
                for a in index.ancestors(e)
            )
        )

    def materialize(use, nested=False):
        nonlocal sequence
        target = ids[_use_reference(use)]
        if not (
            nested
            or matches(use, "node")
            or matches(use, "frame")
            or matches(use, "route")
            or use.get("data-from")
            or use.get("data-to")
            or any(
                tag(e) in {"text", "use"}
                or e.get("data-from")
                or e.get("data-to")
                or any(
                    matches(e, role)
                    for role in ("node", "slot", "route", "frame", "icon")
                )
                or any(e.get(k) for k in STAGE_ATTR)
                for e in target.iter()
            )
        ):
            return
        fragment = copy.deepcopy(target)
        fragment.tail = None
        # A symbol creates a real viewport. Retain clipping and aspect ratio
        # instead of approximating with a translate/scale operation.
        if tag(fragment) in ("svg", "symbol"):
            if tag(fragment) == "symbol":
                check(
                    not any(fragment.get(k) for k in ("refX", "refY")),
                    "resolve symbol reference point before expansion",
                )
                fragment.tag = element("svg").tag
            css = dict(declarations(fragment.get("style", "")))
            for key in ("width", "height"):
                raw = prop(use, key)
                if raw in (None, "auto"):
                    raw = prop(fragment, key)
                check(
                    raw and 0 < length(raw) < 1e6,
                    "semantic symbol needs explicit viewport dimensions",
                )
                fragment.set(key, raw)
                css.pop(key, None)
            fragment.attrib.pop("style", None)
            if css:
                fragment.set("style", ";".join(k + ":" + v for k, v in css.items()))
        # Recurse through a wrapper with no labels of its own, including
        # a use whose target is itself another use. Leave defs as templates.
        tree_index = Index(fragment)
        for child in tree_index.nodes:
            if editable(tree_index, child):
                materialize(child, nested=True)
        names = {o.get("id") for o in fragment.iter() if o.get("id")}
        logical = {}
        for obj in fragment.iter():
            name = obj.get("data-node")
            if name:
                logical[name] = logical.get(name, 0) + 1
        names.update(name for name, count in logical.items() if count > 1)
        # A source can already contain instance1-... . Allocate a disjoint
        # namespace instead of rejecting a valid source or aliasing two nodes.
        while True:
            sequence += 1
            prefix = f"instance{sequence}-"
            local = {name: prefix + name for name in names}
            if not used.intersection(local.values()):
                break
        used.update(local.values())
        for obj in fragment.iter():
            for k, v in list(obj.attrib.items()):
                if k == "id":
                    obj.set(k, local[v])
                elif k.rsplit("}", 1)[-1] == "href" and v.startswith("#"):
                    obj.set(k, "#" + local.get(v[1:], v[1:]))
                elif k in (
                    "data-from",
                    "data-to",
                    "data-node",
                    "data-label-id",
                    "aria-labelledby",
                    "aria-describedby",
                ):
                    obj.set(
                        k,
                        " ".join(
                            ("#" if n.startswith("#") else "")
                            + local.get(n.lstrip("#"), n.lstrip("#"))
                            for n in v.split()
                        ),
                    )
                elif "url" in v.lower():
                    obj.set(
                        k,
                        URL.sub(
                            lambda m: (
                                "url(#" + local[m[1][1:]] + ")"
                                if m[1][1:] in local
                                else m[0]
                            ),
                            v,
                        ),
                    )
        # The use transform is applied outside its x/y translation.
        x, y = [num(length(prop(use, k, "0"))) for k in ("x", "y")]
        wrapper = element(
            "g",
            {
                k: v
                for k, v in use.attrib.items()
                if k.rsplit("}", 1)[-1] not in ("href", "width", "height", "x", "y")
            },
        )
        style = [
            (k, v)
            for k, v in declarations(wrapper.attrib.pop("style", ""))
            if k not in {"x", "y", "width", "height"}
        ]
        if style:
            wrapper.set("style", ";".join(k + ":" + v for k, v in style))
        offset = element("g", {"transform": f"translate({x} {y})"})
        offset.append(fragment)
        use.tag = wrapper.tag
        use.attrib = dict(wrapper.attrib)
        use[:] = [offset]

    for e in ix.nodes:
        if editable(ix, e):
            materialize(e)
    safe_tree(root)


def tree(data):
    root = parse(data)
    compile_css(root)
    for obj in root.iter():
        explicit_transform(obj)
    expand_instances(root)
    return Index(root)


def names(el):
    return set((el.get("data-role", "") + " " + el.get("class", "")).lower().split())


def matches(el, role):
    return bool(names(el).intersection(ROLE.get(role, "").split()))


def declared(ix, el):
    chain = [el]
    for parent in ix.ancestors(el):
        if parent is ix.root:
            break
        chain.append(parent)
        if matches(parent, "node"):
            break
    stage = {e.get(k) for e in chain for k in STAGE_ATTR if e.get(k)}
    check(len(stage) < 2, f"conflicting source stages on {ix.key(el)}: {sorted(stage)}")
    return next(iter(stage), None)


def in_legend(ix, e):
    for obj in (e, *ix.ancestors(e)):
        if (
            matches(obj, "legend")
            or re.fullmatch(
                r"(legend|colorbar|colourbar)(?:[-_ ]?\d+|[-_ ].*)?",
                obj.get("id", ""),
                re.IGNORECASE,
            )
            or obj.get("aria-label", "").strip().lower()
            in {"legend", "color key", "图例"}
        ):
            return True
    return False


def role_of(ix, e):
    t = tag(e)
    if any(tag(x) == "marker" for x in ix.ancestors(e)):
        return (
            "tip"
            if t
            in {
                "path",
                "polygon",
                "polyline",
                "circle",
                "line",
                "rect",
                "ellipse",
                "use",
            }
            else None
        )
    if t in STRUCT or any(tag(x) in STRUCT for x in ix.ancestors(e)):
        return
    if in_legend(ix, e):
        return "legend" if t == "text" else "legend-art"
    if t == "text":
        return next(
            (k for k in ("note", "heading", "kicker", "label") if matches(e, k)),
            "label",
        )
    if (
        t
        in {"rect", "path", "circle", "ellipse", "g", "use", "image", "polygon", "svg"}
        and e is not ix.root
    ):
        if matches(e, "slot") or e.get("data-slot"):
            return "slot"
        if matches(e, "icon"):
            return "icon"
        if (matches(e, "frame") and t != "g") or (t != "g" and matches(e, "node")):
            return "frame"
    if t in {"path", "line"} and (matches(e, "accent") or e.get("id") == "rule"):
        return "accent"
    if t in {"path", "line", "polyline", "polygon"} and (
        any(
            matches(o, "route") or o.get("data-from") or o.get("data-to")
            for o in (e, *ix.ancestors(e))
            if o is not ix.root
        )
        or marker_refs(ix, e)
    ):
        return "route"
    if t == "rect":
        if (
            matches(e, "paper")
            or e.get("id") in ("paper", "bg", "background")
            or (e.get("width") == e.get("height") == "100%")
        ):
            return "paper"
        if any(matches(p, "node") for p in ix.ancestors(e)):
            return "frame"
    if t == "g" and (matches(e, "node") or matches(e, "frame")):
        return "node"


def layout(ix, guide):
    """Explicit selectors only fill gaps. Never replace an unambiguous source identity."""
    roles = {e: role_of(ix, e) for e in ix.nodes}
    for role, selector in guide.get("selectors", {}).items():
        for e in ix.select(selector):
            check(
                roles[e] in {None, role}
                or (roles[e] == "label" and role in ("note", "heading", "kicker")),
                f"selector conflicts with {ix.key(e)}",
            )
            roles[e] = role
    # Shapes inside a selected icon belong to the master, never to the frame inventory.
    for child in ix.nodes:
        if any(roles.get(parent) in {"icon", "slot"} for parent in ix.ancestors(child)):
            roles[child] = None
    # Flat editable drawings often have no group IDs. Use the anchor inside a
    # containing frame, never element order, and leave ambiguous artwork untouched.
    for obj in ix.nodes:
        if (
            roles[obj] is not None
            or tag(obj) not in {"rect", "circle", "ellipse"}
            or any(
                tag(p) in STRUCT or roles[p] in {"slot", "icon"}
                for p in ix.ancestors(obj)
            )
        ):
            continue
        try:
            x, y, w, h = bounds(obj, ix)
            vx, vy, vw, vh = viewbox(ix.root)
        except (ValueError, TypeError):
            continue
        if (
            abs(w - vw) < 1e-5
            and abs(h - vh) < 1e-5
            and abs(x - vx) < 1e-5
            and abs(y - vy) < 1e-5
        ):
            roles[obj] = "paper"
            continue
        if frame_label(ix, roles, obj):
            roles[obj] = "frame"
    linked = {
        ref[0]
        for e, k in roles.items()
        if k == "frame" and (ref := frame_label(ix, roles, e))
    }
    linked.update(
        "#" + e.get("data-label-id", "").lstrip("#")
        for e in ix.nodes
        if e.get("data-label-id")
    )
    for e, k in list(roles.items()):
        if (
            k == "label"
            and not matches(e, "label")
            and not e.get("data-node")
            and ix.key(e) not in linked
            and not any(roles[x] == "node" for x in ix.ancestors(e))
        ):
            roles[e] = "note"
    return roles


def frame_label(ix, roles, e):
    group = next((a for a in ix.ancestors(e) if roles.get(a) == "node"), None)
    signals = []
    if group is not None:
        ls = [
            l
            for l in group.iter()
            if roles[l] == "label"
            and next((anc for anc in ix.ancestors(l) if roles.get(anc) == "node"), None)
            is group
        ]
        if len(ls) == 1:
            signals.append(ls[0])
    own = e.get("data-node")
    if own:
        linked = [
            l for l in ix.nodes if roles[l] == "label" and l.get("data-node") == own
        ]
        if len(linked) == 1:
            signals.append(linked[0])
    for obj in (e, group):
        if obj is None:
            continue
        for key in ("data-label-id", "aria-labelledby"):
            if not obj.get(key):
                continue
            refs = [ix.by_id(s.lstrip("#")) for s in obj.get(key).split()]
            labels = [o for o in refs if roles.get(o) == "label"]
            if key == "data-label-id" or labels:
                check(len(labels) == 1, f"ambiguous frame label for {ix.key(e)}")
                signals.extend(labels)
    if signals:
        check(len(set(signals)) == 1, f"conflicting frame labels for {ix.key(e)}")
        return ix.key(signals[0]), textof(signals[0])
    try:
        x, y, w, h = bounds(e, ix)
    except (ValueError, TypeError):
        return
    linked = []
    for l in ix.up.get(e, []):
        if roles[l] != "label" or l.get("transform") != e.get("transform"):
            continue
        try:
            if x <= length(l.get("x")) <= x + w and y <= length(l.get("y")) <= y + h:
                linked.append(l)
        except (ValueError, TypeError):
            continue
    if len(linked) == 1:
        return ix.key(linked[0]), textof(linked[0])


def native_map(ix, roles, terms, ident, guide, occurrences=None):
    observed = {}
    for e, kind in roles.items():
        if kind != "frame":
            continue
        link = frame_label(ix, roles, e)
        name = declared(ix, e)
        if not (link or name):
            continue
        stage = (
            name
            or translate(
                link[1], terms, "label", str(ident), guide.get("term_mode", "exact")
            ).strip()
        )
        record = {"shape": tag(e), "role": "frame"}
        if occurrences is not None:
            occurrences.append(
                {
                    "figure": ident,
                    "target": ix.key(e),
                    "stage": stage,
                    "source_label": link[1] if link else None,
                    "label_ref": link[0] if link else None,
                    "coded": coded(ix, e),
                    "encoding": encoding(ix, e),
                    **record,
                }
            )
        check(
            observed.setdefault(stage, record) == record,
            f"{stage}: inconsistent frame type",
        )
    return observed


def flow(ix):
    for key in ("data-flow", "data-orientation", "data-direction"):
        if ix.root.get(key):
            return ix.root.get(key)
    return None


def confirm_label(label, stage, bindings, focus):
    """Only an exact normalized full name can independently contradict a chosen asset."""
    if not label or not stage or stage not in bindings:
        return

    def comparable(value):
        return re.sub(
            r"[\s_-]+", "", unicodedata.normalize("NFKC", str(value)).casefold()
        )

    name = comparable(label)
    if not name:
        return
    matches_by_id = {
        asset
        for key, asset in bindings.items()
        if " [" not in str(key) and name in (comparable(key), comparable(asset))
    }
    check(
        not matches_by_id or bindings[stage] in matches_by_id,
        f"{focus}: visible label {label!r} conflicts with source binding {stage!r} to {bindings[stage]!r}. Resolve the original mapping.",
    )


def identify(ix, roles, terms, fig_id, guide, bindings):
    """Bind an instance to a declared stage or the label in its own group or linked by id."""
    out = []
    labels = {
        e: translate(
            textof(e), terms, r, fig_id, guide.get("term_mode", "exact")
        ).strip()
        for e, r in roles.items()
        if r == "label"
    }
    for e, kind in roles.items():
        ref = e.get("data-label-id", e.get("aria-labelledby", "")).lstrip("#")
        if (
            ref
            and kind is None
            and tag(e)
            in {"g", "image", "path", "rect", "circle", "ellipse", "use", "polygon"}
            and not any(
                roles.get(a) in {"icon", "slot", "legend-art"} or tag(a) in STRUCT
                for a in ix.ancestors(e)
            )
        ):
            refs = [lab for lab in labels if lab.get("id") in ref.split()]
            for lab in refs:
                name = guide.get("labels", {}).get(labels[lab], labels[lab])
                check(
                    not any(name == s or s.startswith(name + " [") for s in bindings),
                    f"{fig_id} {ix.key(e)} references known artwork {name}. Check this link and declare the role.",
                )
        if kind not in ("icon", "slot"):
            continue
        if any(roles.get(a) in ("slot", "icon") for a in ix.ancestors(e)):
            continue
        info = guide.get("instances", {}).get(fig_id, {}).get(ix.key(e), {})
        group = next((a for a in ix.ancestors(e) if roles.get(a) == "node"), None)
        attached = [v for v in labels if group is not None and v in group.iter()]
        signals = []
        if len(attached) == 1:
            signals.append(attached[0])
        if e.get("data-node"):
            own = [v for v in labels if v.get("data-node") == e.get("data-node")]
            check(len(own) <= 1, f"{fig_id} {ix.key(e)} ambiguous node label")
            signals.extend(own)
        for ref in (
            e.get("data-label-id"),
            e.get("aria-labelledby"),
            info.get("label_id"),
        ):
            if not ref:
                continue
            refs = [ix.by_id(s.lstrip("#")) for s in ref.split()]
            selected = [v for v in refs if v in labels]
            check(len(selected) == 1, f"{fig_id} {ix.key(e)} ambiguous label reference")
            signals.append(selected[0])
        if signals:
            check(
                len(set(signals)) == 1 and (not attached or signals[0] in attached),
                f"{fig_id} {ix.key(e)}: label reference conflicts with enclosing node or linked text",
            )
            attached = [signals[0]]
        label = labels[attached[0]] if len(attached) == 1 else None
        stage = declared(ix, e)
        by_label = guide.get("labels", {}).get(label)
        if label in bindings:
            check(
                by_label is None or by_label == label,
                f"known mapping conflicts with {label}",
            )
            by_label = label
        declared_key = info.get("stage")
        candidates = {k for k in (stage, by_label, declared_key) if k is not None}
        check(
            len(candidates) <= 1,
            f"{fig_id} {ix.key(e)}: source stage disagreement {sorted(candidates)}",
        )
        stage = next(iter(candidates), label)
        check(
            stage or kind != "slot",
            f"{fig_id} {ix.key(e)}: link this slot to a unique source label or stage",
        )
        if not stage:
            continue
        confirm_label(label, stage, bindings, f"{fig_id} {ix.key(e)}")

        if kind == "icon" and (
            coded(ix, e) or any(any(d.get(k) for k in SCIENTIFIC) for d in e.iter())
        ):
            # Each semantic state has its own approved master. Do not recolor states.
            attrs = {
                k: node.get(k)
                for node in [*reversed(list(ix.ancestors(e))), e]
                for k in SCIENTIFIC
                if node.get(k)
            }
            # Indicator lights inside a group can encode different states of the same object.
            # Capture their scientific keys and protected paint independently of IDs.
            for index, child in enumerate(e.iter()):
                if child is e or not any(child.get(k) for k in SCIENTIFIC):
                    continue
                for k in SCIENTIFIC:
                    if child.get(k):
                        attrs[f"part{index}.{k}"] = child.get(k)
                for k in (
                    "fill",
                    "stroke",
                    "color",
                    "stroke-dasharray",
                    "fill-opacity",
                    "stroke-opacity",
                ):
                    value = next(
                        (
                            prop(o, k)
                            for o in (child, *ix.ancestors(child))
                            if prop(o, k) is not None
                        ),
                        None,
                    )
                    if value is not None:
                        attrs[f"part{index}.{k}"] = value
            if coded(ix, e):
                attrs.update(encoding(ix, e)["paint"])
                # A protected group can grant its state semantics to every descendant.
                for index, child in enumerate(e.iter()):
                    if index and tag(child) in {
                        "path",
                        "rect",
                        "circle",
                        "ellipse",
                        "line",
                        "polygon",
                        "polyline",
                    }:
                        for k, v in encoding(ix, child)["paint"].items():
                            attrs[f"part{index}.{k}"] = v
            variant = (
                str(stage)
                + " ["
                + ", ".join(f"{k}={v}" for k, v in sorted(attrs.items()))
                + "]"
            )
            if stage in bindings and variant not in bindings:
                raise ValueError(
                    f"{stage} has scientific state paint. Resolve the state-specific supplied artwork explicitly."
                )
            stage = variant
        out.append((e, stage, label, info))
    return out


SCIENTIFIC = (
    "data-state",
    "data-condition",
    "data-category",
    "data-series",
    "data-value",
    "data-preserve-color",
    "data-color-role",
)


def coded(ix, e):
    return any(any(obj.get(k) for k in SCIENTIFIC) for obj in [e, *ix.ancestors(e)])


def encoding(ix, element, linked_state=None, context=None):
    """Record effective, inherited science paint in a portable form."""
    chain = [element, *ix.ancestors(element)]
    state = {
        key: next(o.get(key) for o in chain if o.get(key))
        for key in SCIENTIFIC
        if any(o.get(key) for o in chain)
    }
    for k, v in (linked_state or {}).items():
        check(
            state.setdefault(k, v) == v,
            f"{ix.key(element)} conflicts with referenced state",
        )
    if not state:
        return None
    return {"state": state, "paint": paint_values(ix, element, context)}


def paint_values(ix, element, context=None):
    chain = [element, *ix.ancestors(element)]
    defaults = {
        "color": "#000000",
        "fill": "#000000",
        "stroke": "none",
        "fill-opacity": "1",
        "stroke-opacity": "1",
        "stroke-dasharray": "none",
    }
    paint = {}
    for key, fallback in defaults.items():
        value = next(
            (
                str(prop(o, key)).strip()
                for o in chain
                if prop(o, key) is not None
                and str(prop(o, key)).strip().lower() not in {"inherit", "unset"}
            ),
            fallback,
        )
        if value in {"context-fill", "context-stroke"}:
            check(context, "missing referenced paint context")
            value = context[value[8:]]
        if key in {"fill", "stroke"} and value.lower() == "currentcolor":
            value = paint["color"]
        if key in ("fill", "stroke", "color") and value.lower() != "none":
            from PIL import ImageColor

            try:
                rgba = ImageColor.getrgb(value)
            except ValueError as exc:
                raise ValueError(
                    f"check scientific paint {value} for {ix.key(element)}"
                ) from exc
            value = "#" + "".join(f"{v:02x}" for v in rgba)
        if key.endswith("-opacity"):
            value = format(
                float(value.rstrip("%")) / (100 if value.endswith("%") else 1), ".9g"
            )
        paint[key] = value
    return paint


def scientific_palette(instances):
    """A named state and stage have one stable colour exception to role styles."""
    rules = []
    for instance in instances:
        enc = instance["encoding"]
        check(bool(enc) == instance["coded"], "ambiguous protected frame")
        if not enc:
            continue
        key = {k: instance[k] for k in ("role", "stage")}
        key["state"] = enc["state"]
        matches = [r for r in rules if all(r[k] == value for k, value in key.items())]
        if matches:
            check(
                matches[0]["paint"] == enc["paint"],
                f"conflicting protected paint for {instance['stage']}, {key['state']}",
            )
        else:
            rules.append({**key, "paint": enc["paint"]})
    return {"priority": "preserve-source-before-role-style", "rules": rules}


def _state_colors(rule):
    """Read a complete role-scoped declaration. Partial tables grant no overrides."""
    from PIL import ImageColor

    if not isinstance(rule, dict):
        return None
    colors = {}
    for role, required in (
        ("frame", {"fill", "stroke"}),
        ("route", {"stroke"}),
        ("tip", {"fill"}),
    ):
        values = rule.get(role)
        if not isinstance(values, dict) or not required <= values.keys():
            return None
        # Refuse unimplemented authorizations such as arbitrary gradients
        # or independent opacity changes. Match the full paint below.
        if not values.keys() <= {"fill", "stroke", "color"}:
            return None
        colors[role] = {}
        for key, value in values.items():
            if not isinstance(value, str) or not value.strip():
                return None
            if value.lower() == "none" and key not in required:
                colors[role][key] = "none"
            else:
                colors[role][key] = "#" + bytes(ImageColor.getrgb(value)).hex()
    return colors


def authorized_frame_transition(profile, stage, enc):
    """Cross-stage reuse needs a global declaration and primary evidence at both ends."""
    states = profile.get("style", {}).get("states")
    target = enc["state"].get("data-state")
    if (
        profile.get("schema") != "series-profile/4"
        or not target
        or not isinstance(states, dict)
        or target not in states
    ):
        return False

    def context(state):
        return {k: v for k, v in state.items() if k != "data-state"}

    baseline = [
        n["encoding"]["state"]
        for n in profile["native_instances"]
        if n["stage"] == stage
        and n["coded"]
        and context(n["encoding"]["state"]) == context(enc["state"])
    ]
    # Do not infer a global meaning from a coincident colour, authorize a new
    # scientific dimension or override an existing stage-specific convention.
    if not baseline or any(s.get("data-state") in (None, target) for s in baseline):
        return False
    seen_target = False
    for name in {target, *(s["data-state"] for s in baseline)}:
        rule = states.get(name)
        colors = _state_colors(rule)
        if not colors:
            return False
        has_frame = has_link = False
        for chart in profile.get("graphs", []):
            owners = set()
            tips = []
            for row in chart["paint_instances"]:
                role = row["role"]
                data = row["encoding"]
                if role not in colors or data["state"].get("data-state") != name:
                    continue
                if any(data["paint"].get(k) != v for k, v in colors[role].items()):
                    return False
                if role == "frame":
                    if name == target and data == enc:
                        seen_target = True
                    if name == target or (
                        row["stage"] == stage and data["state"] in baseline
                    ):
                        has_frame = True
                elif role == "route":
                    owners.add(row["target"])
                elif role == "tip":
                    tips.append(row["owner"])
            if any(t in owners for t in tips):
                has_link = True
        if not has_frame or not has_link:
            return False
    return seen_target


def check_scientific_palette(profile, fresh):
    existing = profile["protected_paint"]["rules"]
    ordinary = {n["stage"] for n in profile["native_instances"] if not n["coded"]}
    for n in fresh:
        related = [
            r for r in existing if r["stage"] == n["stage"] and r["role"] == n["role"]
        ]
        enc = n["encoding"]
        if related and not enc:
            check(n["stage"] in ordinary, f"missing state for {n['stage']}")
        if enc and (
            related
            or (
                profile.get("schema") == "series-profile/4"
                and profile.get("style", {}).get("states")
                and "data-state" in enc["state"]
            )
        ):
            same = [r for r in related if r["state"] == enc["state"]]
            check(
                (len(same) == 1 and same[0]["paint"] == enc["paint"])
                or (not same and authorized_frame_transition(profile, n["stage"], enc)),
                f"unknown state or changed scientific paint for {n['stage']}. Confirm the new source.",
            )
    scientific_palette(fresh)


def label_backing(ix, e, attrs):
    if "stroke" in attrs or not any(
        any(o.get(k) for k in SCIENTIFIC) for o in ix.nodes
    ):
        return
    from PIL import ImageColor
    from sight import luminance

    roles = layout(ix, {})
    for rect, role in roles.items():
        if role != "frame" or not coded(ix, rect):
            continue
        linked = frame_label(ix, roles, rect)
        if not linked or linked[0] != ix.key(e):
            continue
        try:
            a = luminance(ImageColor.getrgb(prop(rect, "fill", "white"))[:3])
            b = luminance(
                ImageColor.getrgb(attrs.get("fill", prop(e, "fill", "black")))[:3]
            )
        except ValueError:
            continue
        if (max(a, b) + 0.05) / (min(a, b) + 0.05) < 3.0:
            attrs.update(
                {
                    "paint-order": "stroke fill",
                    "stroke": "#ffffff" if b < 0.18 else "#000000",
                    "stroke-width": 2,
                    "stroke-linejoin": "round",
                }
            )


def marker_refs(ix, element):
    """Resolve inherited marker shorthand and per-position references."""
    result = {}
    for pos in ("start", "mid", "end"):
        key = "marker-" + pos
        for owner in (element, *ix.ancestors(element)):
            ref = prop(owner, key, prop(owner, "marker"))
            if not ref or ref in ("inherit", "unset"):
                continue
            if ref not in ("none", "initial"):
                m = URL.fullmatch(ref.strip())
                check(
                    m and m[1].startswith("#"), f"inspect {key} for {ix.key(element)}"
                )
                result[pos] = m[1][1:]
            break
    return result


def protected_tip(ix, e):
    """A marker is a referenced element, not a descendant of the scientific path."""
    marker = next((o for o in ix.ancestors(e) if tag(o) == "marker"), None)
    if marker is None or not marker.get("id"):
        return False
    if not hasattr(ix, "protected_markers"):
        protected = set()
        for owner in ix.nodes:
            if tag(owner) not in ("path", "polyline", "line", "polygon") or not coded(
                ix, owner
            ):
                continue
            protected.update(marker_refs(ix, owner).values())
        ix.protected_markers = protected
    return marker.get("id") in ix.protected_markers


def state_overrides(ix, layout_roles, profile, chart):
    """Grant only ordinary text fill and swatch width, after checking source colour evidence."""
    states = profile.get("style", {}).get("states")
    if not chart or not isinstance(states, dict) or not states:
        return {}
    declarations = {k: _state_colors(v) for k, v in states.items()}
    if not all(declarations.values()):
        return {}
    from PIL import ImageColor

    result = {}
    styles = profile["roles"]
    lookup = {ix.key(e): e for e in ix.nodes}
    observed = set()
    for row in chart["paint_instances"]:
        el = lookup[row["target"]]
        role = row["role"]
        swatch = role == "legend-art" and matches(el, "frame")
        if swatch:
            role = "frame"
        if role not in ("frame", "route", "tip"):
            continue
        enc = row["encoding"]
        name = enc["state"].get("data-state")
        if not name:
            if not swatch:
                continue
            candidates = [
                k
                for k, v in declarations.items()
                if all(
                    enc["paint"].get(channel) == color
                    for channel, color in v[role].items()
                )
            ]
            check(len(candidates) == 1, f"{ix.key(el)}: ambiguous legend frame state")
            name = candidates[0]
        check(name in declarations, f"{ix.key(el)}: undeclared {role} state {name}")
        check(
            all(enc["paint"].get(k) == v for k, v in declarations[name][role].items()),
            f"{ix.key(el)}: {role} conflicts with declared state {name}",
        )
        observed.add(name)
        if swatch and "stroke-width" in styles.get("frame", {}):
            width = styles["frame"]["stroke-width"]
            other = styles.get("legend-art", {}).get("stroke-width")
            check(
                other is None or length(other) == length(width),
                f"{ix.key(el)}: conflicting legend frame widths",
            )
            result[el] = {"stroke-width": width}
    if not observed:
        return result

    for e, role in layout_roles.items():
        if tag(e) != "text" or role not in {"label", "legend"}:
            continue
        # Never recolour a run or a text node that itself carries scientific
        # semantics. A state on an ancestor is more narrowly scoped by states.
        if any(e.get(k) for k in SCIENTIFIC):
            continue
        chain = list(ix.ancestors(e))
        if any(a.get(k) for a in chain for k in SCIENTIFIC if k != "data-state"):
            continue
        scope = {a.get("data-state") for a in chain if a.get("data-state")}
        if role == "legend":
            if not matches(e, "note"):
                continue
            target = "note"
        else:
            if not scope:
                continue
            target = "label"
        check(
            len(scope) <= 1 and scope <= observed,
            f"{ix.key(e)}: conflicting or unverified inherited state",
        )
        applicable = scope or observed
        if any(any(k in states[n] for k in ("text", target, role)) for n in applicable):
            continue
        fill = styles.get(target, {}).get("fill")
        if fill is None:
            continue
        wanted = ImageColor.getrgb(fill)
        explicit = styles.get(role, {}).get("fill")
        check(
            explicit is None or ImageColor.getrgb(explicit) == wanted,
            f"{ix.key(e)}: conflicting colours for {role} and {target}",
        )
        result[e] = {"fill": fill}
        for span in e.iter():
            if tag(span) != "tspan":
                continue
            lineage = []
            for ancestor in (span, *ix.ancestors(span)):
                if ancestor is e:
                    break
                lineage.append(ancestor)
            protected = [a for a in lineage if any(a.get(k) for k in SCIENTIFIC)]
            if not protected:
                result[span] = {"fill": fill}
            elif not any(
                prop(a, "fill") not in (None, "inherit", "unset")
                for a in lineage[: lineage.index(protected[-1]) + 1]
            ):
                # A marked run inheriting its ink must not silently change
                # when its parent adopts ordinary label colour.
                check(
                    paint_values(ix, span)["fill"] == "#" + bytes(wanted).hex(),
                    f"{ix.key(span)}: inherited scientific text colour conflict",
                )
    return result


def style_for(ix, e, role, roles, overrides=None):
    attrs = dict(roles.get(role, {}))
    # A state or condition may be encoded in paint. Style only unprotected properties.
    if (
        coded(ix, e)
        or role in {"legend", "legend-art"}
        or (role == "tip" and protected_tip(ix, e))
    ):
        for k in (
            "fill",
            "stroke",
            "color",
            "fill-opacity",
            "stroke-opacity",
            "stroke-dasharray",
        ):
            attrs.pop(k, None)
    if overrides and e in overrides and tag(e) != "tspan":
        attrs.update(overrides[e])
    if role == "label" and (not coded(ix, e) or (overrides and e in overrides)):
        label_backing(ix, e, attrs)
    if tag(e) != "rect":
        attrs.pop("rx", None)
        attrs.pop("ry", None)
    if role == "tip" and prop(e, "fill") == "none" and attrs.get("fill"):
        attrs["stroke"] = attrs.pop("fill")
    return attrs


def input_file(root, name, required=False):
    matches = [f for f in Path(root).rglob(name) if f.is_file()]
    check(len(matches) <= 1, f"ambiguous input {name}")
    if matches:
        return under(root, matches[0].relative_to(root).as_posix())
    check(not required, f"missing {name}")
    return None


def original_guard(plan, root, art, raw, figures):
    """Reject conflicts even in low-level manual placement or replay paths."""
    mp = input_file(root, "assets_map.json") if (root / "case.json").is_file() else None
    if mp:
        pairs, declared_paths = art_map(read_json(mp))
        for stage, a in pairs.items():
            check(
                plan.get("bindings", {}).get(stage) == a
                or not any(
                    u["stage"] == stage for f in figures for u in f["placements"]
                ),
                f"asset binding differs from original mapping for {stage}",
            )
            if a in plan.get("assets", {}):
                path = declared_paths.get(a, a + ".svg")
                same = (
                    under(mp.parent, path)
                    if (mp.parent / path).is_file()
                    else under(root, path)
                )
                check(
                    same.read_bytes() == under(root, raw[a]["src"]).read_bytes()
                    and raw[a].get("origin", "provided") == "provided",
                    f"wrong source artwork for {a}",
                )
    case = (root / "case.json").is_file()
    term = input_file(root, "terms.csv") if case else None
    rows = term_rows(term) if term else []
    if term and plan.get("terms", {}).get("file"):
        supplement = under(root, plan["terms"]["file"])
        if supplement != term:
            rows = rows + term_rows(supplement)
    st = input_file(root, "style.json") if case else None
    styles = read_style(read_json(st)) if st else {}
    for f in figures:
        ix = tree(under(root, f["src"]))
        direction = flow(ix)
        if direction and f.get("declared_orientation"):
            check(
                direction.lower() == str(f["declared_orientation"]).lower(),
                f"{f['id']} direction differs from source {direction}",
            )
        if rows:
            wanted = [
                translate(
                    textof(e),
                    rows,
                    role_of(ix, e),
                    f["id"],
                    plan.get("terms", {}).get("mode", "exact"),
                )
                for e in ix.select("text")
            ]
            check(
                wanted == f["labels"],
                f"{f['id']} required terminology missing or out of scope",
            )
        for x in f["placements"]:
            (e,) = ix.select(x["target"], 1)
            name = declared(ix, e)
            if name:
                check(
                    name == x["stage"]
                    or (
                        not mp
                        and not e.get("data-stage")
                        and e.get("data-meaning")
                        and name.casefold() == x["asset"].casefold()
                    ),
                    f"{f['id']} {x['target']}: wrong stage, expected {name}",
                )
        for change in f["applied"]:
            role = change.get("role")
            for k, v in styles.get(role, {}).items():
                if (
                    k in change["set"]
                    and k in ("font-family", "font-size")
                    and role in ("heading", "label")
                ):
                    check(
                        str(v) == str(change["set"][k]),
                        f"{role} differs from style source: {k} expected {v}",
                    )
    model = plan.get("model_use")
    if model:
        check(isinstance(model, dict), "model_use must be an evidence object")
        for key, val in model.items():
            if isinstance(val, str) and val.lower().endswith(
                (".png", ".jpg", ".webp", ".jpeg", ".svg")
            ):
                check(under(art, val).is_file(), f"missing model evidence {key}")
        if (
            model.get("status") in ("success", "used", "generated", "completed")
            or model.get("success") is True
        ):
            check(
                any(
                    o.get("origin") == "generated"
                    for o in plan.get("assets", {}).values()
                ),
                "model success requires verifiable adopted artwork",
            )
