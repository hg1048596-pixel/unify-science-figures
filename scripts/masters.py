"""Flatten simple embedded SVG CSS and derive a reusable vector master from an approved group."""

from __future__ import annotations

import copy
import re

from svgkit import (
    PAINT,
    URL,
    Index,
    box4,
    check,
    declarations,
    element,
    explicit_transform,
    num,
    parse,
    safe_tree,
    tag,
    textof,
    xml,
)


def compile_css(root):
    """Freeze author styles onto their original targets before inserting any new art."""
    ix = Index(root)
    sheets = [el for el in ix.nodes if tag(el) == "style" and textof(el).strip()]
    if not sheets:
        return
    best, order = {}, 0

    def add(target, kvs, specificity):
        nonlocal order
        for key, value in kvs:
            order += 1
            important = re.search(r"\s*!important\s*$", value, re.IGNORECASE)
            if important:
                value = value[: important.start()].strip()
            score = (bool(important), *specificity, order)
            entry = best.setdefault(target, {})
            if key not in entry or score > entry[key][0]:
                entry[key] = (score, value)

    for sheet in sheets:
        source = re.sub(r"/\*.*?\*/", "", textof(sheet), flags=re.DOTALL)
        matches = list(re.finditer(r"([^{}]+)\{([^{}]*)\}", source))
        check(
            "".join(m[0] for m in matches).strip() == source.strip() and "@" not in source,
            "flatten unsupported CSS at-rules before inserting icons",
        )
        for m in matches:
            pairs = declarations(m[2])
            for selector in m[1].split(","):
                selector = selector.strip()
                check(
                    not re.search(r"[:+~]", selector), f"flatten complex CSS selector {selector!r}"
                )
                parts = re.split(r"\s*>\s*", selector)
                check(all(parts), f"empty selector in {selector!r}")
                candidates = ix.select(parts[-1])
                for depth, ancestor_selector in enumerate(reversed(parts[:-1]), 1):
                    parents = set(ix.select(ancestor_selector))
                    candidates = [
                        el
                        for el in candidates
                        if next((p for i, p in enumerate(ix.ancestors(el), 1) if i == depth), None)
                        in parents
                    ]
                without_attrs = re.sub(r"\[[^]]*\]", "", selector)
                weight = (
                    0,
                    without_attrs.count("#"),
                    without_attrs.count(".") + selector.count("["),
                    len(re.findall(r"(?:^|[\s>])[a-zA-Z_]", without_attrs)),
                )
                for target in candidates:
                    add(target, pairs, weight)
        sheet.text = ""
    for el in ix.nodes:
        if el in best:
            add(el, declarations(el.get("style", "")), (1, 0, 0, 0))
            values = best[el]
            el.set(
                "style",
                ";".join(
                    f"{k}:{v}" for k, (_, v) in sorted(values.items(), key=lambda x: x[1][0])
                ),
            )


def refs(el):
    for node in el.iter():
        for key, value in node.attrib.items():
            if key.rsplit("}", 1)[-1] == "href" and value.startswith("#"):
                yield value[1:]
            if "url" in value.lower():
                yield from (s[1:] for s in URL.findall(value))


def extract(source, spec):
    root = parse(source)
    compile_css(root)
    for node in root.iter():
        explicit_transform(node)
    ix = Index(root)
    (target,) = ix.select(spec["select"], 1)
    check(
        target is not root and tag(target) not in {"defs", "style", "marker"},
        "select the approved visible artwork, not the full figure",
    )
    local = box4(spec["viewBox"])
    out = element("svg", {"viewBox": " ".join(map(num, local))})
    defs = element("defs")
    out.append(defs)
    # Retain inherited paint without copying the page's global coordinates.
    parent = out
    for ancestor in reversed(list(ix.ancestors(target))):
        attrs = {k: v for k, v in ancestor.attrib.items() if k in PAINT}
        style = [(k, v) for k, v in declarations(ancestor.get("style", "")) if k in PAINT]
        if style:
            attrs["style"] = ";".join(f"{k}:{v}" for k, v in style)
        if attrs:
            group = element("g", attrs)
            parent.append(group)
            parent = group
    fragment = copy.deepcopy(target)
    fragment.tail = None
    if not spec.get("keep_transform"):
        fragment.attrib.pop("transform", None)
    if tag(fragment) == "symbol":
        fragment.tag = element("g").tag
        fragment.attrib.pop("viewBox", None)
    parent.append(fragment)
    by_id = {el.get("id"): el for el in root.iter() if el.get("id")}
    while True:
        missing = set(refs(out)) - {el.get("id") for el in out.iter()}
        if not missing:
            break
        for name in sorted(missing):
            original = by_id[name]
            check(target not in set(original.iter()), f"cyclic or expansive dependency #{name}")
            if not any(e.get("id") == name for e in defs.iter()):
                dependency = copy.deepcopy(original)
                dependency.tail = None
                defs.append(dependency)
    if not len(defs):
        out.remove(defs)
    safe_tree(out)
    return xml(out)
