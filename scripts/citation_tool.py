#!/usr/bin/env python3
"""Deterministic citation inventory and explicit numeric remapping.

Standard library only. The inspect command never merges records or edits inputs.
The remap command requires an explicit old-to-new map and a distinct output path.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path


DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$", re.I)
NUMERIC_RE = re.compile(r"([\[\［])(\d+(?:\s*(?:[-–—,，;；])\s*\d+)*)([\]\］])")
PANDOC_RE = re.compile(r"\[([^\]\n]*@[A-Za-z0-9_:.#$%&+?<>~/-]+[^\]\n]*)\]")
AT_KEY_RE = re.compile(r"@([A-Za-z0-9_:.#$%&+?<>~/-]+)")
LATEX_CITE_RE = re.compile(
    r"\\cite[A-Za-z]*\*?(?:\[[^\]]*\]){0,2}\{([^}]*)\}"
)
REF_LABEL_RE = re.compile(r"^\s*(?:\[(\d+)\]|(\d+)[.、\)])\s+(\S.*)$")
RANGE_RE = re.compile(r"^(\d+)\s*[-–—]\s*(\d+)$")
REFERENCE_HEADINGS = {
    "references", "reference", "bibliography", "referencelist",
    "参考文献", "参考文献列表", "引用文献", "文献列表",
}


def same_path(first, second):
    if Path(first).resolve() == Path(second).resolve():
        return True
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def reject_duplicate_json_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key: " + key)
        result[key] = value
    return result


def load_json(path):
    return json.loads(read_text(path), object_pairs_hook=reject_duplicate_json_keys)


def heading_info(line):
    stripped = line.lstrip()
    markdown = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", stripped)
    if markdown:
        return len(markdown.group(1)), markdown.group(2).strip()
    latex = re.match(r"^\\(section|subsection|subsubsection)\*?\{([^}]*)\}", stripped)
    if latex:
        level = {"section": 1, "subsection": 2, "subsubsection": 3}[latex.group(1)]
        return level, latex.group(2).strip()
    return None


def is_reference_heading(title):
    normalized = unicodedata.normalize("NFKC", title).casefold()
    normalized = "".join(char for char in normalized if char.isalnum())
    return normalized in REFERENCE_HEADINGS


def read_text(path):
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        return handle.read()


def atomic_write_text(path, text, encoding="utf-8"):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding=encoding, newline="", dir=str(target.parent), prefix=target.name + ".", suffix=".tmp", delete=False) as handle:
            temporary = handle.name
            handle.write(text)
        os.replace(temporary, target)
    except Exception:
        if temporary:
            try:
                os.unlink(temporary)
            except OSError:
                pass
        raise


def write_json(path, data):
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    atomic_write_text(path, text, "utf-8")


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def plain(value):
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "; ".join(plain(item) for item in value if plain(item))
    if isinstance(value, dict):
        return plain(value.get("name") or value.get("literal") or "")
    return str(value).strip()


def normalized_text(value):
    value = plain(value)
    value = re.sub(r"\\[A-Za-z]+\*?(?:\s|$)", " ", value)
    value = value.replace("{", "").replace("}", "")
    value = unicodedata.normalize("NFKC", value).casefold()
    return "".join(char for char in value if char.isalnum())


def normalized_doi(value):
    doi = plain(value).strip().strip("{}<>")
    doi = re.sub(r"^doi\s*:\s*", "", doi, flags=re.I)
    doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi, flags=re.I)
    doi = doi.rstrip(".,;，。；").strip().lower()
    return doi


def normalized_author(value):
    author = normalized_text(value)
    if not author:
        return ""
    raw = plain(value).replace("{", "").replace("}", "").strip()
    if "," in raw:
        raw = raw.split(",", 1)[0]
    elif re.fullmatch(r"[\w\-]+(?:\s+[\w\-]+)+", raw, re.U):
        raw = raw.split()[-1]
    return normalized_text(raw) or author


def normalized_full_author(value):
    raw = plain(value).replace("{", "").replace("}", "").strip()
    if "," in raw:
        parts = [part.strip() for part in raw.split(",")]
        raw = " ".join(part for part in parts[1:] + parts[:1] if part)
    return normalized_text(raw)


def split_authors(value):
    if isinstance(value, list):
        return [plain(item) for item in value if plain(item)]
    raw = plain(value)
    if not raw:
        return []
    parts = []
    depth = 0
    start = 0
    position = 0
    while position < len(raw):
        char = raw[position]
        if char == "{" and (position == 0 or raw[position - 1] != "\\"):
            depth += 1
        elif char == "}" and (position == 0 or raw[position - 1] != "\\"):
            depth = max(0, depth - 1)
        elif depth == 0:
            match = re.match(r"\s+and\s+", raw[position:], re.I)
            if match:
                parts.append(raw[start:position].strip())
                position += len(match.group(0))
                start = position
                continue
        position += 1
    parts.append(raw[start:].strip())
    if len(parts) > 1:
        return [part for part in parts if part]
    if ";" in raw:
        return [part.strip() for part in raw.split(";") if part.strip()]
    return [raw]


def year_of(value):
    match = re.search(r"(?:18|19|20|21)\d{2}", plain(value))
    return match.group(0) if match else ""


def balanced_entry(text, start):
    opener = text[start]
    closer = "}" if opener == "{" else ")"
    depth = 0
    quoted = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char == '"' and depth == 1:
            quoted = not quoted
        if quoted:
            continue
        if char == opener:
            depth += 1
        elif char == closer:
            depth -= 1
            if depth == 0:
                return text[start + 1:index], index + 1
    raise ValueError("Unclosed BibTeX entry")


def bib_value(text, position):
    while position < len(text) and text[position].isspace():
        position += 1
    if position >= len(text):
        raise ValueError("Missing BibTeX field value")
    if text[position] == "{":
        depth = 0
        for index in range(position, len(text)):
            if text[index] == "{" and (index == 0 or text[index - 1] != "\\"):
                depth += 1
            elif text[index] == "}" and (index == 0 or text[index - 1] != "\\"):
                depth -= 1
                if depth == 0:
                    return text[position + 1:index], index + 1
        raise ValueError("Unclosed BibTeX field")
    if text[position] == '"':
        index = position + 1
        while index < len(text):
            if text[index] == '"' and text[index - 1] != "\\":
                return text[position + 1:index], index + 1
            index += 1
        raise ValueError("Unclosed quoted BibTeX field")
    match = re.match(r"[^,\s]+", text[position:])
    if not match:
        raise ValueError("Invalid BibTeX field value")
    return match.group(0), position + len(match.group(0))


def parse_bibtex(text):
    records = []
    cursor = 0
    while True:
        match = re.search(r"@([A-Za-z]+)\s*([{(])", text[cursor:])
        if not match:
            break
        entry_type = match.group(1).lower()
        opener_at = cursor + match.start(2)
        body, end = balanced_entry(text, opener_at)
        cursor = end
        if entry_type in {"comment", "string", "preamble"}:
            continue
        comma = body.find(",")
        if comma < 0:
            raise ValueError("BibTeX entry has no citation key")
        key = body[:comma].strip()
        fields = {}
        position = comma + 1
        while position < len(body):
            while position < len(body) and (body[position].isspace() or body[position] == ","):
                position += 1
            if position >= len(body):
                break
            name_match = re.match(r"[A-Za-z][A-Za-z0-9_\-]*", body[position:])
            if not name_match:
                raise ValueError("Invalid BibTeX field name in entry " + key)
            name = name_match.group(0).lower()
            position += len(name_match.group(0))
            while position < len(body) and body[position].isspace():
                position += 1
            if position >= len(body) or body[position] != "=":
                raise ValueError("Missing '=' in BibTeX entry " + key)
            value, position = bib_value(body, position + 1)
            if name in fields:
                raise ValueError("Duplicate BibTeX field '" + name + "' in entry " + key)
            fields[name] = value
        records.append({"entrytype": entry_type, "id": key, "fields": fields})
    return records


def parse_ris(text):
    records = []
    fields = {}
    last_tag = None
    for line in text.splitlines():
        match = re.match(r"^([A-Z][A-Z0-9])  - ?(.*)$", line)
        if match:
            tag, value = match.groups()
            if tag == "TY":
                if fields:
                    raise ValueError("RIS record is missing an ER terminator before the next TY")
                fields = {}
            fields.setdefault(tag, []).append(value.strip())
            last_tag = tag
            if tag == "ER":
                records.append({"entrytype": plain(fields.get("TY")), "id": plain(fields.get("ID")), "fields": fields})
                fields = {}
                last_tag = None
        elif last_tag and fields.get(last_tag) and line.strip():
            fields[last_tag][-1] += " " + line.strip()
    if fields:
        raise ValueError("RIS record is missing an ER terminator")
    return records


def xml_text(node, path):
    child = node.find(path)
    return plain("".join(child.itertext())) if child is not None else ""


def parse_endnote(path):
    root = ET.parse(path).getroot()
    records = []
    for record in root.findall(".//record"):
        authors = [plain("".join(node.itertext())) for node in record.findall("./contributors/authors/author") if plain("".join(node.itertext()))]
        fields = {
            "title": xml_text(record, "./titles/title"),
            "author": authors,
            "year": xml_text(record, "./dates/year"),
            "journal": xml_text(record, "./periodical/full-title"),
            "volume": xml_text(record, "./volume"),
            "issue": xml_text(record, "./number"),
            "pages": xml_text(record, "./pages"),
            "doi": xml_text(record, "./electronic-resource-num"),
            "publisher": xml_text(record, "./publisher"),
        }
        records.append({"entrytype": xml_text(record, "./ref-type"), "id": "", "fields": fields})
    return records


def csl_authors(value):
    authors = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                name = plain(item.get("literal") or item.get("name"))
                if not name:
                    name = " ".join(plain(item.get(key)) for key in ("given", "family") if plain(item.get(key)))
                if name:
                    authors.append(name)
            elif plain(item):
                authors.append(plain(item))
    elif plain(value):
        authors = split_authors(value)
    return authors


def parse_json_library(data):
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        items = None
        for key in ("references", "items", "entries", "records"):
            if isinstance(data.get(key), list):
                items = data[key]
                break
        if items is None:
            record_keys = {"title", "DOI", "doi", "author", "authors", "year", "issued"}
            if record_keys.intersection(data):
                items = [data]
            else:
                items = []
                for key, value in data.items():
                    if isinstance(value, dict):
                        item = dict(value)
                        item.setdefault("id", key)
                        items.append(item)
    else:
        raise ValueError("JSON library must be an object or array")
    records = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Every JSON reference must be an object")
        records.append({"entrytype": plain(item.get("type", item.get("entrytype", ""))), "id": plain(item.get("id", item.get("key", ""))), "fields": dict(item)})
    return records


def field(fields, *names):
    for name in names:
        value = fields.get(name)
        if isinstance(value, list):
            value = value[0] if value else ""
        if plain(value):
            return plain(value)
    return ""


def canonical_record(raw, source, source_hash, index, library_index):
    fields = raw.get("fields", {})
    entrytype = plain(raw.get("entrytype"))
    record_id = "R" + sha256_bytes((str(library_index) + "\0" + source_hash + "\0" + str(index)).encode())[:12]
    input_id = plain(raw.get("id")) or record_id
    if set(fields) and all(isinstance(key, str) and re.fullmatch(r"[A-Z][A-Z0-9]", key) for key in fields):
        authors = fields.get("AU", []) + fields.get("A1", [])
        title = field(fields, "TI", "T1")
        year = year_of(field(fields, "PY", "Y1", "DA"))
        journal = field(fields, "JO", "JF", "T2")
        doi = field(fields, "DO")
        volume = field(fields, "VL")
        issue = field(fields, "IS")
        start = field(fields, "SP")
        end = field(fields, "EP")
        pages = start + ("-" + end if end else "")
        entrytype = field(fields, "TY") or entrytype
        publisher = field(fields, "PB")
        extra = dict(fields)
    else:
        authors = csl_authors(fields.get("author", fields.get("authors", "")))
        title = field(fields, "title", "TI", "T1")
        year_value = field(fields, "year", "date", "PY", "Y1")
        if not year_value and isinstance(fields.get("issued"), dict):
            date_parts = fields["issued"].get("date-parts", [])
            if date_parts and date_parts[0]:
                year_value = plain(date_parts[0][0])
        elif not year_value:
            year_value = plain(fields.get("issued"))
        year = year_of(year_value)
        journal = field(fields, "journal", "journaltitle", "container-title", "booktitle", "venue", "JO", "JF")
        doi = field(fields, "doi", "DOI", "DO")
        volume = field(fields, "volume", "VL")
        issue = field(fields, "number", "issue", "IS")
        pages = field(fields, "pages", "page", "SP")
        publisher = field(fields, "publisher", "PB")
        extra = dict(fields)
    doi = normalized_doi(doi)
    canonical_values = {
        "title": title,
        "authors": authors,
        "year": year,
        "venue": journal,
        "volume": volume,
        "issue": issue,
        "pages": pages,
        "doi": doi,
        "publisher": publisher,
    }
    empty_fields = [name for name, value in canonical_values.items() if not value]
    return {
        "record_id": record_id,
        "input_id": input_id,
        "source": str(source),
        "source_sha256": source_hash,
        "library_index": library_index,
        "source_index": index,
        "entrytype": entrytype,
        "title": title,
        "authors": authors,
        "year": year,
        "venue": journal,
        "volume": volume,
        "issue": issue,
        "pages": pages,
        "doi": doi,
        "doi_syntax_valid": bool(doi and DOI_RE.match(doi)),
        "publisher": publisher,
        "empty_fields": empty_fields,
        "normalized_title": normalized_text(title),
        "normalized_authors": [normalized_author(author) for author in authors],
        "normalized_authors_full": [normalized_full_author(author) for author in authors],
        "original_fields": extra,
    }


def load_library(path, library_index):
    source = Path(path)
    digest = sha256_file(source)
    suffix = source.suffix.lower()
    if suffix in {".bib", ".bibtex"}:
        raw_records = parse_bibtex(read_text(source))
    elif suffix == ".ris":
        raw_records = parse_ris(read_text(source))
    elif suffix == ".xml":
        raw_records = parse_endnote(source)
    elif suffix == ".json":
        raw_records = parse_json_library(load_json(source))
    else:
        head = read_text(source).lstrip()
        if head.startswith("@"):
            raw_records = parse_bibtex(head)
        elif head.startswith("{") or head.startswith("["):
            raw_records = parse_json_library(json.loads(head, object_pairs_hook=reject_duplicate_json_keys))
        elif head.startswith("TY  -"):
            raw_records = parse_ris(head)
        else:
            raise ValueError("Unsupported library format: " + str(source))
    return [canonical_record(raw, str(source), digest, index, library_index) for index, raw in enumerate(raw_records)], digest


def numeric_parts(content):
    numbers = []
    for token in re.split(r"[,，;；]", content):
        token = token.strip()
        range_match = RANGE_RE.match(token)
        if range_match:
            start, end = map(int, range_match.groups())
            if end < start or end - start > 1000:
                raise ValueError("Invalid or excessive numeric citation range: " + token)
            numbers.extend(range(start, end + 1))
        elif token.isdigit():
            numbers.append(int(token))
        else:
            raise ValueError("Invalid numeric citation: " + content)
    return numbers


def compress_numbers(numbers):
    ordered = sorted(set(numbers))
    groups = []
    index = 0
    while index < len(ordered):
        end = index
        while end + 1 < len(ordered) and ordered[end + 1] == ordered[end] + 1:
            end += 1
        length = end - index + 1
        if length >= 3:
            groups.append(str(ordered[index]) + "-" + str(ordered[end]))
        else:
            groups.extend(str(number) for number in ordered[index:end + 1])
        index = end + 1
    return ", ".join(groups)


def manuscript_citations(text, source):
    citations = []
    labels = []
    section = ""
    fenced = False
    fence_marker = ""
    reference_level = None
    for line_number, line in enumerate(text.splitlines(), 1):
        stripped = line.lstrip()
        fence = re.match(r"^(```+|~~~+)", stripped)
        if fence:
            marker = fence.group(1)[0] * 3
            if not fenced:
                fenced = True
                fence_marker = marker
            elif stripped.startswith(fence_marker):
                fenced = False
            continue
        if fenced:
            continue
        if re.match(r"^\\begin\{thebibliography\}", stripped):
            reference_level = 0
        elif re.match(r"^\\end\{thebibliography\}", stripped):
            reference_level = None
        heading = heading_info(line)
        if heading:
            level, section = heading
            if is_reference_heading(section):
                reference_level = level
            elif reference_level is not None and level <= reference_level:
                reference_level = None
        in_references = reference_level is not None
        label = REF_LABEL_RE.match(line) if in_references else None
        label_prefix = re.match(r"^\s*(?:\[\d+\]|\d+[.、\)])\s+", line) if in_references else None
        if label:
            labels.append({"source": str(source), "number": int(label.group(1) or label.group(2)), "line": line_number, "text": label.group(3)})
        occupied = []
        for match in LATEX_CITE_RE.finditer(line):
            keys = [key.strip() for key in match.group(1).split(",") if key.strip()]
            citations.append({"citation_id": "", "source": str(source), "style": "latex", "raw": match.group(0), "line": line_number, "column": match.start() + 1, "section": section, "keys": keys})
            occupied.append(match.span())
        for match in PANDOC_RE.finditer(line):
            if any(start < match.end() and end > match.start() for start, end in occupied):
                continue
            keys = AT_KEY_RE.findall(match.group(1))
            citations.append({"citation_id": "", "source": str(source), "style": "pandoc", "raw": match.group(0), "line": line_number, "column": match.start() + 1, "section": section, "keys": keys})
        for match in NUMERIC_RE.finditer(line):
            if label_prefix and match.start() < label_prefix.end():
                continue
            if any(start < match.end() and end > match.start() for start, end in occupied):
                continue
            numbers = numeric_parts(match.group(2))
            citations.append({"citation_id": "", "source": str(source), "style": "numeric", "raw": match.group(0), "line": line_number, "column": match.start() + 1, "section": section, "numbers": numbers})
    return citations, labels


def match_reference_labels(labels, records):
    """Resolve only nonduplicated labels with a unique normalized-title match."""
    label_map = {}
    matches_by_line = []
    label_counts = defaultdict(int)
    for label in labels:
        label_counts[label["number"]] += 1
    for label in labels:
        haystack = normalized_text(label["text"])
        matches = [record for record in records if record["normalized_title"] and record["normalized_title"] in haystack]
        record_ids = sorted({record["record_id"] for record in matches})
        duplicate_label = label_counts[label["number"]] > 1
        matches_by_line.append({"source": label["source"], "line": label["line"], "number": label["number"], "record_ids": record_ids, "duplicate_label": duplicate_label})
        if len(record_ids) == 1 and not duplicate_label:
            label_map[label["number"]] = record_ids[0]
    return label_map, matches_by_line


def candidate_conflicts(left, right):
    conflicts = []
    comparisons = [
        ("title", normalized_text(left["title"]), normalized_text(right["title"])),
        ("authors", left["normalized_authors_full"], right["normalized_authors_full"]),
        ("year", left["year"], right["year"]),
        ("doi", left["doi"], right["doi"]),
        ("venue", normalized_text(left["venue"]), normalized_text(right["venue"])),
        ("volume", normalized_text(left["volume"]), normalized_text(right["volume"])),
        ("issue", normalized_text(left["issue"]), normalized_text(right["issue"])),
        ("pages", normalized_text(left["pages"]), normalized_text(right["pages"])),
    ]
    for name, first, second in comparisons:
        if first and second and first != second:
            values = [left["authors"], right["authors"]] if name == "authors" else [left.get(name, ""), right.get(name, "")]
            conflicts.append({"field": name, "values": values})
    return conflicts


def candidate_field_gaps(left, right):
    gaps = []
    for name in ("title", "authors", "year", "venue", "volume", "issue", "pages", "doi", "publisher"):
        left_present = bool(left.get(name))
        right_present = bool(right.get(name))
        if left_present != right_present:
            gaps.append({"field": name, "present_in": [left["record_id"] if left_present else right["record_id"]]})
    return gaps


def duplicate_candidates(records):
    pairs = {}
    truncated_groups = []

    def add(first, second, basis):
        key = tuple(sorted((first["record_id"], second["record_id"])))
        pairs.setdefault(key, {"records": (first, second), "basis": set()})["basis"].add(basis)

    by_doi = defaultdict(list)
    by_title = defaultdict(list)
    by_author_year = defaultdict(list)
    for record in records:
        if record["doi"] and record["doi_syntax_valid"]:
            by_doi[record["doi"]].append(record)
        if record["normalized_title"]:
            by_title[record["normalized_title"]].append(record)
        if record["normalized_authors"] and record["year"]:
            by_author_year[(record["normalized_authors"][0], record["year"])].append(record)
    for group in by_doi.values():
        for index, first in enumerate(group):
            for second in group[index + 1:]:
                add(first, second, "exact_normalized_doi")
    for group in by_title.values():
        for index, first in enumerate(group):
            for second in group[index + 1:]:
                add(first, second, "exact_normalized_title")
    for group_key, group in by_author_year.items():
        if len(group) > 100:
            truncated_groups.append({"first_author": group_key[0], "year": group_key[1], "records": len(group), "limit": 100})
            continue
        for index, first in enumerate(group):
            for second in group[index + 1:]:
                if first["normalized_title"] and second["normalized_title"] and first["normalized_title"] != second["normalized_title"]:
                    ratio = SequenceMatcher(None, first["normalized_title"], second["normalized_title"]).ratio()
                    if ratio >= 0.96:
                        add(first, second, "high_title_similarity_same_first_author_year")
    output = []
    for (left_id, right_id), value in sorted(pairs.items()):
        left, right = value["records"]
        basis = sorted(value["basis"])
        conflicts = candidate_conflicts(left, right)
        same_authors = bool(left["normalized_authors_full"] and left["normalized_authors_full"] == right["normalized_authors_full"])
        same_year = bool(left["year"] and left["year"] == right["year"])
        if "exact_normalized_doi" in basis:
            decision = "merge"
            confidence = "high"
        elif "exact_normalized_title" in basis and same_authors and same_year:
            decision = "merge"
            confidence = "high"
        else:
            decision = "needs_review"
            confidence = "medium"
        if conflicts:
            if decision == "merge" and "exact_normalized_doi" not in basis:
                decision = "needs_review"
            confidence = "medium" if decision == "needs_review" else confidence
        output.append({
            "candidate_id": "D" + sha256_bytes((left_id + right_id).encode())[:12],
            "record_ids": [left["record_id"], right["record_id"]],
            "input_ids": [left["input_id"], right["input_id"]],
            "basis": basis,
            "recommended_decision": decision,
            "confidence": confidence,
            "conflicts": conflicts,
            "field_gaps": candidate_field_gaps(left, right),
            "note": "Candidate only; inspect source evidence before merging. Version relations require explicit evidence.",
        })
    return output, truncated_groups


def inspect_command(args):
    protected_inputs = args.manuscript + args.library
    if any(same_path(args.out, path) for path in protected_inputs):
        raise ValueError("Refusing to overwrite an input with the audit JSON")
    records = []
    inputs = []
    parse_warnings = []
    key_index = defaultdict(list)
    for library_index, library in enumerate(args.library):
        loaded, digest = load_library(library, library_index)
        if not loaded and Path(library).stat().st_size > 0:
            parse_warnings.append({"type": "no_records_parsed", "path": str(library), "note": "The nonempty library yielded zero records; verify its actual format."})
        records.extend(loaded)
        inputs.append({"role": "library", "path": str(library), "sha256": digest, "records": len(loaded)})
        for record in loaded:
            key_index[record["input_id"]].append(record["record_id"])
    all_citations = []
    all_labels = []
    for manuscript in args.manuscript:
        text = read_text(manuscript)
        digest = sha256_file(manuscript)
        citations, labels = manuscript_citations(text, manuscript)
        citations.sort(key=lambda item: (item["line"], item["column"], item["style"]))
        all_citations.extend(citations)
        all_labels.extend(labels)
        inputs.append({"role": "manuscript", "path": str(manuscript), "sha256": digest, "citations": len(citations), "reference_labels": len(labels)})
    for index, citation in enumerate(all_citations, 1):
        citation["citation_id"] = "C%04d" % index
    label_map, label_matches = match_reference_labels(all_labels, records)
    for match in label_matches:
        if match["duplicate_label"] or len(match["record_ids"]) != 1:
            match["note"] = "No automatic numeric resolution: the label is duplicated or lacks a unique normalized-title match."
    issues = list(parse_warnings)
    unresolved_identity = False
    resolved_records = set()
    for citation in all_citations:
        resolved = []
        candidates_for_citation = []
        if citation["style"] in {"latex", "pandoc"}:
            for key in citation["keys"]:
                matches = key_index.get(key, [])
                if len(matches) == 1:
                    resolved.extend(matches)
                else:
                    unresolved_identity = True
                    candidates_for_citation.extend(matches)
                    issues.append({"type": "ambiguous_key" if len(matches) > 1 else "unresolved_key", "citation_id": citation["citation_id"], "key": key, "matches": matches})
        else:
            for number in citation["numbers"]:
                matches = [label_map[number]] if label_map.get(number) else []
                if len(matches) == 1:
                    resolved.extend(matches)
                else:
                    unresolved_identity = True
                    issues.append({"type": "unresolved_number", "citation_id": citation["citation_id"], "number": number, "note": "Library export order is not assumed. Supply a uniquely matched numbered bibliography or resolve the numeric identity manually."})
        citation["resolved_record_ids"] = sorted(set(resolved))
        citation["unresolved_candidate_record_ids"] = sorted(set(candidates_for_citation))
        resolved_records.update(resolved)
    numeric_first = []
    for citation in all_citations:
        for number in citation.get("numbers", []):
            if number not in numeric_first:
                numeric_first.append(number)
    if numeric_first and numeric_first != list(range(1, len(numeric_first) + 1)):
        issues.append({"type": "first_appearance_numbering", "observed": numeric_first, "expected": list(range(1, len(numeric_first) + 1))})
    used_numbers = sorted({number for citation in all_citations for number in citation.get("numbers", [])})
    if used_numbers:
        gaps = sorted(set(range(1, max(used_numbers) + 1)) - set(used_numbers))
        if gaps:
            issues.append({"type": "citation_number_gaps", "numbers": gaps})
    label_numbers = [label["number"] for label in all_labels]
    duplicates = sorted({number for number in label_numbers if label_numbers.count(number) > 1})
    if duplicates:
        issues.append({"type": "duplicate_reference_labels", "numbers": duplicates})
    if label_numbers:
        gaps = sorted(set(range(1, max(label_numbers) + 1)) - set(label_numbers))
        if gaps:
            issues.append({"type": "reference_label_gaps", "numbers": gaps})
    for key, matches in sorted(key_index.items()):
        if len(matches) > 1:
            issues.append({"type": "duplicate_input_id", "input_id": key, "record_ids": matches})
    for record in records:
        missing_core = [name for name in ("title", "authors", "year") if not record[name]]
        if missing_core:
            issues.append({"type": "missing_core_metadata", "record_id": record["record_id"], "input_id": record["input_id"], "fields": missing_core})
    if unresolved_identity:
        uncited = []
        uncited_determination = "unavailable: at least one citation key or number could not be uniquely resolved to a record"
    else:
        uncited = [record["record_id"] for record in records if record["record_id"] not in resolved_records]
        uncited_determination = "complete for resolved key citations and uniquely title-matched numeric labels"
    candidates, truncated_groups = duplicate_candidates(records)
    for group in truncated_groups:
        issues.append({"type": "duplicate_candidate_search_truncated", **group, "note": "Exact DOI/title candidates are still checked; fuzzy title comparison was skipped for this large group."})
    invalid_dois = [{"record_id": record["record_id"], "input_id": record["input_id"], "value": record["doi"]} for record in records if record["doi"] and not record["doi_syntax_valid"]]
    for item in invalid_dois:
        issues.append({"type": "invalid_doi_syntax", **item})
    report = {
        "schema_version": "1.0",
        "status": "completed",
        "scope_limit": "Textual inventory only. DOI syntax and metadata checks do not prove existence or claim support. Author-year citations and Office fields require separate review.",
        "inputs": inputs,
        "counts": {"references": len(records), "citations": len(all_citations), "reference_labels": len(all_labels), "duplicate_candidates": len(candidates), "issues": len(issues)},
        "references": records,
        "citations": all_citations,
        "reference_labels": all_labels,
        "reference_label_matches": label_matches,
        "uncited_record_ids": uncited,
        "uncited_determination": uncited_determination,
        "duplicate_candidates": candidates,
        "issues": issues,
    }
    write_json(args.out, report)
    print(json.dumps({"status": "completed", "out": str(args.out), "counts": report["counts"]}, ensure_ascii=False))
    return 0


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


def remap_command(args):
    source = Path(args.manuscript)
    target = Path(args.out)
    report_path = Path(args.report)
    mapping_path = Path(args.mapping)
    protected = (source, mapping_path)
    if any(same_path(target, path) or same_path(report_path, path) for path in protected):
        raise ValueError("Refusing to overwrite the manuscript or mapping; choose distinct output paths")
    if same_path(target, report_path):
        raise ValueError("The revised manuscript and change report must have distinct paths")
    mapping = load_mapping(mapping_path)
    had_bom = source.read_bytes().startswith(b"\xef\xbb\xbf")
    text = read_text(source)
    output_lines = []
    changes = []
    observed = set()
    fenced = False
    fence_marker = ""
    reference_level = None
    for line_number, line in enumerate(text.splitlines(keepends=True), 1):
        stripped = line.lstrip()
        fence = re.match(r"^(```+|~~~+)", stripped)
        if fence:
            marker = fence.group(1)[0] * 3
            if not fenced:
                fenced = True
                fence_marker = marker
            elif stripped.startswith(fence_marker):
                fenced = False
            output_lines.append(line)
            continue
        if fenced:
            output_lines.append(line)
            continue
        if re.match(r"^\\begin\{thebibliography\}", stripped):
            reference_level = 0
        elif re.match(r"^\\end\{thebibliography\}", stripped):
            reference_level = None
        heading = heading_info(line)
        if heading:
            level, title = heading
            if is_reference_heading(title):
                reference_level = level
            elif reference_level is not None and level <= reference_level:
                reference_level = None
        in_references = reference_level is not None
        original = line
        latex_spans = [match.span() for match in LATEX_CITE_RE.finditer(line)]

        def replace_numeric(match):
            if any(start < match.end() and end > match.start() for start, end in latex_spans):
                return match.group(0)
            numbers = numeric_parts(match.group(2))
            observed.update(numbers)
            missing = [number for number in numbers if number not in mapping]
            if missing:
                raise ValueError("Line %d has numbers missing from explicit mapping: %s" % (line_number, missing))
            mapped = [mapping[number] for number in numbers]
            return match.group(1) + compress_numbers(mapped) + match.group(3)

        line = NUMERIC_RE.sub(replace_numeric, line)
        label = re.match(r"^(\s*)(\d+)([.、\)])(\s+)(.*)$", line) if in_references else None
        if label and not line.lstrip().startswith("["):
            old = int(label.group(2))
            observed.add(old)
            if old not in mapping:
                raise ValueError("Line %d has a reference label missing from mapping: %d" % (line_number, old))
            line = label.group(1) + str(mapping[old]) + label.group(3) + label.group(4) + label.group(5)
        if line != original:
            changes.append({"line": line_number, "before": original.rstrip("\r\n"), "after": line.rstrip("\r\n")})
        output_lines.append(line)
    unused = sorted(set(mapping) - observed)
    atomic_write_text(target, "".join(output_lines), "utf-8-sig" if had_bom else "utf-8")
    many_to_one = sorted({new for new in mapping.values() if list(mapping.values()).count(new) > 1})
    report = {
        "schema_version": "1.0",
        "status": "completed",
        "input": str(source),
        "input_sha256": sha256_file(source),
        "output": str(target),
        "output_sha256": sha256_file(target),
        "utf8_bom_preserved": had_bom,
        "mapping": {str(old): new for old, new in sorted(mapping.items())},
        "observed_numbers": sorted(observed),
        "unused_mapping_keys": unused,
        "many_to_one_targets": many_to_one,
        "changed_lines": len(changes),
        "changes": changes,
        "warnings": [
            "Inspect the diff. Numeric-looking brackets outside citations can be matched; fenced code blocks are skipped.",
            "Reference entries are relabeled but not physically reordered or merged. Number-dot labels are handled only inside explicit reference headings. Rebuild the final list and verify all cross-references.",
            "Many-to-one mappings require manual consolidation of duplicate bibliography entries.",
        ],
    }
    write_json(args.report, report)
    print(json.dumps({"status": "completed", "out": str(target), "report": str(args.report), "changed_lines": len(changes)}, ensure_ascii=False))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    inspect_parser = subparsers.add_parser("inspect", help="Inventory citations, references, issues, and duplicate candidates")
    inspect_parser.add_argument("--manuscript", action="append", required=True, help="UTF-8 Markdown/text manuscript; repeatable")
    inspect_parser.add_argument("--library", action="append", required=True, help="BibTeX, RIS, EndNote XML, or JSON library; repeatable")
    inspect_parser.add_argument("--out", required=True, help="Audit JSON output")
    inspect_parser.set_defaults(function=inspect_command)
    remap_parser = subparsers.add_parser("remap", help="Apply an explicit numeric citation map without overwriting input")
    remap_parser.add_argument("--manuscript", required=True, help="UTF-8 Markdown/text manuscript")
    remap_parser.add_argument("--mapping", required=True, help="JSON old-to-new number mapping")
    remap_parser.add_argument("--out", required=True, help="Distinct revised manuscript path")
    remap_parser.add_argument("--report", required=True, help="Change report JSON")
    remap_parser.set_defaults(function=remap_command)
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    try:
        return args.function(args)
    except (OSError, UnicodeError, ValueError, json.JSONDecodeError, ET.ParseError) as error:
        print("citation_tool: " + str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
