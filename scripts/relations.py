"""Per-occurrence graph and state colour rules, independent of source painter order."""

from __future__ import annotations

from collections import Counter, defaultdict

from originals import (
    authorized_frame_transition,
    encoding,
    flow,
    marker_refs,
    paint_values,
    scientific_palette,
    translate,
)
from svgkit import check, digest, tag, textof
from svgroute import route_segments

PROFILE = "series-profile/4"
READABLE = (PROFILE, "series-profile/3")
SHAPES = {"rect", "circle", "ellipse", "path", "line", "polyline", "polygon", "use"}


def _geometry(e):
    rows = route_segments(e)
    check(any(r[0] not in ("M", "Z") for r in rows), "connector has no segments")

    # Canonical decimal strings, preserving subpath breaks and control points.
    def token(n):
        v = format(n, "f")
        return (v.rstrip("0").rstrip(".") if "." in v else v) if n else "0"

    text = " ".join(k + " " + " ".join(token(v) for v in nums) for k, *nums in rows)
    return {
        "start": [token(x) for x in rows[0][-2:]],
        "end": [token(x) for x in rows[-1][-2:]],
        "segments": dict(Counter(r[0] for r in rows)),
        "geometry_sha256": digest(text.encode("ascii")),
    }


def _nodes(ix, roles, native, hits):
    """Resolve physical instances; a repeated stage is never an endpoint identity."""
    by_key = {ix.key(e): e for e in ix.nodes}
    nodes = []
    aliases = defaultdict(set)
    stages = defaultdict(set)
    frames = defaultdict(set)

    def attach(node, e):
        if e is None:
            return
        for obj in (e, *ix.ancestors(e)):
            if obj is ix.root:
                break
            for k in ("id", "data-node"):
                if obj.get(k):
                    aliases[obj.get(k).lstrip("#")].add(node["target"])

    def new(e, role, stage, label_ref):
        record = {
            "target": ix.key(e),
            "role": role,
            "stage": stage,
            "label_ref": label_ref,
            "art": [],
        }
        stages[stage].add(record["target"])
        nodes.append(record)
        attach(record, e)
        attach(record, by_key.get(label_ref))
        return record

    for f in native:
        e = by_key[f["target"]]
        n = new(e, "frame", f["stage"], f["label_ref"])
        for obj in (e, *ix.ancestors(e)):
            if obj is ix.root:
                break
            frames[obj].add(n["target"])

    index = {n["target"]: n for n in nodes}
    for e, stage, label, info in hits:
        # Only local evidence can establish which of several identical labels owns this slot.
        candidates = []
        local = next(
            (
                frames[a]
                for a in ix.ancestors(e)
                if roles.get(a) == "node" and frames[a]
            ),
            None,
        )
        if local:
            candidates.append(local)
        if e.get("data-node"):
            refs = aliases.get(e.get("data-node").lstrip("#"))
            if refs:
                candidates.append(refs)
        label_ref = None
        for ref in (
            e.get("data-label-id"),
            e.get("aria-labelledby"),
            info.get("label_id"),
        ):
            for raw in (ref or "").split():
                obj = ix.by_id(raw.lstrip("#"))
                if roles.get(obj) == "label":
                    label_ref = ix.key(obj)
                    refs = {n["target"] for n in nodes if n["label_ref"] == label_ref}
                    if refs:
                        candidates.append(refs)
        if candidates:
            linked = set.intersection(*candidates)
            check(
                len(linked) == 1,
                f"{ix.key(e)}: conflicting or ambiguous frame for artwork",
            )
            n = index[next(iter(linked))]
            attach(n, e)
        else:
            n = new(e, roles[e], stage, label_ref)
            index[n["target"]] = n
        n["art"].append(
            {"target": ix.key(e), "role": roles[e], "stage": stage, "label": label}
        )
    for record in nodes:
        record["aliases"] = sorted(
            k for k, v in aliases.items() if v == {record["target"]}
        )

    def resolve(ref, edge):
        if not ref:
            return None
        name = ref.strip().lstrip("#")
        options = aliases.get(name) or stages.get(name)
        check(
            options and len(options) == 1,
            f"{edge}: missing or ambiguous connector endpoint {ref!r}. Bind to a unique source node.",
        )
        return next(iter(options))

    return nodes, resolve


def _legend_label(ix, e, roles):
    for attr in ("data-label-id", "aria-labelledby"):
        if e.get(attr):
            refs = [ix.by_id(n.lstrip("#")) for n in e.get(attr).split()]
            labels = [r for r in refs if roles.get(r) == "legend"]
            check(len(labels) == 1, f"ambiguous legend text for {ix.key(e)}")
            return labels[0]
    parent = ix.up[e]
    items = [o for o in parent if tag(o) in SHAPES or roles.get(o) == "legend"]
    # An alternating key with a consistent order is unambiguous. A run of
    # swatches followed by a run of labels is not a positional association.
    if e in items and len(items) % 2 == 0 and items:
        pattern = [roles.get(o) == "legend" for o in items]
        if all(bit != pattern[i - 1] for i, bit in enumerate(pattern) if i):
            return items[items.index(e) ^ 1]
    for owner in ix.ancestors(e):
        if roles.get(owner) != "legend-art":
            break
        labels = [o for o in owner.iter() if roles.get(o) == "legend"]
        if len(labels) == 1:
            return labels[0]


def _match_state(paint, instances):
    """Associate an untagged key only when its colour uniquely identifies the state."""
    votes = []
    for k in ("fill", "stroke"):
        if paint[k] == "none":
            continue
        matches = []
        for n in instances:
            enc = n["encoding"]
            if not enc:
                continue
            ink = enc["paint"]
            channels = ("stroke",) if n["role"] == "route" else ("fill", "stroke")
            if (
                any(paint[k] == ink[c] for c in channels)
                and enc["state"] not in matches
            ):
                matches.append(enc["state"])
        if matches:
            votes.append(matches)
    if votes:
        common = [s for s in votes[0] if all(s in v for v in votes)]
        check(common, "legend colours refer to incompatible states")
        if len(common) == 1:
            return common[0]


def graph(ix, roles, ident, native, hits, terms, guide):
    """Read original semantic records before styling, with independently auditable addresses."""
    nodes, resolve = _nodes(ix, roles, native, hits)
    edges, protected = [], []

    def keep(e, role, enc, stage="*", **links):
        protected.append(
            dict(
                target=ix.key(e),
                role=role,
                stage=stage,
                coded=bool(enc),
                encoding=enc,
                **links,
            )
        )

    for n in native:
        if n["coded"]:
            protected.append(
                {k: n[k] for k in ("target", "role", "stage", "coded", "encoding")}
            )
    for e, role in roles.items():
        if role != "route":
            continue
        addr = ix.key(e)
        enc = encoding(ix, e)
        refs = marker_refs(ix, e)
        links = {}
        for k in ("from", "to"):
            ref = next(
                (
                    o.get("data-" + k)
                    for o in (e, *ix.ancestors(e))
                    if o.get("data-" + k)
                ),
                None,
            )
            links[k] = resolve(ref, addr)
            links[k + "_ref"] = ref
        edge = dict(
            target=addr,
            shape=tag(e),
            **links,
            markers=refs,
            state=enc["state"] if enc else None,
            **_geometry(e),
        )
        edges.append(edge)
        if enc:
            keep(e, "route", enc)
        for position, ref in refs.items():
            marker = ix.by_id(ref)
            check(
                tag(marker) == "marker",
                f"{addr}: marker-{position} must reference a marker",
            )
            parts = [o for o in marker.iter() if roles.get(o) == "tip"]
            check(parts, f"{addr}: empty or unsupported marker-{position}")
            for j, part in enumerate(parts):
                context = enc["paint"] if enc else None
                part_enc = encoding(ix, part, enc["state"] if enc else None, context)
                if part_enc:
                    keep(
                        part,
                        "tip",
                        part_enc,
                        owner=addr,
                        marker=ref,
                        position=position,
                        component=j,
                    )
    for e, role in roles.items():
        if role != "legend-art" or tag(e) not in SHAPES:
            continue
        label = _legend_label(ix, e, roles)
        name = (
            translate(
                textof(label),
                terms,
                "legend",
                str(ident),
                guide.get("term_mode", "exact"),
            )
            if label is not None
            else None
        )
        enc = encoding(ix, e)
        if not enc:
            raw = paint_values(ix, e)
            state = _match_state(
                raw, [o for o in protected if o["role"] != "legend-art"]
            )
            if not state and name:
                state = {"legend-label": name}
            if state:
                enc = {"state": state, "paint": raw}
        check(enc, f"{ix.key(e)}: cannot bind legend key to a state or label")
        keep(
            e,
            role,
            enc,
            label=name,
            label_ref=ix.key(label) if label is not None else None,
        )
    return {
        "figure": ident,
        "flow": flow(ix),
        "nodes": nodes,
        "edges": edges,
        "paint_instances": protected,
        "node_count": len(nodes),
        "edge_count": len(edges),
        "stage_counts": dict(Counter(n["stage"] for n in nodes)),
    }


def locate(graph, address, uses):
    """Add final addresses, retaining source locators for all technical evidence."""
    art = {o["target"]: o["output_target"] for o in uses}
    for node in graph["nodes"]:
        target = node["target"]
        node["output_target"] = art[target] if target in art else address[target]
        node["output_label_ref"] = address.get(node["label_ref"])
        for item in node["art"]:
            item["output_target"] = art[item["target"]]
    for obj in graph["edges"] + graph["paint_instances"]:
        obj["output_target"] = address[obj["target"]]
        if obj.get("label_ref"):
            obj["output_label_ref"] = address[obj["label_ref"]]
    return graph


def palette(graphs):
    """Stage-specific frames, state-specific connectors, marker components and legend keys."""
    rows = [o for g in graphs for o in g["paint_instances"]]
    result = scientific_palette([x for x in rows if x["role"] == "frame"])
    rules = result["rules"]
    legends = {}
    for row in rows:
        role = row["role"]
        if role == "frame":
            continue
        enc = row["encoding"]
        check(
            role in {"route", "tip", "legend-art"}
            and row["coded"]
            and enc
            and enc["state"],
            "unresolved state paint",
        )
        match = {"role": role, "stage": row["stage"], "state": enc["state"]}
        if role == "tip":
            match["component"] = row["component"]
        if role == "legend-art" and row["label"]:
            label = row["label"]
            check(
                legends.setdefault(label, enc["state"]) == enc["state"],
                f"legend {label} associated with different states",
            )
            match["label"] = label
        existing = [
            r for r in rules if {k: v for k, v in r.items() if k != "paint"} == match
        ]
        if existing:
            check(
                existing[0]["paint"] == enc["paint"],
                f"conflicting protected paint for {match}",
            )
        else:
            rules.append(dict(**match, paint=enc["paint"]))
    return result


def check_extension(p, fresh):
    """Cold reuse may reorder or repeat nodes and change connections, not change a known colour code."""
    if p["schema"] != PROFILE:
        return
    graphs = p["graphs"]
    rules = p["protected_paint"]["rules"]
    palette(graphs + [fresh])
    for item in palette([fresh])["rules"]:
        base = [r for r in rules if r["role"] == item["role"]]
        if item["role"] == "frame":
            base = [r for r in base if r["stage"] == item["stage"]]
        if base or (
            item["role"] == "frame"
            and p.get("style", {}).get("states")
            and "data-state" in item["state"]
        ):
            check(
                item in base
                or (
                    item["role"] == "frame"
                    and authorized_frame_transition(
                        p,
                        item["stage"],
                        {"state": item["state"], "paint": item["paint"]},
                    )
                ),
                f"unapproved scientific paint or state for {item['role']} {item['state']}",
            )
    previous = [e for g in graphs for e in g["edges"]]
    if previous and all(e["state"] for e in previous):
        check(all(e["state"] for e in fresh["edges"]), "missing connector state")


def validate_graphs(p):
    """Cross-check graph records against occurrence tables even without a working directory."""
    graphs = p["graphs"]
    check(
        p.get("geometry_equivalence") in ("exact", "path-commands"),
        "invalid geometry equivalence",
    )
    check(
        graphs
        and graphs == p["atlas"]["graphs"]
        and [str(g["figure"]) for g in graphs] == [r["id"] for r in p["panel_history"]],
        "missing or inconsistent graph inventory",
    )
    check(
        palette(graphs) == p["protected_paint"] == p["atlas"]["protected_paint"],
        "missing or contradictory state paint",
    )
    for g in graphs:
        ident = g["figure"]
        nodes = {n["target"]: n for n in g["nodes"]}
        edges = {o["target"]: o for o in g["edges"]}
        check(
            len(nodes) == len(g["nodes"]) == g["node_count"]
            and len(edges) == len(g["edges"]) == g["edge_count"]
            and Counter(n["stage"] for n in nodes.values()) == g["stage_counts"],
            f"{ident}: duplicate or inconsistent graph records",
        )
        expected = {
            x["target"]: x for x in p["native_instances"] if x["figure"] == ident
        }
        check(
            {n["target"] for n in nodes.values() if n["role"] == "frame"}
            == set(expected),
            f"{ident}: frame inventory missing",
        )
        for target, n in expected.items():
            check(
                all(
                    nodes[target][k] == n[k]
                    for k in ("stage", "label_ref", "output_target", "output_label_ref")
                ),
                f"{ident}: frame labels or locations disagree",
            )
        art = [a for n in nodes.values() for a in n["art"]]
        actual = {x["target"]: x for x in p["atlas"]["uses"] if x["figure"] == ident}
        check(
            len(art) == len(actual)
            and {a["target"] for a in art} == set(actual)
            and all(
                a[k] == actual[a["target"]][k]
                for a in art
                for k in ("stage", "label", "output_target")
            ),
            f"{ident}: graph artwork differs from atlas",
        )
        painted = g["paint_instances"]
        coded_frames = {
            x["target"]: x["encoding"] for x in painted if x["role"] == "frame"
        }
        check(
            coded_frames
            == {k: n["encoding"] for k, n in expected.items() if n["coded"]},
            f"{ident}: incomplete state inventory",
        )
        for edge in edges.values():
            for side in ("from", "to"):
                ref = edge[side + "_ref"]
                if not ref:
                    check(edge[side] is None, f"{ident}: unexpected inferred endpoint")
                    continue
                node = nodes.get(edge[side])
                check(
                    node
                    and (
                        ref.lstrip("#") in node["aliases"]
                        or ref.lstrip("#") == node["stage"]
                    ),
                    f"{ident}: endpoint mismatch for {edge['target']}",
                )
            if edge["state"]:
                check(
                    any(
                        n["role"] == "route"
                        and n["target"] == edge["target"]
                        and n["encoding"]["state"] == edge["state"]
                        for n in painted
                    ),
                    f"{ident}: missing connector state",
                )
                for pos, marker in edge["markers"].items():
                    check(
                        any(
                            n["role"] == "tip"
                            and n["owner"] == edge["target"]
                            and n["position"] == pos
                            and n["marker"] == marker
                            for n in painted
                        ),
                        f"{ident}: missing protected marker",
                    )
