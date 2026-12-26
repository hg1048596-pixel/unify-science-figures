"""Bind manuscript constraints before painting. Never alter a file in /input."""

import re
from pathlib import Path
from collections import defaultdict
from svgkit import check, digest, read_json, tag, textof, under
from originals import (
    tree,
    layout,
    coded,
    encoding,
    paint_values,
    term_rows,
    read_style,
    art_map,
    identify,
)
from sources import resource
from relations import _legend_label


def task(root):
    f = Path(root) / "task.md"
    return f.read_text(encoding="utf-8-sig") if f.is_file() else ""


def model_policy(case, body, guide):
    text = re.sub(r"\s+", " ", body.casefold())
    text = re.sub(
        r"(?:不得|禁止|不能|不要)(?:以|用|使用|采用)(?:任何)?(?:生图模型|图像模型|模型|生成)(?:输出|结果|草稿|生成物|产物|试稿|生成的素材)(?:替换|覆盖|取代)",
        "",
        text,
    )
    neg = r"(?:(?:不要求|不必|无需|无须|不需要|禁止|不得|不允许|不使用|不要|不用)(?:再|新|使用|调用|任何|外部|额外|进行|的|真实|实际|新的|第三方|生成式|\s)*(?:生图|图像模型|图像生成|生成图像|图片生成|绘图模型|模型))"
    forbidden = bool(
        re.search(neg.replace("不要求|不必|无需|无须|不需要|", ""), text)
        or re.search(
            r"(?:do not|never|must not) (?:use|call|invoke) (?:an? |the )?(?:image|generat)",
            text,
        )
    )
    positive = re.sub(neg, "", text)
    wants = bool(
        case.get("requires_image_generation")
        or case.get("generated_icon")
        or re.search(
            r"(?:须|要求|需|实际|请|务必|调用|使用|应当|应)[^。\n，；]{0,22}(?:生图|图像模型|图像生成|绘图模型|生成模型|图片模型|生成式图像|文生图)|(?:must|required to|please)\s+(?:actually )?(?:call|use|invoke|generate)[^.]{0,45}(?:image|generat)",
            positive,
        )
    )
    reference = bool(
        re.search(
            r"(?:参考试稿|仅作参考|仅供参考|只作参考|只供参考|只用于参考|reference.only|reference draft)",
            text,
        )
    )
    adopted = bool(
        case.get("generated_icon")
        or re.search(
            r"(?:须|必须|要求).{0,12}(?:嵌入|实际使用|采用).{0,8}(?:生成的|生成物|生图结果)",
            text,
        )
    )
    requested = guide.get("model_policy")
    check(
        requested in (None, "adopt", "reference", "required", "forbidden", "optional"),
        "unknown model policy",
    )
    if forbidden or requested == "forbidden":
        check(
            not wants and not adopted and requested in (None, "forbidden"),
            "model use conflicts with prohibition",
        )
        return "forbidden"
    check(
        not (adopted and reference),
        "conflicting reference-only and adoption instructions",
    )
    if adopted:
        return "adopt"
    if reference and (wants or requested == "reference"):
        return "reference"
    if requested and requested != "optional":
        return requested
    return "required" if wants else "optional"


def model_records(case, guide, art, *, draft=False):
    policy = guide.get("_model", "optional")
    refs = []
    consumed = set()
    generated = guide.get("generated", {})
    for file in guide.get("references", []):
        check(art, "reference proof needs --art")
        event = read_json(under(art, file))
        keys = ("event_id", "file", "tool", "sha256", "prompt", "reason")
        check(
            event.get("status") == "generated"
            and all(isinstance(event.get(k), str) and event[k].strip() for k in keys),
            "incomplete reference receipt",
        )
        entry = {k: event[k] for k in keys}
        check(entry["event_id"] not in consumed, "duplicate reference receipt")
        consumed.add(entry["event_id"])
        blob = under(art, entry["file"]).read_bytes()
        check(digest(blob) == event["sha256"], "wrong reference digest")
        from PIL import Image
        from io import BytesIO

        with Image.open(BytesIO(blob)) as image:
            image.verify()
        refs.append(dict(entry, adopted=False))
    for stage, file in generated.items():
        check(art, "missing artwork directory")
        event = read_json(under(art, file))
        check(
            event.get("event_id") not in consumed
            and all(event.get("sha256") != r["sha256"] for r in refs),
            "reference-only is not adoption",
        )
    check(policy != "forbidden" or not (refs or generated), "case prohibits generation")
    if not draft:
        if policy == "reference":
            check(
                refs and not generated,
                "reference event required. Preserve all originals",
            )
        if policy == "adopt":
            check(generated, "missing required generated master")
        if policy == "required":
            check(refs or generated, "required generation missing")
        spec = case.get("generated_icon")
        if isinstance(spec, dict) and spec.get("stage"):
            check(spec["stage"] in generated, "wrong generated stage")
    return refs


def authorizations(rows, case, guide, body):
    ids = {str(x["id"]).casefold(): str(x["id"]) for x in rows}
    check(len(ids) == len(rows), "ambiguous figure IDs differing only by case")

    def resolve(s):
        k = str(s).casefold()
        check(k in ids, f"unknown master panel {s}")
        return ids[k]

    declared = [
        resolve(case[k])
        for k in (
            "reference_figure",
            "master_panel",
            "reference_panel",
            "master_figure",
            "approved_panel",
        )
        if isinstance(case.get(k), (str, int)) and not isinstance(case[k], bool)
    ]
    locked = set(
        str(i) for i in guide.get("locked_panels", case.get("locked_panels", []))
    )
    for s in ids:
        key = r"(?<![a-zA-Z0-9_])" + re.escape(s) + r"(?![a-zA-Z0-9_])"
        if any(
            re.search(p, body, re.I)
            for p in (
                key
                + r"\s*(?:页|图)?(?:中|上)?(?:的)?(?:每个|各个|各|全部|所有|原有)?(?:图标|图形|素材|对象|母版)?\s*(?:是|作为|为|用作|充当|被指定为)(?:唯一|已确认|核准|指定|标准|参考|图标|的|图形|原始|\s)*(?:母版|基准|来源|参考图|样板)",
                r"(?:必须采用|取自|来自|选取|使用|以|沿用|采用|提取自|参考图为|母版(?:来源)?为|母版来自)\s*(?:图|第)?\s*"
                + key
                + r"\s*(?:页|图)?(?:中|上)?的[^，。；\n]{0,16}(?:图标|标志|圆标|母版|素材|对象|符号)",
                r"(?:master|source|reference)\s*(?:is|=|:)\s*(?:panel|figure)?\s*"
                + key,
                r"(?:use|from)\s+(?:panel |figure )?"
                + key
                + r"\s+(?:as (?:the )?(?:approved )?(?:source|reference|master)|icons?)",
            )
        ):
            declared.append(resolve(s))
        for clause in re.findall(
            r"(?:不得改变|不得修改|保持|保留|不能改变|禁止改动)([^。\n；]{1,50})(?:的可见内容|可见内容|画面不变|原样不变|图稿不变)",
            body,
        ):
            if re.search(key, clause, re.I):
                locked.add(resolve(s))
    manual = guide.get("master_panel")
    if manual is not None:
        declared.append(resolve(manual))
    check(
        len(set(declared)) <= 1,
        "conflicting master panels. Specify each stage separately with source evidence",
    )
    default = declared[0] if declared else None
    chosen = {}
    for host in (case, guide):
        for stage, fig in host.get("master_panels", {}).items():
            fid = resolve(fig)
            check(
                chosen.setdefault(stage, fid) == fid and default in (None, fid),
                f"conflicting source for {stage}",
            )
    return default, chosen, sorted(resolve(s) for s in locked)


def swatches(charts, guide):
    """Associate a legend colour with one state. Explicitly marked instances take priority."""
    keys = defaultdict(set)
    named = defaultdict(set)
    labels = defaultdict(set)
    for _, ix, roles in charts:
        for e, r in roles.items():
            if r not in ("frame", "legend-art", "route") or tag(e) not in {
                "rect",
                "ellipse",
                "circle",
                "polygon",
                "path",
                "line",
                "polyline",
            }:
                continue
            ch = "stroke" if r == "route" else "fill"
            paint = paint_values(ix, e)
            if paint[ch] == "none":
                ch = "stroke"
            value = paint[ch]
            if value == "none":
                continue
            enc = encoding(ix, e)
            if enc and enc["state"].get("data-state"):
                named[value].add(enc["state"]["data-state"])
            if r == "legend-art":
                lab = _legend_label(ix, e, roles)
                if lab is not None and textof(lab).strip():
                    keys[value].add(textof(lab).strip())
                    labels[textof(lab).strip()].add(value)
    rules = {}
    for color, words in keys.items():
        if len(words) != 1 or len(named[color]) > 1:
            continue
        word = next(iter(words))
        if len(labels[word]) != 1:
            continue
        state = next(iter(named[color]), word)
        rules[color] = {"state": state, "legend": word}
    for key, val in guide.get("state_colors", {}).items():
        from PIL import ImageColor

        color = "#" + bytes(ImageColor.getrgb(key)).hex()
        check(
            color not in rules or rules[color]["state"] == val,
            "manual colour contradicts legend",
        )
        rules.setdefault(color, {"state": val, "legend": None})
    return rules


def preserve(ix, guide):
    rules = guide.get("legend_rules", {})
    if not rules:
        return
    roles = layout(ix, guide)
    for e, r in roles.items():
        if r not in ("frame", "legend-art", "route") or tag(e) not in {
            "rect",
            "ellipse",
            "circle",
            "polygon",
            "path",
            "line",
            "polyline",
        }:
            continue
        values = paint_values(ix, e)
        prop = "stroke" if r == "route" or values["fill"] == "none" else "fill"
        color = values[prop]
        if color not in rules:
            continue
        rule = rules[color]
        if r == "legend-art":
            lab = _legend_label(ix, e, roles)
            if lab is None:
                continue
            check(
                not rule["legend"] or rule["legend"] == textof(lab).strip(),
                f"changed legend for {color}",
            )
        if not coded(ix, e):
            e.set("data-state", rule["state"])


def auto_bounds(ix, ident, guide):
    """Measure artwork in its untransformed local coordinates when the slot has no box."""
    if guide.get("glyph_box"):
        return
    for node, role in layout(ix, guide).items():
        if role != "icon" or tag(node) != "g" or node.get("data-box"):
            continue
        pos = ix.key(node)
        if pos in guide.get("icon_boxes", {}) or guide.get("instances", {}).get(
            str(ident), {}
        ).get(pos, {}).get("box"):
            continue
        from svgkit import xml

        node.set("data-box", " ".join(str(v) for v in ink_extent(xml(ix.root), pos)))


from functools import lru_cache


@lru_cache(maxsize=64)
def ink_extent(svg, pos):
    from masters import extract
    from preview import pixels, render
    from svgkit import parse, viewbox
    from math import ceil

    origin = viewbox(parse(svg))
    spread = max(128, *(abs(x) for x in origin)) * 2
    x = y = 0
    for turn in range(2):
        local = [x - spread / 2, y - spread / 2, spread, spread]
        vector = extract(svg, {"select": pos, "viewBox": local})
        size = 1024 if turn == 0 else 512
        bitmap, _ = render(vector, [size, size], allow_blank=True)
        box = pixels(bitmap).getchannel("A").getbbox()
        check(
            box and min(box[:2]) > 0 and max(box[2:]) < size,
            f"unmeasurable or clipped artwork {pos}. Supply an explicit local box.",
        )
        a, b, w, h = box
        x += (a + w - size) * spread / (2 * size)
        y += (b + h - size) * spread / (2 * size)
        extent = max(w - a, h - b) * spread / size
        spread = extent * 1.25 + 6
    limit = ceil(extent / 2) + 1
    return (round(x, 3) - limit, round(y, 3) - limit, limit * 2, limit * 2)


def prepare(root, case, rows, options):
    guide = dict(options)
    body = task(root)
    guide["_model"] = model_policy(case, body, guide)
    style_path = resource(root, case, guide, "style")
    style = read_json(style_path)
    ledger = {}
    read_style(style, guide.get("style_keys"), ledger=ledger)
    guide["_styles"] = ledger
    terms = term_rows(resource(root, case, guide, "terms"), guide.get("term_columns"))
    known = {str(r["id"]).casefold() for r in rows}
    unresolved = {
        r["figure"] for r in terms if r["figure"].casefold() not in known | {"", "*"}
    }
    guide["_future_terms"] = sorted(unresolved)
    m = resource(root, case, guide, "assets")
    bound = art_map(read_json(m))[0] if m else {}
    default, chosen, locked = authorizations(rows, case, guide, body)
    charts = []
    for row in rows:
        ix = tree(under(root, row["src"]))
        charts.append((str(row["id"]), ix, layout(ix, guide)))
    legend = swatches(charts, guide)
    if legend:
        guide["legend_rules"] = legend
    guide["locked_panels"] = locked
    choices = defaultdict(dict)
    sizes = defaultdict(list)
    from svgkit import box4, bounds
    from appearance import target_scale
    from evidence import shapes

    for ident, ix, roles in charts:
        preserve(ix, guide)
        auto_bounds(ix, ident, guide)
        for e, st, _, info in identify(ix, roles, terms, ident, guide, bound):
            if st not in bound and st not in guide.get("generated", {}):
                if default:
                    chosen.setdefault(st, default)
                if roles[e] == "icon" or info.get("approved_master"):
                    if not (
                        e.get("data-placeholder")
                        or "placeholder" in e.get("class", "").split()
                    ):
                        choices[st].setdefault(ident, []).append(shapes(e))
            raw = (
                info.get("box")
                or guide.get("icon_boxes", {}).get(ix.key(e))
                or e.get("data-box")
            )
            if not raw and tag(e) == "g":
                raw = guide.get("glyph_box")
            rect = box4(raw) if raw else bounds(e, ix)
            sizes[st].append(min(rect[2:]) * target_scale(ix, e))
    for st, opts in choices.items():
        if st in chosen:
            check(chosen[st] in opts, f"approved source for {st} missing")
        else:
            different = {x for variants in opts.values() for x in variants}
            check(
                len(different) <= 1,
                f"choose an approved master_panels source for {st!r} among {list(opts)}",
            )
            chosen[st] = sorted(opts)[0]
    if not guide.get("master_px"):
        vary = {k: min(v) for k, v in sizes.items() if max(v) - min(v) > 0.001}
        if vary:
            guide["stage_sizes"] = vary
    if chosen:
        guide["master_panels"] = chosen
    if any(r["figure"] for r in terms):
        check(
            not terms
            or len(unresolved) < len({r["figure"] for r in terms})
            or guide.get("allow_future_terms"),
            "no glossary figure matches this set. Check IDs.",
        )
    # Keep independent hashes of the actual source documents, not just the derived plans.
    refs = [
        style_path,
        m,
        resource(root, case, guide, "terms"),
        Path(root) / "case.json",
        Path(root) / "task.md",
    ]
    guide["_inputs"] = {
        f.resolve().relative_to(Path(root).resolve()).as_posix(): digest(f.read_bytes())
        for f in refs
        if f and f.is_file()
    }

    c = case.get("output_contract", {})
    scale = c.get(
        "preview_scale", case.get("preview_scale", style.get("preview_scale"))
    )
    if scale is not None:
        check(type(scale) in (int, float) and scale > 0, "invalid preview_scale")
        for pref in (guide, style):
            p = pref.get("preview", {})
            if isinstance(p, dict):
                check(p.get("scale", scale) == scale, "conflicting preview scales")
        guide["preview"] = {"scale": scale}
    return guide
