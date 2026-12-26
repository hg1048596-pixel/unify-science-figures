"""Apply a scoped terminology table exactly once while preserving the SVG text tree."""

from __future__ import annotations

import csv
import io
import re
from collections import Counter

from svgkit import check, digest, tag, textof, under


def table(spec, root):
    if not spec:
        return {}, {}
    data = under(root, spec["file"]).read_bytes()
    if spec.get("sha256"):
        check(
            spec["sha256"] == digest(data),
            "term table changed; review it before updating the lock",
        )
    rows = csv.DictReader(
        io.StringIO(data.decode("utf-8-sig"), newline=""), delimiter=spec.get("delimiter", ",")
    )
    From, To = spec["from"], spec["to"]
    check(
        rows.fieldnames and {From, To} <= set(rows.fieldnames), f"term columns: {rows.fieldnames}"
    )
    mapping = {}
    for i, row in enumerate(rows, 2):
        if any(row.get(k) != v for k, v in spec.get("where", {}).items()):
            continue
        src, dst = row[From], row[To]
        check(src and dst and src.strip() and dst.strip(), f"empty term on line {i}")
        check(src not in mapping or mapping[src] == dst, f"ambiguous term {src!r}")
        mapping[src] = dst
    check(mapping, "no applicable terms")
    return mapping, {**spec, "sha256": digest(data)}


def slots(el):
    if el.text:
        yield el, "text", el.text
    for child in el:
        if tag(child) in {"tspan", "textPath", "a"}:
            yield from slots(child)
        elif tag(child) not in {"desc", "title", "metadata"}:
            raise ValueError("check unrecognized text child " + tag(child))
        if child.tail:
            yield child, "tail", child.tail


def matches(value, mapping, mode):
    if not mapping:
        return []
    if mode == "exact":
        term = value.strip()
        if term not in mapping:
            return []
        first = len(value) - len(value.lstrip())
        return [(first, first + len(term), term)]
    check(mode in {"token", "literal"}, f"unknown terminology mode {mode}")
    pattern = "|".join(map(re.escape, sorted(mapping, key=len, reverse=True)))
    if mode == "token":
        pattern = r"(?<!\w)(?:" + pattern + r")(?!\w)"
    return [(m.start(), m.end(), m[0]) for m in re.finditer(pattern, value)]


def standardize(index, spec, mapping):
    edits, counts = [], Counter()
    if not mapping:
        return edits, counts
    selected = index.select(spec.get("select", "text"))
    check(selected or spec.get("optional"), f"term selection empty: {spec.get('select')}")
    check(
        not any(set(index.ancestors(el)) & set(selected) for el in selected),
        "select each text node once, without overlapping spans",
    )
    for el in selected:
        check(tag(el) in {"text", "tspan", "textPath"}, "term selection must select live text")
        pieces = list(slots(el))
        value = "".join(p[2] for p in pieces)
        operations = matches(value, mapping, spec.get("mode", "exact"))
        if not operations:
            continue
        starts, n = [], 0
        for _, _, text in pieces:
            starts.append(n)
            n += len(text)
        result = [p[2] for p in pieces]
        for start, end, term in reversed(operations):
            i = max(i for i, a in enumerate(starts) if a <= start)
            j = max(i for i, a in enumerate(starts) if a < end)
            replacement = mapping[term]
            span_target = spec.get("span_targets", {}).get(term) if i != j else None
            if span_target is not None:
                check(
                    isinstance(span_target, list)
                    and len(span_target) == j - i + 1
                    and all(isinstance(s, str) for s in span_target)
                    and "".join(span_target) == replacement,
                    f"span_targets for {term!r} must match the actual text runs and approved replacement",
                )
            elif i != j:
                check(
                    replacement == term
                    or spec.get("join_plain_spans")
                    and all(
                        tag(obj) == "tspan" and not obj.attrib and attr == "text"
                        for obj, attr, _ in pieces[i : j + 1]
                    ),
                    f"{term!r} spans different formatting; inspect the runs and supply span_targets",
                )
            for k in range(i, j + 1):
                a = max(starts[k], start)
                b = min(starts[k] + len(pieces[k][2]), end)
                if span_target is not None:
                    change = span_target[k - i]
                elif len(replacement) == len(term):
                    change = replacement[a - start : b - start]
                else:
                    change = replacement if k == i else ""
                result[k] = result[k][: a - starts[k]] + change + result[k][b - starts[k] :]
            counts[term] += 1
        for (obj, attr, _), new in zip(pieces, result):
            setattr(obj, attr, new)
        edits.append({"at": index.key(el), "before": value, "after": "".join(result)})
    return edits, counts


def labels(root):
    return [textof(e) for e in root.iter() if tag(e) == "text"]
