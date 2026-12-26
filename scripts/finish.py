"""Single preflight and finalization for ordinary deliveries and relocated drafts."""

import re
from pathlib import Path

from contract import expected_result
from deliver import check_contract
from svgkit import under, check, digest, json_bytes, read_json


def resolve_notes(report, c, guide):
    contract = c["case"]["output_contract"]
    notes = set(report["manual_review"])
    verified = []
    if "inspect output_contract.notes" in notes:
        note = contract["notes"]
        if isinstance(note, str) and re.fullmatch(
            r"\s*(?:(?:keep|preserve|retain|maintain) (?:the )?(?:original|input|source) (?:figure )?order|(?:保持|保留|遵循)(?:原有|原始|输入)(?:图号|图稿|图)?顺序)[。.!]?\s*",
            note,
            re.I,
        ):
            # The field builder uses raw case order. verify compares the result to this exact sequence.
            notes.remove("inspect output_contract.notes")
            verified.append({"order": [r["id"] for r in c["rows"]]})
    if "inspect output_contract.preview_scale" in notes:
        check(
            guide.get("preview", {}).get("scale") == contract["preview_scale"],
            "preview scale does not match contract",
        )
        notes.remove("inspect output_contract.preview_scale")
        verified.append({"preview_scale": contract["preview_scale"]})
    report["manual_review"] = sorted(notes)
    report["constraints"] = verified


def preflight(c, guide):
    result = expected_result(c, guide)
    status = check_contract(c["case"], result, set(c["files"]) | {"result.json"})
    resolve_notes(status, c, guide)
    check(
        not status["manual_review"], f"contract needs review: {status['manual_review']}"
    )
    pending = guide.get("_styles", {}).get("unmapped", {})
    hard = [
        k
        for k in pending
        if re.search(
            r"(?:colo[u]?r|stroke|ink|fill|border|arrow|font|width|radius|palette|size|tint|typeface|字号|线宽|配色|颜色)",
            k,
            re.I,
        )
        and k not in guide.get("reviewed_style", {})
    ]
    check(
        not hard,
        "unmapped style keys: "
        + str(hard)
        + ". Specify style_keys or explain reviewed_style entries",
    )
    for k, why in guide.get("reviewed_style", {}).items():
        check(
            k in pending and isinstance(why, str) and why.strip(),
            "missing rationale for style review",
        )
    return []


def check_ledger(profile, root):
    keys = set()
    for row in profile["pages"]:
        for ext, rec in row["files"].items():
            name = rec["path"]
            check(
                name not in keys and Path(name).suffix.lower() == "." + ext,
                "conflicting page paths",
            )
            keys.add(name)
            path = under(root, name)
            check(
                path.is_file() and digest(path.read_bytes()) == rec["sha256"],
                f"stale page reference {name}",
            )


def finish_files(c, guide, art, p, files):
    for name in c.get("audit_text", []):
        lines = [
            "Series verification",
            f"Case {c['case']['case_id']}",
            f"Profile {p['content_sha256']}",
        ]
        for page in p["pages"]:
            g = next(row for row in p["graphs"] if row["figure"] == page["id"])
            lines.append(
                f"Figure {page['id']}   {g['node_count']} nodes   {len(g['edges'])} edges"
            )
            for rec in page["files"].values():
                lines.append(f"{rec['sha256']}  {rec['path']}")
        lines.append(
            f"Adopted stages {len(p['model_events'])}   Reference events {len(p.get('reference_events', []))}"
        )
        files[name] = ("\n".join(lines) + "\n").encode()
    for name, source in c.get("attachments", {}).items():
        check(
            art and isinstance(source, str),
            "attachment needs an original file in --art",
        )
        raw = under(art, source).read_bytes()
        check(
            raw and Path(name).suffix.lower() == Path(source).suffix.lower(),
            "empty or mismatched attachment",
        )
        if Path(name).suffix.lower() in (".png", ".jpg", ".jpeg"):
            check(
                any(
                    e["sha256"] == digest(raw)
                    for e in list(p["model_events"].values())
                    + p.get("reference_events", [])
                ),
                "no matching model event for image attachment",
            )
        files[name] = raw
    files["result.json"] = json_bytes(expected_result(c, guide))


def from_draft(folder, root, c, guide, art):
    from folio import page_index
    from inspect_series import validate_portable, profile_fingerprint
    from rules import model_records

    p = read_json(under(folder, "profile.json"))
    validate_portable(p)
    check_ledger(p, folder)
    check(read_json(under(folder, "atlas.json")) == p["atlas"], "draft atlas changed")
    pages = {r["id"]: r["files"] for r in p["pages"]}
    check(list(pages) == [r["id"] for r in c["rows"]], "draft page set changed")
    p["reference_events"] = model_records(c["case"], guide, art)
    files = {}
    for r in c["rows"]:
        for ext in ("svg", "png"):
            if ext in r:
                files[r[ext]] = under(folder, pages[r["id"]][ext]["path"]).read_bytes()
    p["pages"] = page_index(c["rows"], files)
    p["content_sha256"] = profile_fingerprint(p)
    validate_portable(p)
    if c["mapping"]:
        files[c["mapping"]] = json_bytes(p["atlas"])
    files[c["config"]] = json_bytes(p)
    finish_files(c, guide, art, p, files)
    return files
