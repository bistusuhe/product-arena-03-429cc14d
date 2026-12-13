"""Generate and check evidence rows, never infer semantic support from metadata."""
import argparse
import json
from pathlib import Path
from ref_core import load_json, sha256_file, read_text, write_json, distinct

ACTIONS = ("citation_placement", "numbering_cross_references", "deduplication",
           "format_conversion", "source_verification", "claim_reference_consistency")
RELATIONS = {"supported": {"direct"}, "partially_supported": {"partial"},
             "not_supported": {"out_of_scope", "contradicted", "no_support"},
             "not_verifiable": {"unavailable", "insufficient"}}


def pairs(audit):
    return {(c["citation_id"], rid) for c in audit["citations"] for rid in c["resolved_record_ids"]}


def template(audit, case_id):
    sites = {c["citation_id"]: c for c in audit["citations"]}
    rows = [dict(claim_id="", citation_id=cid, record_id=rid, support="", relation="", reason="",
                 evidence=[], anchor={k:sites[cid][k] for k in ("source","line","column","raw")})
            for cid, rid in sorted(pairs(audit))]
    actions = {key:dict(status="partial", scope_count=0, processed_count=0, unresolved_ids=[], reason="")
               for key in ACTIONS}
    actions[ACTIONS[-1]].update(scope_count=len(rows), unresolved_ids=[s+"/"+r for s,r in sorted(pairs(audit))])
    return dict(case_id=case_id, input_snapshots=audit["inputs"], actions=actions,
                claims=[], checks=rows, source_checks=[], changes=[], uncertainties=[])


def validate(audit, mapping, case_id, errors, warnings, input_dir, output_dir, status):
    def fail(message, **context):
        errors.append(dict(path="citation_map", error=message, **context))

    if mapping["case_id"] != case_id:
        fail("evidence_case_id_mismatch")
    expected = pairs(audit)
    catalog = {r["record_id"]:r for r in audit["references"]}
    sites = {c["citation_id"]:c for c in audit["citations"]}
    actions = mapping["actions"]
    for key in ACTIONS:
        action = actions[key]
        state = action["status"]
        n, done = action["scope_count"], action["processed_count"]
        pending = action["unresolved_ids"]
        if (type(n) is not int or type(done) is not int or not 0 <= done <= n
                or len(set(pending)) != n-done or len(pending) != len(set(pending))):
            fail("coverage_count_mismatch", action=key)
        if state not in {"completed","partial","blocked","not_applicable"}:
            fail("invalid_action_status", action=key)
        if state != "completed" and not action.get("reason","").strip():
            fail("missing_action_reason", action=key)
        if (state == "completed" and pending) or (state == "not_applicable" and n):
            fail("inconsistent_action", action=key)
        if status == "completed" and state in {"blocked","partial"} and action.get("required",True):
            fail("incomplete_required_action", action=key)
    action = actions[ACTIONS[-1]]
    checks = mapping["checks"]
    covered, planned, actual, claims = set(), set(), set(), set()
    for claim in mapping["claims"]:
        qid = claim["claim_id"]
        if not qid or qid in claims or not claim["text"].strip():
            fail("invalid_claim", claim_id=qid)
        claims.add(qid)
        if not claim["links"] and not claim.get("reason"):
            fail("unreferenced_claim_needs_disposition", claim_id=qid)
        for link in claim["links"]:
            key = (qid, link["citation_id"], link["record_id"])
            if key in planned or key[1:] not in expected:
                fail("invalid_claim_link", link=key)
            planned.add(key)
    if action["status"] == "completed":
        if {x[1:] for x in planned} != expected or audit.get("unresolved_ids"):
            fail("incomplete_citation_coverage")
        if audit["status"] != "completed":
            warnings.append(dict(path="audit", warning="incomplete_parse_requires_manual_reconciliation"))
    if action["status"] == "not_applicable" and expected:
        warnings.append(dict(path="claims", warning="review_excluded_semantic_checks"))
    if action["scope_count"] != len(planned) or action["processed_count"] != len(checks):
        fail("pair_count_mismatch")
    texts, hashes = {}, {}
    if mapping.get("input_snapshots") != audit["inputs"]:
        fail("snapshot_list_differs_from_audit")
    for item in audit["inputs"]:
        path = Path(item["path"])
        if not path.is_absolute() and not path.is_file():
            path = input_dir/path
        if not path.is_file() or item["sha256"] != sha256_file(path):
            fail("audit_snapshot_mismatch", source=str(path))
    for row in checks:
        key = (row["claim_id"], row["citation_id"], row["record_id"])
        if key in actual or key not in planned or key[1] not in sites or key[2] not in catalog:
            fail("unexpected_or_duplicate_check", link=key)
            continue
        if any(row.get("anchor",{}).get(k) != sites[key[1]][k]
               for k in ("source","line","column","raw")):
            fail("citation_anchor_mismatch", link=key)
        actual.add(key)
        covered.add(key[2])
        if row.get("relation") not in RELATIONS.get(row["support"],set()) or not row["reason"].strip():
            fail("invalid_support_or_reason", link=key)
        if row["support"] == "partially_supported" and not row.get("uncovered","").strip():
            fail("missing_uncovered_part", link=key)
        if row["support"] != "not_verifiable" and not row["evidence"]:
            fail("missing_evidence", link=key)
        for ev in row["evidence"]:
            if not ev.get("locator") or not ev.get("excerpt","").strip():
                fail("missing_locator_or_excerpt", link=key)
                continue
            path = Path(ev["source_artifact"])
            if not path.is_absolute():
                path = (input_dir/path if (input_dir/path).is_file() else output_dir/path)
            if not path.is_file():
                fail("missing_evidence_file", source=str(path))
                continue
            if path not in hashes:
                hashes[path] = sha256_file(path)
            if ev.get("sha256") and hashes[path] != ev["sha256"]:
                fail("evidence_hash_mismatch", source=str(path))
            record = catalog[key[2]]
            if hashes[path] == record["source_sha256"]:
                raw = json.dumps(record["original_fields"],ensure_ascii=False)
                if json.dumps(ev["excerpt"],ensure_ascii=False)[1:-1] not in raw:
                    fail("excerpt_not_in_cited_record",link=key)
            if path.suffix.lower() in {".pdf",".docx",".png",".jpg",".jpeg",".pptx"}:
                warnings.append(dict(path=str(path),warning="verify_rendered_locator_manually",link=key))
                continue
            if path not in texts:
                texts[path] = read_text(path)
            location = texts[path]
            if "line" in ev:
                lines = location.splitlines()
                if type(ev["line"]) is not int or not 1 <= ev["line"] <= len(lines):
                    fail("invalid_evidence_line", link=key)
                    continue
                location = lines[ev["line"]-1]
            if ev["excerpt"] not in location:
                fail("excerpt_not_found", link=key)
    if action["status"] == "completed" and actual != planned:
        fail("missing_planned_checks")
    if action["status"] in {"partial","blocked"}:
        missing = {"/".join(key) for key in planned-actual}
        if set(action["unresolved_ids"]) != missing:
            fail("unresolved_pair_ids_mismatch")
    if action["status"] == "not_applicable" and checks:
        fail("checks_outside_scope")
    checked = set()
    for item in mapping.get("source_checks",[]):
        rid = item["record_id"]
        if (rid not in catalog or rid in checked or not all(item.get(x) for x in
                ("identity","metadata","method","locator"))):
            fail("invalid_source_check", record_id=rid)
        checked.add(rid)
    source_action = actions["source_verification"]
    if (len(checked) != source_action["processed_count"] or
            (source_action["status"] == "completed" and not covered <= checked)):
        fail("source_check_count_or_scope_mismatch")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", required=True)
    parser.add_argument("--case", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    distinct([args.audit, args.case, args.out])
    if Path(args.out).exists():
        parser.error("Choose a new path; existing evidence must be retained")
    write_json(args.out, template(load_json(args.audit), load_json(args.case)["case_id"]))
