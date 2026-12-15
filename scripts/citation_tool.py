#!/usr/bin/env python3
"""Audit, safely renumber text citations, or export a bibliography with round-trip checks."""
import argparse
from collections import Counter, defaultdict
import json
import re
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

# Also support loading this CLI by file path from an external test runner.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ref_core import (atomic_write_text, distinct, duplicate_candidates, load_json, load_library, normalized_text,
                      read_text, same_path, sha256_file, write_json)
from citation_text import (assign_sites, compress_numbers, first_numbers, heading_info,
                           is_reference_heading, match_reference_labels, scan, sequence_issues)


def read_catalog(paths):
    records, sources, problems, occurrences = [], [], [], Counter()
    for i, path in enumerate(paths):
        try:
            loaded, digest = load_library(path, i, occurrences, problems)
        except (OSError, UnicodeError, ValueError, ET.ParseError, TypeError, IndexError, KeyError) as exc:
            problems.append(dict(type="library_read_failure", path=str(path), error=str(exc)))
            continue
        records.extend(loaded)
        sources.append(dict(role="library", path=str(path), sha256=digest, records=len(loaded)))
    return records, sources, problems


def narrative_citations(text, source, points, notes, records, index):
    """Narrow author-year route. Multi-author groups, suffixes and collisions stay unresolved."""
    by_name=defaultdict(list)
    for row in records:
        if row["normalized_authors"] and row["year"]:
            by_name[row["normalized_authors"][0],row["year"]].append(row)
    lines=text.splitlines()
    remaining=[]
    for note in notes:
        raw=note.get("raw","")
        match=re.fullmatch(r"([A-Za-zÀ-ž一-鿿][A-Za-zÀ-ž一-鿿-]*)\s*[\(（]\s*(\d{4})\s*[\)）]",raw)
        if note["type"]!="author_year_requires_review" or not match:
            remaining.append(note)
            continue
        name, year=match.groups()
        candidates=by_name[normalized_text(name),year]
        line=lines[note["line"]-1]
        prefix=line[:note["column"]-1].rstrip()
        if re.search(r"(?:\band|&|及|与|和|、)$",prefix,re.I) and not prefix.endswith((")","）")):
            remaining.append(note)
            continue
        if (not candidates and name[:1] in {"和","与","及"} and len(name)>=3
                and prefix.endswith((")","）"))):
            candidates=by_name[normalized_text(name[1:]),year]
            raw=raw[1:]
        if (len(candidates)!=1 or len(candidates[0]["authors"])!=1
                or len(index[candidates[0]["input_id"]])!=1):
            note["candidate_record_ids"]=[r["record_id"] for r in candidates]
            remaining.append(note)
            continue
        start=note["column"]-1+len(note["raw"])-len(raw)
        if line[start:start+len(raw)]!=raw:
            remaining.append(note)
            continue
        points.append(dict(source=source,line=note["line"],column=start+1,raw=raw,
                           section=note["section"],style="author_year",keys=[candidates[0]["input_id"]],
                           basis="unique_single_author_year_in_supplied_library"))
    points.sort(key=lambda c:(c["line"],c["column"]))
    return remaining


def inspect_command(args):
    if any(same_path(args.out, p) for p in args.manuscript + args.library):
        raise ValueError("Refusing to overwrite input")
    records, inputs, issues = read_catalog(args.library)
    partial_read = bool(issues)
    key_index = defaultdict(list)
    for row in records:
        key_index[row["input_id"]].append(row["record_id"])
    citations, labels, excluded = [], [], []
    sections = []
    for name in args.manuscript:
        try:
            text = read_text(name)
            points, refs, protected, notes = scan(text, name)
            if args.style=="other":
                notes=narrative_citations(text,name,points,notes,records,key_index)
            inputs.append(dict(role="manuscript", path=name, sha256=sha256_file(name),
                               citations=len(points), reference_labels=len(refs)))
        except (OSError, UnicodeError) as exc:
            issues.append(dict(type="manuscript_read_failure", path=name, error=str(exc)))
            partial_read = True
            continue
        citations.extend(points)
        labels.extend(refs)
        excluded.extend(protected)
        issues.extend(notes)
        sections.append((points, refs))
    assign_sites(citations)
    matches, used, possible, unresolved = [], set(), set(), []
    groups = sections if args.chapter_local else [(citations, labels)]
    for points, refs in groups:
        label_map, details = match_reference_labels(refs, records)
        matches.extend(details)
        if args.style == "numeric":
            issues.extend(sequence_issues(points, refs, label_map))
        by_number = defaultdict(set)
        for match in details:
            by_number[match["number"]].update(match["candidate_record_ids"])
            if match.get("note"):
                issues.append(dict(type="unresolved_reference_label", **match))
        for site in points:
            numeric = site["style"] == "numeric"
            good, uncertain, links = [], set(), []
            for token in site["numbers" if numeric else "keys"]:
                ids = ([label_map[token]] if token in label_map else []) if numeric else key_index.get(token, [])
                if len(ids) == 1:
                    good.extend(ids)
                    links.append(dict(token=token, record_id=ids[0]))
                else:
                    choices = sorted(by_number[token]) if numeric else ids
                    uncertain.update(choices)
                    code = "unresolved_number" if numeric else ("ambiguous_key" if ids else "unresolved_key")
                    issues.append(dict(type=code, citation_id=site["citation_id"], matches=choices,
                                       **{"number" if numeric else "key":token}))
                    unresolved.append(site["citation_id"])
                    links.append(dict(token=token, record_id=None))
            site.update(resolved_record_ids=list(dict.fromkeys(good)),
                        unresolved_candidate_record_ids=sorted(uncertain), links=links)
            used.update(good)
            possible.update(uncertain)
    for key, key_ids in sorted(key_index.items()):
        if len(key_ids) > 1:
            issues.append({"type": "duplicate_input_id", "input_id": key, "record_ids": key_ids})
    for record in records:
        missing_core = [name for name in ("title", "authors", "year") if not record[name]]
        if missing_core:
            issues.append({"type": "missing_core_metadata", "record_id": record["record_id"], "input_id": record["input_id"], "fields": missing_core})
    candidates, large = duplicate_candidates(records)
    for group in large:
        issues.append({"type":"duplicate_candidate_search_truncated", **group})
    for record in records:
        if record["doi"] and not record["doi_syntax_valid"]:
            issues.append(dict(type="invalid_doi_syntax", record_id=record["record_id"], value=record["doi"]))
    unassigned = {r["record_id"] for r in records} - used - possible
    incomplete = partial_read or bool(unresolved) or any(i["type"] in {
        "author_year_requires_review","ambiguous_brackets","invalid_numeric_range",
        "unterminated_protected_block","unparsed_bibliography_line","unresolved_reference_label"
    } for i in issues)
    covered = bool(args.manuscript) and not incomplete
    determination = ("not_applicable: library only" if not args.manuscript else
                     "complete within recognized styles" if covered else "partial: retain all uncertain records")
    status = "failed" if not records else ("partial" if incomplete else "completed")
    report = dict(schema_version="2.0", status=status, inputs=inputs,
                  scope_limit="Text inventory only. Author-year, fields, versions and claim support require review.",
                  counts=dict(references=len(records), citations=len(citations), reference_labels=len(labels),
                              duplicate_candidates=len(candidates), issues=len(issues)),
                  references=records, citations=citations, exclusions=excluded,
                  reference_labels=labels, reference_label_matches=matches,
                  used_record_ids=sorted(used), possible_record_ids=sorted(possible-used),
                  uncited_record_ids=sorted(unassigned) if covered else [],
                  unknown_usage_record_ids=[] if covered else sorted(unassigned),
                  uncited_determination=determination, unresolved_ids=sorted(set(unresolved)),
                  duplicate_candidates=candidates, duplicate_groups=large, issues=issues)
    write_json(args.out, report)
    print(json.dumps(dict(status=status, out=args.out, counts=report["counts"]), ensure_ascii=False))
    return 2 if not records else 0


def load_mapping(path):
    data = load_json(path)
    mapping = data.get("mapping", data) if isinstance(data, dict) else data
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError("Mapping must be a non-empty JSON object or contain a non-empty 'mapping' object")
    result = {}
    for old, new in mapping.items():
        if not str(old).isdigit() or isinstance(new, bool) or not isinstance(new, int) or new < 1:
            raise ValueError("Every mapping must have a positive integer old key and a positive integer new value")
        if int(old) < 1:
            raise ValueError("Old citation numbers must be positive integers")
        if int(old) in result:
            raise ValueError("Multiple mapping keys normalize to the same old number: " + str(old))
        result[int(old)] = new
    return result



def split_eol(line):
    body = line.rstrip("\r\n")
    return body, line[len(body):]


def reorder(lines, refs, mapping, survivors):
    """Move whole entries while leaving separator blank lines and terminal EOL in their slots."""
    groups = defaultdict(list)
    for ref in refs:
        groups[ref["region"]].append(ref)
    for block in reversed(list(groups.values())):
        payload, slots = [], []
        for index, ref in enumerate(block):
            first, stop = ref["line"]-1, ref["end_line"]
            next_start = block[index+1]["line"]-1 if index+1 < len(block) else stop
            entry = lines[first:stop]
            entry[-1], ending = split_eol(entry[-1])
            slots.append(ending + "".join(lines[stop:next_start]))
            target = mapping[ref["number"]]
            if target not in survivors or survivors[target] == ref["number"]:
                payload.append((target, "".join(entry)))
        payload.sort(key=lambda pair: pair[0])
        if not payload:
            raise ValueError("A bibliography region would be empty; consolidate manually")
        slots = slots[:len(payload)-1] + slots[-1:]
        lines[block[0]["line"]-1:block[-1]["end_line"]] = [
            text + sep for (_, text), sep in zip(payload, slots)]


def render(text, points, refs, mapping, survivors):
    lines = text.splitlines(keepends=True)
    edits = defaultdict(list)
    for site in points:
        if site["style"] != "numeric":
            continue
        old, raw = site["numbers"], site["raw"]
        mapped = [mapping[number] for number in old]
        if mapped == old:
            continue
        new = raw[0] + compress_numbers(mapped) + raw[-1]
        edits[site["line"]].append((site["column"]-1, raw, new))
    for ref in refs:
        n, col = ref["line"], ref["column"]-1
        old = lines[n-1][col:col+ref["width"]]
        new = mapping[ref["number"]]
        if new != ref["number"]:
            value = str(new)
            if old[0] in "０１２３４５６７８９":
                value = value.translate(str.maketrans("0123456789", "０１２３４５６７８９"))
            edits[n].append((col, old, value))
    changes = []
    for n, spans in sorted(edits.items()):
        original = line = lines[n-1]
        for col, old, new in sorted(spans, reverse=True):
            if line[col:col+len(old)] != old:
                raise ValueError("Citation span mismatch at line %d" % n)
            line = line[:col] + new + line[col+len(old):]
        changes.append(dict(line=n, before=original.rstrip("\r\n"), after=line.rstrip("\r\n"),
                            eol=split_eol(original)[1]))
        lines[n-1] = line
    reorder(lines, refs, mapping, survivors)
    return "".join(lines), changes


def check_transition(old_sites, new_sites, mapping, old_ids, new_ids, aliases):
    if len(old_sites) != len(new_sites):
        raise ValueError("Citation count changed during remap")
    pairs = []
    for old, new in zip(old_sites, new_sites):
        pair = dict(before_id=old["citation_id"], after_id=new["citation_id"],
                    before=old["raw"], after=new["raw"], source=old["source"],
                    before_line=old["line"], after_line=new["line"])
        if old["style"] != new["style"]:
            raise ValueError("Citation type changed")
        if old["style"] == "numeric":
            if {mapping[n] for n in old["numbers"]} != set(new["numbers"]):
                raise ValueError("Unexpected citation membership after remap")
            if old_ids is not None:
                before = [old_ids[n] for n in old["numbers"]]
                after = [new_ids[n] for n in new["numbers"]]
                if {aliases.get(x, x) for x in before} != set(after):
                    raise ValueError("Citation switched record")
                pair.update(records_before=before, records_after=after)
        elif old["raw"] != new["raw"]:
            raise ValueError("Key citation changed")
        elif old_ids is not None:
            pair.update(records_before=old["key_records"], records_after=old["key_records"])
        pairs.append(pair)
    return pairs


def verify_keys(sites, records):
    by_key = defaultdict(list)
    for record in records:
        by_key[record["input_id"]].append(record["record_id"])
    for site in sites:
        if site["style"] == "numeric":
            continue
        if not site["keys"] or any(len(by_key[k]) != 1 for k in site["keys"]):
            raise ValueError("Unresolved key citation on line %d" % site["line"])
        site["key_records"] = [by_key[k][0] for k in site["keys"]]


def remap_command(args):
    source, target = Path(args.manuscript), Path(args.out)
    auto = args.mapping == "auto"
    protected = [source, target, args.report] + ([] if auto else [args.mapping])
    distinct(protected)
    if any(same_path(p, lib) for p in (target, args.report) for lib in args.library):
        raise ValueError("Cannot overwrite library")
    digest = sha256_file(source)
    bom = source.read_bytes().startswith(b"\xef\xbb\xbf")
    text = read_text(source)
    sites, refs, excluded, notes = scan(text, source)
    assign_sites(sites)
    if any(n["type"] in {"invalid_numeric_range", "unterminated_protected_block"} for n in notes):
        raise ValueError("Unsafe manuscript structure: " + str(notes))
    if len({r["region"] for r in refs}) > 1:
        raise ValueError("Multiple lists: use join for independently numbered chapters")
    order = first_numbers(sites)
    numbers = [r["number"] for r in refs]
    if len(set(numbers)) != len(numbers):
        raise ValueError("Duplicate source labels: disambiguate identities first")
    observed = set(order+numbers)
    if auto:
        if not order or (refs and set(numbers) != set(order)) or notes:
            raise ValueError("Automatic numbering needs unambiguous sites and a closed list")
        mapping, data = {n:i for i,n in enumerate(order,1)}, {}
    else:
        data, mapping = load_json(args.mapping), load_mapping(args.mapping)
        if data.get("input_sha256", digest) != digest:
            raise ValueError("Mapping is bound to a different manuscript snapshot")
    if observed - set(mapping):
        raise ValueError("Missing mapping for " + str(sorted(observed-set(mapping))))
    counts = Counter(mapping[n] for n in observed)
    many = sorted(n for n, count in counts.items() if count > 1)
    survivors = {}
    for new, decision in data.get("merges", {}).items():
        if (not isinstance(decision, dict) or not isinstance(decision.get("reason"), str)
                or not decision["reason"].strip() or type(decision.get("keep_old")) is not int
                or int(new) not in many or decision.get("keep_old") not in numbers
                or mapping[decision["keep_old"]] != int(new)):
            raise ValueError("Invalid or unexplained merge decision")
        survivors[int(new)] = decision["keep_old"]
    records, old_ids, aliases = [], None, {}
    if args.library:
        records, _, errors = read_catalog(args.library)
        verify_keys(sites,records)
        old_ids, _ = match_reference_labels(refs, records)
        if errors or set(old_ids) != observed or set(many) != set(survivors) or notes:
            raise ValueError("Verify all source identities, protected regions and merge decisions before remap")
        indexed = {r["record_id"]:r for r in records}
        for target_number in survivors:
            group = [indexed[old_ids[n]] for n in numbers if mapping[n] == target_number]
            for key in ("doi","pmid","arxiv"):
                if len({r[key] for r in group if r[key]}) > 1:
                    raise ValueError("Resolve conflicting identifiers before consolidation: " + key)
            if len({r["record_id"] for r in group}) > 1:
                decision = data["merges"][str(target_number)]
                if not decision.get("evidence") or not decision.get("reviewed_record_ids") or (
                        set(decision["reviewed_record_ids"]) != {r["record_id"] for r in group}):
                    raise ValueError("Distinct records require group-level evidence and reviewed_record_ids")
        for n in numbers:
            if mapping[n] in survivors:
                aliases[old_ids[n]] = old_ids[survivors[mapping[n]]]
        if any(aliases.get(r,r) != r for site in sites for r in site.get("key_records",[])):
            raise ValueError("A merged record is still cited by key; reconcile keys before numbering")
    result, changes = render(text, sites, refs, mapping, survivors)
    after, final_refs, protected_after, warnings = scan(result, target)
    assign_sites(after)
    if [(e["kind"], e["raw"]) for e in excluded if not any(r["line"] <= e["line"] <= r["end_line"] for r in refs)] != [
            (e["kind"], e["raw"]) for e in protected_after if not any(r["line"] <= e["line"] <= r["end_line"] for r in final_refs)]:
        raise ValueError("A protected region changed")
    expected = sorted(mapping[n] for n in numbers if mapping[n] not in survivors or survivors[mapping[n]] == n)
    if [r["number"] for r in final_refs] != expected:
        raise ValueError("Rebuilt list lost an entry or boundary")
    new_ids, _ = match_reference_labels(final_refs, records)
    if args.library and set(new_ids) != set(expected):
        raise ValueError("Final bibliography is ambiguous")
    pairs = check_transition(sites, after, mapping, old_ids, new_ids, aliases)
    warnings.extend(sequence_issues(after, final_refs, new_ids))
    if set(many) != set(survivors):
        warnings.append(dict(type="merge_decisions_required", targets=many))
    if refs and set(first_numbers(after)) != set(expected):
        warnings.append(dict(type="incomplete_reference_list"))
    if (auto or args.library) and warnings:
        raise ValueError("Final checks failed: " + str(warnings))
    encoding = "utf-8-sig" if bom else "utf-8"
    if sha256_file(source) != digest:
        raise ValueError("Manuscript changed during processing")
    atomic_write_text(target, result, encoding)
    if target.read_bytes() != result.encode(encoding):
        raise ValueError("Read-back bytes differ from approved edits")
    status = "partial" if warnings else "completed"
    write_json(args.report, dict(schema_version="2.0", status=status, input=str(source), input_sha256=digest,
               output=str(target), output_sha256=sha256_file(target), mapping=mapping, observed_numbers=sorted(observed),
               unused_mapping_keys=sorted(set(mapping)-observed), many_to_one_targets=many,
               merges=data.get("merges", {}), references_before=numbers, references_after=expected,
               changed_lines=len(changes), changes=changes, citation_transitions=pairs, exclusions=excluded,
               identity_checked=bool(args.library), warnings=warnings, utf8_bom_preserved=bom))
    print(json.dumps(dict(status=status, identity_checked=bool(args.library), out=str(target), report=args.report)))
    return 0


def conversion_command(args):
    from convert_refs import convert
    return convert(args, read_catalog)


def join_command(args):
    """Consolidate independent, terminal chapter lists by verified library identity."""
    distinct([*args.manuscript, args.out, args.report, *args.library])
    records, sources, problems = read_catalog(args.library)
    if problems:
        raise ValueError("Repair libraries before joining chapters")
    texts, entries, global_ids, transitions, local_maps = [], {}, {}, [], []
    ending = None
    for chapter in args.manuscript:
        text = read_text(chapter)
        points, refs, _, notes = scan(text, chapter)
        verify_keys(points,records)
        assign_sites(points)
        by_label, _ = match_reference_labels(refs, records)
        if (notes or not refs or len({r["region"] for r in refs}) != 1
                or set(first_numbers(points)) != set(by_label) or len(by_label) != len(refs)):
            raise ValueError("Chapter requires one closed, unambiguous list: " + chapter)
        lines = text.splitlines(keepends=True)
        if "".join(lines[refs[-1]["end_line"]:]).strip():
            raise ValueError("Only terminal reference lists are supported")
        idx = refs[0]["line"]-2
        while idx >= 0 and not lines[idx].strip():
            idx -= 1
        if idx < 0:
            raise ValueError("Missing bibliography heading")
        heading = heading_info(lines[idx])
        if not is_reference_heading(heading[1] if heading else lines[idx].strip()):
            raise ValueError("Cannot isolate chapter bibliography")
        if ending is None:
            ending = split_eol(lines[idx])[1] or "\n"
            title = lines[idx]
        mapping = {}
        for number in first_numbers(points):
            rid = by_label[number]
            mapping[number] = global_ids.setdefault(rid, len(global_ids)+1)
        for ref in refs:
            n = ref["number"]
            block = "".join(lines[ref["line"]-1:ref["end_line"]])
            col = ref["column"]-1
            block = block[:col]+str(mapping[n])+block[col+ref["width"]:]
            rid = by_label[n]
            if rid in entries and entries[rid].strip()!=block.strip():
                raise ValueError("Conflicting chapter labels for one work; reconcile metadata first")
            entries[rid] = block
        body, changes = render("".join(lines[:idx]), points, [], mapping, {})
        texts.append(body)
        transitions.append((points,mapping,by_label))
        local_maps.append(dict(source=chapter,input_sha256=sha256_file(chapter),mapping=mapping,changes=changes))
    output = ending.join(texts)+ending+title+"".join(entries[r].rstrip("\r\n")+ending for r in global_ids)
    final, labels, _, notes = scan(output, args.out)
    assign_sites(final)
    ids, _ = match_reference_labels(labels, records)
    if (notes or sequence_issues(final, labels, ids) or
            ids != {num:rid for rid,num in global_ids.items()} or len(final)!=sum(len(t[0]) for t in transitions)):
        raise ValueError("Joint list failed final consistency checks")
    assign_sites([site for points, _, _ in transitions for site in points])
    offset = 0
    for info, (points,mapping,by_label) in zip(local_maps,transitions):
        info["citation_transitions"] = check_transition(points, final[offset:offset+len(points)],mapping,by_label,ids,{})
        offset += len(points)
    atomic_write_text(args.out,output)
    if read_text(args.out)!=output:
        raise ValueError("Joint output changed")
    write_json(args.report,dict(status="completed",libraries=sources,chapters=local_maps,identities=global_ids,
                                output=args.out,output_sha256=sha256_file(args.out)))
    print(json.dumps(dict(status="completed", chapters=len(texts),references=len(global_ids))))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    inspect_parser = subparsers.add_parser("inspect", help="Inventory citations, references, issues, and duplicate candidates")
    inspect_parser.add_argument("--manuscript", action="append", default=[], help="UTF-8 Markdown/text manuscript; repeatable")
    inspect_parser.add_argument("--library", action="append", required=True, help="BibTeX, RIS, EndNote XML, or JSON library; repeatable")
    inspect_parser.add_argument("--out", required=True, help="Audit JSON output")
    inspect_parser.add_argument("--chapter-local", action="store_true", help="Each manuscript has an independent list")
    inspect_parser.add_argument("--style", choices=["numeric","other"], default="numeric")
    inspect_parser.set_defaults(function=inspect_command)
    remap_parser = subparsers.add_parser("remap", help="Apply an explicit numeric citation map without overwriting input")
    remap_parser.add_argument("--manuscript", required=True, help="UTF-8 Markdown/text manuscript")
    remap_parser.add_argument("--mapping", required=True, help="JSON old-to-new number mapping, or auto")
    remap_parser.add_argument("--out", required=True, help="Distinct revised manuscript path")
    remap_parser.add_argument("--report", required=True, help="Change report JSON")
    remap_parser.add_argument("--library", action="append", default=[], help="Require record-level identity verification")
    remap_parser.set_defaults(function=remap_command)
    job = subparsers.add_parser("join", help="Combine chapters with independent terminal lists")
    job.add_argument("--manuscript", action="append", required=True)
    job.add_argument("--library", action="append", required=True)
    job.add_argument("--out", required=True)
    job.add_argument("--report", required=True)
    job.set_defaults(function=join_command)
    convert = subparsers.add_parser("convert", help="Export and compare core fields by record ID")
    convert.add_argument("--library", action="append", required=True)
    convert.add_argument("--expected", help="Independent JSON of expected fields by input key")
    convert.add_argument("--out", required=True)
    convert.add_argument("--report", required=True)
    convert.set_defaults(function=conversion_command)
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    try:
        return args.function(args)
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, AttributeError, IndexError, ET.ParseError) as error:
        print("citation_tool: " + str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
