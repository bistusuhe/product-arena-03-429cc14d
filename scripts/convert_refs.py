"""Export common interchange formats; retain unrepresented fields in the review report."""
import json
from pathlib import Path
import re
import tempfile
import xml.etree.ElementTree as ET

from ref_core import (distinct, load_json, load_library, work_type, sha256_file, write_json,
                      atomic_write_text, normalized_doi)

FIELDS = ("input_id","entrytype","authors","title","year","venue","volume","issue","pages",
          "article-number","doi","publisher","url","pmid","arxiv")
TYPES = {
    "article-journal": ("article","JOUR","Journal Article","17"),
    "book": ("book","BOOK","Book","6"),
    "paper-conference": ("inproceedings","CONF","Conference Paper","47"),
    "chapter": ("incollection","CHAP","Book Section","5"),
    "thesis": ("phdthesis","THES","Thesis","32"),
    "report": ("techreport","RPRT","Report","27"),
    "webpage": ("misc","ELEC","Web Page","12"),
    "manuscript": ("unpublished","UNPB","Unpublished Work","36")
}
TAGS = {
    "title":("title","TI","title","titles/title"),
    "venue":("journal","JO","container-title","periodical/full-title"),
    "year":("year","PY","issued","dates/year"),
    "volume":("volume","VL","volume","volume"),
    "issue":("number","IS","issue","number"),
    "pages":("pages","SP","page","pages"),
    "article-number":("eid","C7","article-number","article-number"),
    "doi":("doi","DO","DOI","electronic-resource-num"),
    "publisher":("publisher","PB","publisher","publisher"),
    "url":("url","UR","URL","urls/related-urls/url"),
    "pmid":("pmid",None,"PMID",None),
    "arxiv":("arxiv",None,"arXiv",None)
}


def export_bib(row):
    key = row["input_id"]
    if re.search(r"[\s,{}()]", key):
        raise ValueError("Invalid BibTeX key " + key)
    kind = work_type(row["entrytype"])
    tag = TYPES.get(kind,("misc",))[0]
    if kind == "thesis":
        if row["entrytype"].lower() not in ("mastersthesis","phdthesis"):
            raise ValueError("Cannot infer degree from generic thesis; use JSON")
        tag = row["entrytype"].lower()
    pairs = []
    if row["authors"]:
        author = " and ".join(("{" + a + "}" if re.search(r"\band\b",a,re.I) and not a.startswith("{")
                               else a) for a in row["authors"])
        pairs.append(("author",author))
    for field, tags in TAGS.items():
        if row[field]:
            name = "booktitle" if field=="venue" and kind in {"chapter","paper-conference"} else tags[0]
            pairs.append((name,row[field]))
    return "@" + tag + "{" + key + ",\n" + ",\n".join(
        "  " + name + " = {" + value + "}" for name,value in pairs) + "\n}\n"


def export_ris(row):
    pairs = [("TY",TYPES.get(work_type(row["entrytype"]),("","GEN"))[1]),("ID",row["input_id"])]
    pairs.extend(("AU",name) for name in row["authors"])
    for field, tags in TAGS.items():
        if row[field] and tags[1]:
            if field=="pages":
                parts = re.split(r"\s*(?:--?|–)\s*",row[field],maxsplit=1)
                if len(parts)==2:
                    pairs.extend(zip(("SP","EP"),parts))
                    continue
            pairs.append((tags[1],row[field]))
    if any("\n" in v or "\r" in v for _,v in pairs):
        raise ValueError("Multiline RIS field needs manual review")
    return "".join(tag+"  - "+value+"\n" for tag,value in pairs)+"ER  -\n"


def export_json(row):
    data = dict(id=row["input_id"], type=work_type(row["entrytype"]))
    original = row["original_fields"].get("author")
    if row["authors"]:
        if isinstance(original,list) and all(isinstance(x,dict) for x in original):
            data["author"] = original
        else:
            data["author"] = [dict(literal=x) for x in row["authors"]]
    for field, tags in TAGS.items():
        if row[field]:
            data[tags[2]] = {"date-parts":[[int(row[field])]]} if field=="year" else row[field]
    original = row["original_fields"]
    if Path(row["source"]).suffix.lower() == ".json":
        issued = original.get("issued")
        if isinstance(issued,dict) and issued.get("date-parts") and issued["date-parts"][0]:
            if str(issued["date-parts"][0][0]) != row["year"]:
                raise ValueError("Contradictory issued date and year for "+row["input_id"])
            data["issued"] = issued
        for name in ("abstract","language","ISBN","ISSN","edition","publisher-place","accessed","editor"):
            if name in original:
                data[name] = original[name]
    return data


def export_xml(rows):
    root = ET.Element("xml")
    records = ET.SubElement(root, "records")
    for row in rows:
        record = ET.SubElement(records,"record")
        ET.SubElement(record,"rec-number").text = row["input_id"]
        kind = TYPES.get(work_type(row["entrytype"]), ("","","Generic","13"))
        ET.SubElement(record,"ref-type", name=kind[2]).text = kind[3]
        authors = ET.SubElement(ET.SubElement(record,"contributors"),"authors")
        for author in row["authors"]:
            ET.SubElement(authors,"author").text = author
        for field, tags in TAGS.items():
            if row[field] and tags[3]:
                node = record
                for name in tags[3].split("/"):
                    node = ET.SubElement(node,name)
                node.text = row[field]
    return ET.tostring(root,encoding="unicode")+"\n"


def comparable(field, value):
    if field=="entrytype":
        return work_type(value)
    if field=="pages":
        return re.sub(r"\s*(?:--?|–)\s*","-",value)
    if field=="doi":
        return normalized_doi(value)
    return value


def convert(args, read_catalog):
    target = Path(args.out)
    distinct([target,args.report,*args.library] + ([args.expected] if args.expected else []))
    rows, sources, problems = read_catalog(args.library)
    keys = [r["input_id"] for r in rows]
    if not rows or len(keys)!=len(set(keys)) or problems:
        write_json(args.report, dict(status="blocked", inputs=sources, issues=problems,
                                     duplicate_ids=len(keys)!=len(set(keys))))
        raise ValueError("Resolve parse problems and duplicate IDs before conversion")
    suffix = target.suffix.lower()
    if suffix == ".json":
        data = json.dumps([export_json(r) for r in rows], ensure_ascii=False, indent=2, allow_nan=False)+"\n"
    elif suffix in {".bib",".bibtex"}:
        data = "\n".join(export_bib(r) for r in rows)
    elif suffix == ".ris":
        data = "\n".join(export_ris(r) for r in rows)
    elif suffix == ".xml":
        data = export_xml(rows)
    else:
        raise ValueError("Use .json, .bib, .ris or .xml for --out")
    expected = load_json(args.expected) if args.expected else {}
    if args.expected and set(expected)!=set(keys):
        raise ValueError("Expected fields must cover every input ID exactly")
    with tempfile.TemporaryDirectory() as tmp:
        trial = Path(tmp)/("export"+suffix)
        atomic_write_text(trial,data)
        back, _ = load_library(trial)
        if [r["input_id"] for r in back]!=keys:
            raise ValueError("Round-trip record count/order/keys changed")
    results = []
    for row, restored in zip(rows,back):
        key = row["input_id"]
        changes = {}
        if suffix == ".json" and Path(row["source"]).suffix.lower()==".json":
            for field in ("issued","abstract","language","ISBN","ISSN","edition","publisher-place","accessed","editor"):
                if field not in row["original_fields"]:
                    continue
                value=row["original_fields"][field]
                if field=="issued" and not (isinstance(value,dict) and value.get("date-parts")):
                    continue
                if value != restored["original_fields"].get(field):
                    problems.append(dict(id=key,field=field,reason="CSL round-trip mismatch"))
                    changes[field]="conflict"
                else:
                    changes[field]="preserved"
        for field in FIELDS:
            old, new = row[field], restored[field]
            status = "preserved" if old==new else "normalized"
            if not old and not new:
                status = "missing"
            if comparable(field, old)!=comparable(field, new):
                status = "conflict"
                problems.append(dict(id=key,field=field,before=old,after=new))
            changes[field] = status
        for field, value in expected.get(key,{}).items():
            if field not in FIELDS or comparable(field,value)!=comparable(field,restored[field]):
                problems.append(dict(id=key,field=field,expected=value,actual=restored.get(field)))
        results.append(dict(id=key,original_id=row["record_id"],final_id=restored["record_id"],
                            source=row["source"],source_index=row["source_index"],
                            fields=changes,original_fields=row["original_fields"]))
    if not problems:
        atomic_write_text(target,data)
        if target.read_bytes()!=data.encode():
            raise ValueError("Output changed during publication")
    report = dict(status="blocked" if problems else "completed", inputs=sources,
                  output=None if problems else str(target), output_sha256=None if problems else sha256_file(target),
                  checked_fields=FIELDS, expected_manifest=args.expected, records=results, issues=problems,
                  scope="Core fields only. Supplementary source metadata retained in report. Check target application.")
    write_json(args.report,report)
    print(json.dumps(dict(status=report["status"], count=len(rows), issues=len(problems))))
    return 2 if problems else 0
