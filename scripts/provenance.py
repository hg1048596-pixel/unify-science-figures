"""Classify local comparisons. A file difference cannot attest how a drawing was obtained."""

from __future__ import annotations

import json
import re
import unicodedata
from decimal import Decimal, InvalidOperation

from svgkit import check, digest, parse, tag

_number = r"[+-]?(?:\d+\.\d+|\d+\.?|\.\d+)(?:[eE][+-]?\d+)?"
_parts = re.compile(_number + r"|[^\s,]")
_fields = (
    "viewBox",
    "width",
    "height",
    "x",
    "y",
    "x1",
    "y1",
    "x2",
    "y2",
    "cx",
    "cy",
    "r",
    "rx",
    "ry",
    "dx",
    "dy",
    "d",
    "points",
    "transform",
)
_ignore = {
    "metadata",
    "title",
    "desc",
    "style",
    "defs",
    "symbol",
    "clipPath",
    "mask",
    "marker",
    "pattern",
}


def values(s):
    output = []
    for tok in _parts.findall(s):
        if re.fullmatch(_number, tok):
            try:
                n = Decimal(tok)
                tok = str(n.normalize()) if n else "0"
            except (InvalidOperation, OverflowError):
                pass
        output.append(tok)
    return output


def drawing(data):
    """Conservative structural key, never a claim of visual or scientific equivalence."""
    root = parse(data)
    layout = []
    visible = []
    in_node = set()

    def visit(e, node=False):
        name = tag(e)
        if name in _ignore:
            return
        visible.append(e)
        node = node or bool(
            {"node", "stage", "station"}.intersection(
                e.get("class", "").casefold().split()
            )
        )
        if node:
            in_node.add(e)
        if name in {
            "svg",
            "rect",
            "path",
            "line",
            "circle",
            "ellipse",
            "polygon",
            "polyline",
            "text",
            "use",
            "image",
        } or e.get("transform"):
            label = (
                unicodedata.normalize("NFC", " ".join("".join(e.itertext()).split()))
                if name == "text"
                else ""
            )
            layout.append(
                [name, [(k, values(e.get(k))) for k in _fields if e.get(k)], label]
            )
        for child in e:
            visit(child, node)

    visit(root)

    def key(obj):
        return digest(
            json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
        )

    def normalized(e):
        return unicodedata.normalize("NFC", " ".join("".join(e.itertext()).split()))

    def bag(items):
        # A multiset preserves duplicate nodes without trusting painter order.
        # Local reordering might change overlap. Never treat a match as proof.
        return sorted(key(item) for item in items)

    attrs = ("data-stage", "data-meaning", "data-state", "data-flow")
    linked = {}
    for e in visible:
        if tag(e) == "text" and e.get("data-node"):
            linked.setdefault(e.get("data-node"), []).append(normalized(e))

    def endpoint(e):
        # Semantic endpoint keys stay stable if ids and all references change.
        # Indistinguishable repeats are deliberately treated as inconclusive.
        atoms = [["linked", v] for v in linked.get(e.get("data-node"), [])]
        for child in e.iter():
            if tag(child) == "text":
                atoms.append(["text", normalized(child)])
            atoms.extend([k, child.get(k)] for k in attrs if child.get(k))
        return bag(atoms)

    nodes = {e.get("id"): e for e in visible if e.get("id")}
    endpoints = {}
    fact = []
    for e in visible:
        groups = set(e.get("class", "").casefold().split())
        groups.add(e.get("data-role", "").casefold())
        if tag(e) == "text" and not groups.intersection(
            {"heading", "kicker", "title", "subtitle"}
        ):
            label = normalized(e)
            # Unassigned free text can be a numbered title or page stamp.
            # Keep it in layout. A number alone does not make it a reading.
            if (
                e in in_node
                or e.get("data-node")
                or groups.intersection(
                    {"label", "note", "reading", "unit", "value", "caption", "legend"}
                )
            ):
                fact.append(["label", label])
        if (
            e.get("data-from")
            or e.get("data-to")
            or "route" in groups
            or e.get("marker-end")
            or e.get("marker-start")
        ):
            ends = []
            for k in ("data-from", "data-to"):
                name = (e.get(k) or "").lstrip("#")
                if name in nodes and name not in endpoints:
                    endpoints[name] = endpoint(nodes[name])
                ends.append(endpoints.get(name))
            fact.append(
                [
                    "edge",
                    *ends,
                    *[
                        e.get(k, "none") != "none"
                        for k in ("marker-start", "marker-end")
                    ],
                    e.get("data-state"),
                ]
            )
        for k in attrs:
            if e.get(k):
                fact.append([k, e.get(k)])
    evidence = key(bag(fact))
    return {
        "sha256": digest(data),
        "content": key([bag(layout), evidence]),
        "facts": evidence,
    }


def validate(rows):
    check(isinstance(rows, list) and rows, "missing or invalid comparison inventory")
    seen = set()
    for pair in rows:
        check(
            isinstance(pair, dict) and set(pair) == {"id", "source", "delivery"},
            "invalid comparison row",
        )
        ident = pair["id"]
        check(
            isinstance(ident, str) and ident and ident not in seen,
            "duplicate or missing comparison id",
        )
        seen.add(ident)
        for name in ("source", "delivery"):
            entry = pair[name]
            check(
                isinstance(entry, dict)
                and set(entry) == {"sha256", "content", "facts"}
                and all(
                    isinstance(x, str) and re.fullmatch("[a-f0-9]{64}", x)
                    for x in entry.values()
                ),
                "invalid drawing digest",
            )


def classify(profile, blob):
    sample = drawing(blob)
    known = profile.get("panel_history")
    matches = []
    if known is not None:
        validate(known)
        for item in known:
            for category in ("source", "delivery"):
                match = item[category]
                if match["sha256"] == sample["sha256"]:
                    kind = "identical_bytes"
                elif match["content"] == sample["content"]:
                    kind = "matching_structure"
                elif match["facts"] == sample["facts"]:
                    kind = "matching_annotations_and_links"
                else:
                    continue
                matches.append({"id": item["id"], "where": category, "kind": kind})
    if any(m["kind"] == "identical_bytes" for m in matches):
        relation = "replay"
    elif any(m["kind"] == "matching_structure" for m in matches):
        relation = "possible_replay"
    elif matches:
        relation = "possible_revision"
    elif known is None:
        relation = "no_history"
    else:
        relation = "different_unconfirmed"
    text = {
        "replay": "同稿重放。此次输入与已有原稿或交付稿逐字节一致，不能报告为新稿验证。",
        "possible_replay": "已有相同布局与文字记录。不能据此宣称验证了独立新稿。",
        "possible_revision": "原有标签和连接特征相同，可能是版式衍生。请复核实际改动，不确认独立来源。",
        "no_history": "原配置没有可比记录，不确认新稿来源。",
        "different_unconfirmed": "与已记录的内容特征不同。独立来源须另核，脚本未证明独立新稿。",
    }[relation]
    return {
        "source": sample,
        "relation": relation,
        "matches": matches,
        "independent_source_verified": False,
        "scope": text,
    }
