"""Shared UTF-8 I/O and bibliography normalization. Python 3.8+, standard library."""
import hashlib
import json
import os
import math
import re
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
from collections import defaultdict
from difflib import SequenceMatcher
from collections import Counter
from pathlib import Path


DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$", re.I)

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



def invalid_number(value):
    raise ValueError("Non-finite JSON number: " + value)


def finite_float(raw):
    value = float(raw)
    return value if math.isfinite(value) else invalid_number(raw)


def decode_json(text):
    return json.loads(text, object_pairs_hook=reject_duplicate_json_keys,
                      parse_constant=invalid_number, parse_float=finite_float)


def load_json(path):
    return decode_json(read_text(path))


def distinct(paths):
    for index, first in enumerate(paths):
        if any(same_path(first, second) for second in paths[index + 1:]):
            raise ValueError("Input and output files must be distinct: " + str(first))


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
    doi = doi.rstrip(".,;，。；").strip().casefold()
    if doi.startswith("(") and doi.endswith(")"):
        doi = doi[1:-1]
    if doi.endswith(")") and doi.count(")") > doi.count("("):
        doi = doi[:-1]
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



def bib_expression(text, pos, macros, missing):
    pieces = []
    while True:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos < len(text) and text[pos] in '{"':
            piece, pos = bib_value(text, pos)
        else:
            m = re.match(r"[^#,\s]+", text[pos:])
            if not m:
                raise ValueError("Missing BibTeX expression")
            token = m.group()
            pos += len(token)
            piece = macros.get(token.casefold(), token)
            if not token.isdigit() and token.casefold() not in macros:
                missing.append(token)
        pieces.append(piece)
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text) or text[pos] != "#":
            return "".join(pieces), pos
        pos += 1


def parse_bibtex(text, problems):
    records, macros = [], {}
    pattern = re.compile(r"@([A-Za-z]+)\s*([{(])")
    cursor = 0
    while True:
        match = pattern.search(text, cursor)
        if not match:
            break
        start = match.start()
        cursor = match.end()
        kind = match[1].lower()
        try:
            body, cursor = balanced_entry(text, match.start(2))
            if kind in {"comment", "preamble"}:
                continue
            key, comma, fields_text = body.partition(",")
            key = key.strip()
            if kind == "string":
                fields_text = body
            elif not comma or not key:
                raise ValueError("Missing BibTeX key or separator")
            pos, fields, missing = 0, {}, []
            while pos < len(fields_text):
                sep = re.match(r"[\s,]*", fields_text[pos:])
                pos += sep.end()
                if pos == len(fields_text):
                    break
                tag = re.match(r"([A-Za-z][\w.-]*)\s*=\s*", fields_text[pos:])
                if not tag:
                    raise ValueError("Invalid BibTeX field in " + key)
                name = tag[1].casefold()
                if name in fields:
                    raise ValueError("Repeated field " + name + " in " + key)
                fields[name], pos = bib_expression(fields_text, pos + tag.end(), macros, missing)
            if missing:
                problems.append(dict(type="unresolved_bibtex_macro", key=key, macros=missing,
                                     line=text.count("\n", 0, start)+1))
            if kind == "string":
                macros.update(fields)
            else:
                records.append(dict(entrytype=kind, id=key, fields=fields))
        except ValueError as exc:
            problems.append(dict(type="damaged_bibtex_entry", line=text.count("\n", 0, start)+1,
                                 message=str(exc)))
    return records


def parse_ris(text, problems):
    records, fields, last, start = [], {}, None, 1
    for n, line in enumerate(text.splitlines(), 1):
        m = re.match(r"^([A-Z][A-Z0-9])  - ?(.*)$", line)
        if m:
            last, value = m.groups()
            if last == "TY":
                if fields:
                    problems.append(dict(type="missing_ris_terminator", line=start))
                start, fields = n, {}
            fields.setdefault(last, []).append(value.strip())
            if last == "ER":
                if "TY" in fields:
                    records.append(dict(entrytype=plain(fields["TY"]), id=plain(fields.get("ID")), fields=fields))
                else:
                    problems.append(dict(type="missing_ris_type", line=start))
                fields, last = {}, None
        elif last and line.strip():
            fields[last][-1] += " " + line.strip()
        elif line.strip():
            problems.append(dict(type="unparsed_ris_line", line=n))
    if fields:
        problems.append(dict(type="missing_ris_terminator", line=start))
    return records


def parse_tagged(text, problems):
    """Common tagged CNKI RefWorks and EndNote text exports, never inferred from prose."""
    tags = {"RT":"type","SR":"medium","A1":"author","T1":"title","JF":"journal","JO":"journal",
            "YR":"year","VO":"volume","IS":"issue","SP":"pages","DO":"doi","UL":"url",
            "PB":"publisher","ID":"id","%0":"type","%A":"author","%T":"title","%J":"journal",
            "%D":"year","%V":"volume","%N":"issue","%P":"pages","%R":"doi","%U":"url","%I":"publisher"}
    records, fields = [], {}
    for n, line in enumerate(text.splitlines()+["RT END"], 1):
        if not line.strip():
            continue
        token = re.match(r"^(%\w|[A-Z][A-Z0-9])\s+(.+)$", line.strip())
        if not token:
            problems.append(dict(type="unparsed_tagged_line", line=n))
            continue
        key, value = token.groups()
        name = tags.get(key, key)
        if name == "type" and fields:
            records.append(dict(entrytype=fields.get("type",""), id=fields.get("id",""), fields=fields))
            fields = {}
        if name == "author":
            fields.setdefault(name, []).extend(x.strip() for x in re.split("[;；]", value) if x.strip())
        elif name in fields:
            fields[name] += "; " + value
            problems.append(dict(type="multiple_tag_values", line=n, field=name))
        else:
            fields[name] = value.strip()
    return records


def xml_text(node, path):
    child = node.find(path)
    return plain("".join(child.itertext())) if child is not None else ""


def parse_endnote(path):
    root = ET.parse(path).getroot()
    for node in root.iter():
        node.tag = node.tag.split("}")[-1]
    records = []
    for record in root.iter("record"):
        authors = [plain("".join(node.itertext())) for node in record.findall("./contributors/authors/author") if plain("".join(node.itertext()))]
        fields = {
            "title": xml_text(record, "./titles/title"),
            "author": authors,
            "year": xml_text(record, "./dates/year"),
            "journal": xml_text(record, "./periodical/full-title") or xml_text(record, "./titles/secondary-title"),
            "volume": xml_text(record, "./volume"),
            "issue": xml_text(record, "./number"),
            "pages": xml_text(record, "./pages"),
            "doi": xml_text(record, "./electronic-resource-num"),
            "article-number": xml_text(record, "./article-number"),
            "url": xml_text(record, ".//url"),
            "pmid": xml_text(record, "./accession-num") if "pubmed" in xml_text(record, "./remote-database-name").casefold() else "",
            "raw_xml": ET.tostring(record, encoding="unicode"),
            "publisher": xml_text(record, "./publisher"),
        }
        type_node = record.find("./ref-type")
        type_name = type_node.get("name") if type_node is not None else ""
        records.append(dict(entrytype=type_name or xml_text(record, "./ref-type"),
                            id=xml_text(record, "./rec-number"), fields=fields))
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


def canonical_record(raw, source, source_hash, index, library_index, occurrence=1):
    fields = raw.get("fields", {})
    entrytype = plain(raw.get("entrytype"))
    # A unique key stays stable across edits to other records and reordering.
    identity = plain(raw.get("id")) or json.dumps(raw, sort_keys=True, ensure_ascii=False)
    record_id = "R" + sha256_bytes((identity + "\0" + str(occurrence)).encode())[:16]
    input_id = plain(raw.get("id")) or record_id
    if "TY" in fields and isinstance(fields["TY"], list):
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
        url = field(fields, "UR", "AV")
        article = field(fields, "C7")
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
        url = field(fields, "url", "URL", "UR")
        article = field(fields, "article-number", "article_number", "eid", "C7")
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
        "article-number": article,
        "entrytype": entrytype,
        "url": url,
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
        "article-number": article,
        "url": url,
        "pmid": field(fields, "pmid", "PMID"),
        "arxiv": field(fields, "arxiv", "arXiv") or (field(fields, "eprint") if field(fields, "archiveprefix").lower() == "arxiv" else ""),
        "snapshot_id": sha256_bytes((source_hash + "/" + str(index)).encode())[:16],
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


def load_library(path, library_index=0, occurrences=None, problems=None):
    source = Path(path)
    digest = sha256_file(source)
    suffix = source.suffix.lower()
    notes = []
    text = "" if suffix == ".xml" else read_text(source)
    head = text.lstrip()
    if suffix in {".bib", ".bibtex"} or head.startswith("@"):
        raw = parse_bibtex(text, notes)
    elif suffix == ".xml":
        raw = parse_endnote(source)
    elif suffix == ".json" or head.startswith(("{","[")):
        raw = parse_json_library(decode_json(text))
    elif re.match(r"^(RT|%0)\s", head):
        raw = parse_tagged(head, notes)
    elif suffix == ".ris" or head.startswith("TY  -"):
        raw = parse_ris(text, notes)
    else:
        raise ValueError("Unsupported library format: " + str(source))
    if not raw:
        notes.append(dict(type="no_records_parsed"))
    if problems is None and notes:
        raise ValueError(str(notes[0]))
    if problems is not None:
        problems.extend(dict(item, path=str(path)) for item in notes)
    if occurrences is None:
        occurrences = Counter()
    records = []
    for n, item in enumerate(raw):
        key = plain(item.get("id")) or json.dumps(item, sort_keys=True, ensure_ascii=False)
        occurrences[key] += 1
        records.append(canonical_record(item, source, digest, n, library_index, occurrences[key]))
    return records, digest


def work_type(value):
    key = normalized_text(value)
    return {"article":"article-journal", "journalarticle":"article-journal","articlejournal":"article-journal",
            "jour":"article-journal", "journal":"article-journal", "期刊文章":"article-journal",
            "期刊":"article-journal", "book":"book", "books":"book", "monograph":"book", "图书":"book",
            "conf":"paper-conference", "inproceedings":"paper-conference", "paperconference":"paper-conference",
            "conferencepaper":"paper-conference","会议论文":"paper-conference",
            "phdthesis":"thesis","mastersthesis":"thesis","thes":"thesis","thesis":"thesis",
            "学位论文":"thesis","chap":"chapter","incollection":"chapter","chapter":"chapter",
            "rprt":"report","techreport":"report","report":"report","webpage":"webpage","elec":"webpage",
            "unpublished":"manuscript","manuscript":"manuscript","preprint":"preprint",
            "unpb":"manuscript","unpublishedwork":"manuscript","booksection":"chapter",
            "journalpaper":"article-journal","journalarticleonline":"article-journal"}.get(key,key)


def candidate_conflicts(left, right):
    conflicts = []
    comparisons = [
        ("entrytype", work_type(left["entrytype"]), work_type(right["entrytype"])),
        ("publisher", normalized_text(left["publisher"]), normalized_text(right["publisher"])),
        ("article-number", left["article-number"], right["article-number"]),
        ("pmid", left["pmid"], right["pmid"]),
        ("arxiv", left["arxiv"], right["arxiv"]),
        ("title", normalized_text(left["title"]), normalized_text(right["title"])),
        ("authors", left["normalized_authors_full"], right["normalized_authors_full"]),
        ("year", left["year"], right["year"]),
        ("doi", left["doi"], right["doi"]),
        ("venue", normalized_text(left["venue"]), normalized_text(right["venue"])),
        ("volume", normalized_text(left["volume"]), normalized_text(right["volume"])),
        ("issue", normalized_text(left["issue"]), normalized_text(right["issue"])),
        ("pages", re.sub(r"\s*(?:--?|–)\s*", "-", left["pages"]),
                  re.sub(r"\s*(?:--?|–)\s*", "-", right["pages"])),
    ]
    for name, first, second in comparisons:
        if first and second and first != second:
            values = [left["authors"], right["authors"]] if name == "authors" else [left.get(name, ""), right.get(name, "")]
            conflicts.append({"field": name, "values": values})
    return conflicts


def candidate_field_gaps(left, right):
    gaps = []
    for name in ("title", "authors", "year", "venue", "volume", "issue", "pages", "doi", "publisher", "entrytype", "article-number", "pmid", "arxiv"):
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
    by_identifier = defaultdict(list)
    by_title = defaultdict(list)
    by_author_year = defaultdict(list)
    for record in records:
        if record["doi"] and record["doi_syntax_valid"]:
            by_doi[record["doi"]].append(record)
        if record["pmid"].isdigit():
            by_identifier["pmid", record["pmid"]].append(record)
        if re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-z-]+/\d{7})(?:v\d+)?", record["arxiv"], re.I):
            by_identifier["arxiv", record["arxiv"].lower()].append(record)
            base = re.sub(r"v\d+$", "", record["arxiv"].lower())
            by_identifier["arxiv_base", base].append(record)
        if record["normalized_title"]:
            by_title[record["normalized_title"]].append(record)
        if record["normalized_authors"] and record["year"]:
            by_author_year[(record["normalized_authors"][0], record["year"])].append(record)
    def cluster(group, basis):
        if len(group) > 40:
            truncated_groups.append(dict(type="grouped_duplicate_candidates", basis=basis,
                                         records=len(group), record_ids=[r["record_id"] for r in group],
                                         recommended_decision="needs_review"))
            return
        for index, first in enumerate(group):
            for second in group[index+1:]:
                add(first, second, basis)

    for group in by_doi.values():
        cluster(group, "exact_normalized_doi")
    for group in by_title.values():
        cluster(group, "exact_normalized_title")
    for (kind, _), group in by_identifier.items():
        if kind == "arxiv_base" and len({r["arxiv"].lower() for r in group}) == 1:
            continue
        cluster(group, "shared_" + kind)
    for group_key, group in by_author_year.items():
        if len({r["normalized_title"] for r in group}) < 2:
            continue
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
        exact = "exact_normalized_title" in basis and same_authors and same_year
        strong = "exact_normalized_doi" in basis
        invalid = any(r["doi"] and not r["doi_syntax_valid"] for r in (left, right))
        decision = "merge" if exact and not conflicts and not invalid else "needs_review"
        confidence = ("low" if conflicts or invalid else
                      "high" if strong and exact else "medium")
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
