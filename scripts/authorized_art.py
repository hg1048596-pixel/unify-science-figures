"""Choose reusable originals across the whole series, independently of page order."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from xml.etree.ElementTree import Element

from masters import refs
from originals import STRUCT, bind_legend, identify, layout
from sources import source_tree
from svgkit import PAINT, Index, box4, check, declarations, read_json, tag, under


def task_text(root):
    path = under(root, "task.md")
    # The task brief can sit beside the mounted input directory.
    if not path.is_file() and path.parent.name == "input":
        path = under(path.parent.parent, "task.md")
    return path.read_text(encoding="utf-8-sig") if path.is_file() else ""


@dataclass
class Specimen:
    panel: str
    src: str
    ix: Index
    element: Element
    role: str
    label: str | None
    info: dict

    @property
    def selector(self):
        return self.ix.key(self.element)

    @property
    def approved(self):
        explicit = self.info.get("approved_master", False)
        check(isinstance(explicit, bool), "approved_master must be a boolean")
        return explicit or self.element.get("data-approved-master") in {"true", "1"}

    @property
    def has_artwork(self):
        for obj in self.element.iter():
            if tag(obj) not in {
                "path",
                "rect",
                "circle",
                "ellipse",
                "line",
                "polyline",
                "polygon",
                "use",
                "image",
            }:
                continue
            if tag(obj) == "path" and not obj.get("d", "").strip():
                continue
            if not any(tag(p) in STRUCT for p in self.ix.ancestors(obj)):
                return True
        return False

    def basis(self, guide, slot_box):
        return {
            "src": self.src,
            "selector": self.selector,
            "box": list(slot_box(self.ix, self.element, self.info, guide)),
        }


def collect(candidates, row, ix, roles, hits):
    for e, stage, label, info in hits:
        candidates.setdefault(stage, []).append(
            Specimen(str(row["id"]), row["src"], ix, e, roles[e], label, info)
        )


def _word(value):
    return r"(?<![a-z0-9_-])" + re.escape(str(value)) + r"(?![a-z0-9_-])"


def _instruction(clause, ident):
    """Return the target phrase and whether the instruction covers a whole panel."""
    panel = (
        r"(?:图|第|(?:panel|figure|page)\s+)?\s*" + _word(ident) + r"\s*(?:页|图|面板)?"
    )
    declared = re.search(
        panel
        + r"\s*(?:(?:中|上)?的?\s*(?:每个|所有|全部|各个|各)?(?:图标|图形|符号|对象))?"
        r"\s*(?:均|都)?(?:为|是|作为)\s*(?:已确认的?|已核准的?|标准)?母版"
        r"|" + panel + r"\s+is\s+(?:the\s+)?(?:approved\s+)?master\b",
        clause,
        re.IGNORECASE,
    )
    if declared:
        return clause[: declared.start()], True
    if not re.search(
        r"图标|图形|符号|对象|母版|\b(?:icons?|glyphs?|artwork|symbols?)\b",
        clause,
        re.IGNORECASE,
    ):
        return None
    command = re.search(
        r"(?:采用|使用|沿用|复用|选用|取自|以)\s*" + panel + r"\s*(?:中|上)?的",
        clause,
        re.IGNORECASE,
    )
    if command:
        return clause[: command.start()], False
    command = re.search(
        r"\b(?:use|reuse|copy)\s+(.*?)\bfrom\s+" + panel, clause, re.IGNORECASE
    )
    if command:
        return command[1], False


def task_panels(text, panel_ids, candidates):
    """Accept narrow positive instructions. Never rank panels by text order or shape."""
    requests = defaultdict(set)
    if not text or not candidates:
        return requests
    names = {
        stage: {stage.split(" [")[0], *(s.label for s in choices if s.label)}
        for stage, choices in candidates.items()
    }
    for clause in re.split(r"[，。；,;!?！？\n]|\.(?:\s|$)", text):
        if re.search(
            r"禁止|不得|不要|不应|切勿|不能|避免|不采用|不使用|\b(?:not|never)\b",
            clause,
            re.IGNORECASE,
        ):
            continue
        for ident in panel_ids:
            instruction = _instruction(clause, ident)
            if not instruction:
                continue
            subject, whole = instruction
            named = {
                stage
                for stage, aliases in names.items()
                if any(
                    re.search(_word(alias), subject, re.IGNORECASE) for alias in aliases
                )
            }
            if not named and (
                whole or re.search(r"全部|每个|所有|\ball\b", subject, re.IGNORECASE)
            ):
                named = {
                    stage
                    for stage, choices in candidates.items()
                    if any(
                        s.panel == ident and (s.role == "icon" or s.approved)
                        for s in choices
                    )
                }
            for stage in named:
                requests[stage].add(ident)
    return requests


def _signature(specimen, guide, slot_box):
    """Conservative equality for repeats. Retain inherited paint and local geometry."""

    def atom(obj):
        skip = {"id", "transform"} if obj is specimen.element else {"id"}
        attrs = tuple(sorted((k, v) for k, v in obj.attrib.items() if k not in skip))
        return tag(obj), attrs, (obj.text or "").strip(), tuple(map(atom, obj))

    inherited = []
    for parent in specimen.ix.ancestors(specimen.element):
        attrs = {k: v for k, v in parent.attrib.items() if k in PAINT}
        attrs.update(
            (k, v) for k, v in declarations(parent.get("style", "")) if k in PAINT
        )
        if attrs:
            inherited.append(tuple(sorted(attrs.items())))
    box = slot_box(specimen.ix, specimen.element, specimen.info, guide)
    dependencies = {}
    pending = set(refs(specimen.element))
    while pending:
        ref = pending.pop()
        dependency = specimen.ix.by_id(ref)
        dependencies[ref] = atom(dependency)
        pending.update(set(refs(dependency)) - dependencies.keys())
    return (
        tuple(box),
        tuple(inherited),
        atom(specimen.element),
        tuple(sorted(dependencies.items())),
    )


def choose_sources(root, case, rows, guide, bindings, candidates, slot_box):
    """Prescribed assets are immutable. Conflicting page or specimen evidence is fatal."""
    requests = task_panels(task_text(root), {str(r["id"]) for r in rows}, candidates)
    for owner in (case, guide):
        for stage, panel in owner.get("master_panels", {}).items():
            check(stage in candidates, f"{stage!r}: missing requested reference icon")
            requests[stage].add(str(panel))
    selected = {}
    for stage, all_choices in candidates.items():
        approved = [s for s in all_choices if s.approved]
        pages = requests.get(stage, set()) | {s.panel for s in approved}
        check(
            len(pages) <= 1, f"{stage!r}: conflicting authorized panels {sorted(pages)}"
        )
        if stage in bindings:
            check(
                not pages,
                f"{stage!r}: a panel cannot override supplied or generated assets",
            )
            continue
        choices = [
            s
            for s in (approved or all_choices)
            if (not pages or s.panel in pages)
            and (s.role == "icon" or s.approved)
            and s.has_artwork
        ]
        check(
            choices,
            f"{stage!r}: missing approved artwork. Check the reference page or slot.",
        )
        if len(choices) > 1:
            check(
                len({_signature(s, guide, slot_box) for s in choices}) == 1,
                f"{stage!r}: conflicting originals. Confirm master_panels or a single approved_master.",
            )
        selected[stage] = min(choices, key=lambda s: (s.panel, s.src, s.selector))
    return selected


def verify_sources(root, rows, guide, profile, bindings):
    """Rebuild the selection from source documents before checking embedded graphics."""
    from folio import slot_box

    fixed = dict(bindings)
    for stage in guide.get("generated", {}):
        check(stage not in fixed, "generated evidence cannot override supplied artwork")
        fixed[stage] = profile["stage_to_asset"][stage]
    candidates = {}
    for row in rows:
        ix = source_tree(
            under(root, row["src"]),
            row["id"],
            guide,
            profile["style"],
            profile["terms"],
        )
        roles = layout(ix, guide)
        bind_legend(ix, roles, str(row["id"]), profile["terms"], guide)
        hits = identify(ix, roles, profile["terms"], str(row["id"]), guide, fixed)
        collect(candidates, row, ix, roles, hits)
    selected = choose_sources(
        root,
        read_json(under(root, "case.json")),
        rows,
        guide,
        fixed,
        candidates,
        slot_box,
    )
    check(
        set(profile["stage_to_asset"]) == set(fixed) | set(selected),
        "asset stages disagree with originals",
    )
    for stage, source in selected.items():
        entry = profile["masters"][profile["stage_to_asset"][stage]]
        expected = source.basis(guide, slot_box)
        basis = entry.get("basis", {})
        check(
            entry["origin"] == "extracted"
            and basis.get("src") == expected["src"]
            and basis.get("selector") == expected["selector"]
            and box4(basis.get("box")) == tuple(expected["box"]),
            f"{stage!r}: master differs from the authorized original or its local bounds",
        )
