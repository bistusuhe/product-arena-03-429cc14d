#!/usr/bin/env python3
"""Check case_id, machine-readable output contracts, and declared artifact paths.

Unsupported natural-language contract rules produce warnings, not false passes.
Standard library only; no input files are modified.
"""

import argparse
import json
import operator
import re
import zipfile
import xml.etree.ElementTree as ET
import sys
from pathlib import Path


TYPE_NAMES = {"object", "array", "string", "number", "integer", "boolean", "null"}
PATH_LIST_KEYS = {"primary_artifacts", "artifacts", "output_files", "files"}
PATH_VALUE_KEYS = {"path", "file_path", "artifact_path", "output_path"}
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ref_core import load_json as read_json, same_path, write_json, sha256_file, read_text

SCHEMA_KEYS = {
    "type","required","properties","enum","const","additionalProperties","items",
    "minItems","maxItems","minLength","maxLength","minProperties","maxProperties",
    "minimum","maximum","exclusiveMinimum","exclusiveMaximum","uniqueItems","pattern",
    "description","title","default","examples","$schema","$id","$comment",
}


def type_matches(value, expected):
    if isinstance(expected, list):
        return any(type_matches(value, item) for item in expected)
    if not isinstance(expected, str):
        return True
    expected = expected.strip().lower()
    if "|" in expected:
        return any(type_matches(value, item) for item in expected.split("|"))
    checks = {
        "object": lambda: isinstance(value, dict),
        "array": lambda: isinstance(value, list),
        "string": lambda: isinstance(value, str),
        "number": lambda: isinstance(value, (int, float)) and not isinstance(value, bool),
        "integer": lambda: type(value) is int or (type(value) is float and value.is_integer()),
        "boolean": lambda: isinstance(value, bool),
        "null": lambda: value is None,
    }
    return checks[expected]() if expected in checks else True


def select_result_contract(contract):
    if not isinstance(contract, dict):
        return contract, None
    for key in ("json_schema", "schema", "result_json", "result"):
        if isinstance(contract.get(key), dict):
            return contract[key], key
    return contract, None


def json_equal(a, b):
    if type(a) in (int, float) and type(b) in (int, float):
        return a == b
    return json.dumps(a,sort_keys=True) == json.dumps(b,sort_keys=True)


def validate_schema(schema, value, path, errors, warnings):
    if isinstance(schema, bool):
        if not schema:
            errors.append(dict(path=path, error="forbidden_by_schema"))
        return
    if not isinstance(schema, dict):
        warnings.append(dict(path=path, warning="unrecognized_schema_requires_review"))
        return
    unknown_keys = sorted(set(schema)-SCHEMA_KEYS)
    if unknown_keys:
        warnings.append(dict(path=path, warning="unvalidated_contract_keys_require_manual_check", keys=unknown_keys))
    if "const" in schema and not json_equal(value, schema["const"]):
        errors.append(dict(path=path, error="const_mismatch"))
    if isinstance(value, (str, list, dict)):
        suffix = "Length" if isinstance(value, str) else "Items" if isinstance(value, list) else "Properties"
        for prefix, failed in [("min", len(value) < schema.get("min"+suffix,0)),
                               ("max", len(value) > schema.get("max"+suffix,len(value)))]:
            if failed:
                errors.append(dict(path=path, error=prefix+suffix, actual=len(value)))
    if isinstance(value, str) and "pattern" in schema and not re.search(schema["pattern"], value):
        errors.append(dict(path=path, error="pattern_mismatch"))
    if isinstance(value, list) and schema.get("uniqueItems"):
        if len(set(json.dumps(x, sort_keys=True) for x in value)) != len(value):
            errors.append(dict(path=path, error="duplicate_array_item"))
    if type(value) in (float, int):
        for key, test in (("minimum", operator.lt), ("maximum", operator.gt),
                          ("exclusiveMinimum", operator.le), ("exclusiveMaximum", operator.ge)):
            if key in schema and test(value, schema[key]):
                errors.append(dict(path=path, error=key))
    expected_type = schema.get("type")
    if expected_type is not None:
        known = expected_type if isinstance(expected_type, list) else [expected_type]
        unknown = [item for item in known if not (isinstance(item, str) and item.strip().lower() in TYPE_NAMES)]
        if unknown:
            warnings.append({"path": path, "warning": "unknown_type_requires_manual_check", "value": unknown})
        elif not type_matches(value, expected_type):
            errors.append({"path": path, "error": "type_mismatch", "expected": expected_type, "actual": type(value).__name__})
            return
    if "enum" in schema and not any(json_equal(value, v) for v in schema["enum"]):
        errors.append({"path": path, "error": "enum_mismatch", "allowed": schema["enum"], "actual": value})
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append({"path": path + "." + key, "error": "missing_required_field"})
        properties = schema.get("properties", {})
        if isinstance(properties, dict):
            for key, child_schema in properties.items():
                if key in value:
                    validate_schema(child_schema, value[key], path + "." + key, errors, warnings)
        if schema.get("additionalProperties") is False and isinstance(properties, dict):
            for key in value:
                if key not in properties:
                    errors.append({"path": path + "." + key, "error": "additional_field_forbidden"})
        if isinstance(schema.get("additionalProperties"), dict):
            for key in set(value)-set(properties):
                validate_schema(schema["additionalProperties"], value[key], path+"."+key, errors, warnings)
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            validate_schema(schema["items"], item, "%s[%d]" % (path, index), errors, warnings)


def field_name(spec):
    if isinstance(spec, str):
        return spec
    if isinstance(spec, dict):
        return spec.get("name", spec.get("key", spec.get("id")))
    return None


def field_required(spec):
    return not (isinstance(spec, dict) and (spec.get("required") is False or spec.get("optional") is True))


def validate_fields(fields, result, path, errors, warnings):
    if isinstance(fields, list):
        iterable = []
        for spec in fields:
            name = field_name(spec)
            if not name:
                warnings.append({"path": path, "warning": "unrecognized_field_spec", "value": spec})
            else:
                iterable.append((name, spec))
    elif isinstance(fields, dict):
        iterable = list(fields.items())
    else:
        warnings.append({"path": path, "warning": "unrecognized_fields_container"})
        return
    for name, spec in iterable:
        required = field_required(spec)
        if name not in result:
            if required:
                errors.append({"path": path + "." + name, "error": "missing_required_field"})
            continue
        if isinstance(spec, dict):
            sub = {k:v for k,v in spec.items() if k not in {"name","key","id","optional","fields"}}
            if isinstance(sub.get("required"), bool):
                sub.pop("required")
            validate_schema(sub, result[name], path+"."+name, errors, warnings)
            if isinstance(spec.get("fields"), (list, dict)):
                if not isinstance(result[name], dict):
                    errors.append({"path": path + "." + name, "error": "type_mismatch", "expected": "object"})
                else:
                    validate_fields(spec["fields"], result[name], path + "." + name, errors, warnings)
        elif isinstance(spec, str) and spec.strip().lower() in TYPE_NAMES:
            validate_schema({"type": spec}, result[name], path + "." + name, errors, warnings)
        elif spec == name and name == "status":
            warnings.append(dict(path=path+".status",warning="status_vocabulary_unspecified"))
        elif isinstance(spec, str) and spec != name:
            warnings.append({"path": path + "." + name, "warning": "free_text_field_description_requires_manual_check"})


def validate_contract(contract, result, errors, warnings):
    contract, wrapper = select_result_contract(contract)
    if wrapper:
        warnings.append({"path": "$", "warning": "validated_embedded_result_contract", "wrapper": wrapper})
    if not isinstance(contract, dict):
        warnings.append({"path": "$", "warning": "contract_requires_manual_check"})
        return
    if "fields" in contract:
        validate_fields(contract["fields"], result, "$", errors, warnings)
    if "required_fields" in contract:
        validate_fields(contract["required_fields"], result, "$", errors, warnings)
    validate_schema({k:v for k,v in contract.items() if k not in {"fields","required_fields"}},
                    result,"$",errors,warnings)
    if not contract:
        warnings.append(dict(path="$",warning="empty_contract_requires_manual_check"))


def within_directory(path, directory):
    try:
        path.resolve().relative_to(directory.resolve())
        return True
    except ValueError:
        return False


def file_check(path, errors, digest=None):
    prefix = dict(path=str(path))
    if not path.is_file():
        errors.append(dict(prefix, error="declared_artifact_missing"))
        return
    if not path.stat().st_size:
        errors.append(dict(prefix, error="empty_artifact"))
        return
    if digest and sha256_file(path) != digest:
        errors.append(dict(prefix, error="hash_mismatch"))
    suffix = path.suffix.lower()
    try:
        if suffix == ".json":
            read_json(path)
        elif suffix in {".md",".txt",".bib",".ris",".csv",".html",".tex"}:
            if not read_text(path).strip():
                raise ValueError("blank file")
        elif suffix == ".xml":
            ET.parse(path)
        elif suffix in {".docx",".xlsx",".pptx"}:
            key = {".docx":"word/document.xml",".xlsx":"xl/workbook.xml",".pptx":"ppt/presentation.xml"}[suffix]
            with zipfile.ZipFile(path) as z:
                ET.fromstring(z.read(key))
                if z.testzip():
                    raise ValueError("damaged office archive")
        elif suffix in {".pdf",".png"}:
            with path.open("rb") as f:
                if suffix == ".pdf":
                    if not f.read(8).startswith(b"%PDF-"):
                        raise ValueError("missing PDF signature")
                    f.seek(max(0,path.stat().st_size-2048))
                    if b"%%EOF" not in f.read():
                        raise ValueError("missing PDF trailer")
                else:
                    if f.read(8) != b"\x89PNG\r\n\x1a\n" or path.stat().st_size < 45:
                        raise ValueError("invalid PNG")
    except (ValueError, OSError, zipfile.BadZipFile, KeyError, ET.ParseError) as exc:
        errors.append(dict(prefix, error="invalid_artifact", message=str(exc)))


def check_artifacts(value, output_dir, errors, key=None, source=False, input_dir=None, declared=None):
    if isinstance(value, list):
        for child in value:
            check_artifacts(child, output_dir, errors, key, source, input_dir, declared)
    elif isinstance(value, dict):
        for name, child in value.items():
            child_source = source or name in {"sources","source","inputs","input_snapshots","source_files"}
            if (name in PATH_LIST_KEYS and not child_source) or name in {"output_path","artifact_path"}:
                child_source = False
            if name in PATH_VALUE_KEYS or name in {"input_file","preview_path"}:
                if not isinstance(child,str) or not child.strip():
                    errors.append(dict(path=name,error="empty_path"))
                    continue
                if (child_source or name=="input_file") and child.startswith(("https://","http://")):
                    continue
                p = Path(child)
                if child_source or name=="input_file":
                    if not p.is_absolute():
                        p = (input_dir/p if input_dir and (input_dir/p).is_file() else output_dir/p)
                    if not p.is_file():
                        errors.append(dict(path=child,error="input_source_missing"))
                    elif value.get("sha256") and sha256_file(p)!=value["sha256"]:
                        errors.append(dict(path=child,error="source_hash_mismatch"))
                    continue
                check_output(p, output_dir, errors, declared, value.get("sha256") if name!="preview_path" else None)
            else:
                check_artifacts(child, output_dir, errors, name, child_source, input_dir, declared)
    elif key in PATH_LIST_KEYS and not source:
        if isinstance(value,str) and value.strip():
            check_output(Path(value), output_dir, errors, declared)
        else:
            errors.append(dict(path=key, error="invalid_artifact_reference"))


def check_output(path, output_dir, errors, declared, digest=None):
    full = path if path.is_absolute() else output_dir / path
    if not within_directory(full, output_dir):
        errors.append(dict(path=str(path), error="artifact_outside_output_directory"))
        return
    if declared is not None:
        declared.add(full.resolve())
    file_check(full, errors, digest)


def check_previews(manifest, output_dir, declared, errors):
    sources = set()
    for item in manifest:
        src = output_dir / item["source"]
        if (not item.get("source_sha256") or not item.get("renderer") or
                type(item.get("pages")) is not int or item["pages"] < 1):
            errors.append(dict(path=str(src),error="incomplete_preview_metadata"))
            continue
        check_output(src, output_dir, errors, None, item.get("source_sha256"))
        sources.add(src.resolve())
        previews = item["previews"]
        if not previews or (len(previews)!=item["pages"] and not
                            (len(previews)==1 and Path(previews[0]).suffix.lower()==".pdf")):
            errors.append(dict(path=str(src),error="preview_count_mismatch"))
        for p in previews:
            if Path(p).suffix.lower() not in {".pdf",".png"}:
                errors.append(dict(path=p,error="invalid_preview_extension"))
            check_output(Path(p), output_dir, errors, None)
        checked = item.get("checked_pages",[])
        if (item.get("failed_pages") or len(checked) != item["pages"] or
                any(v != i for i,v in enumerate(checked,1))):
            errors.append(dict(path=str(src), error="preview_review_incomplete"))
    for path in declared-sources:
        if path.suffix.lower() in {".docx",".pptx",".xlsx"}:
            errors.append(dict(path=str(path), error="missing_preview_manifest_entry"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--report", required=True)
    parser.add_argument("--audit", help="Inventory used to verify expected citation/record pairs")
    parser.add_argument("--evidence", help="Structured citation map")
    parser.add_argument("--previews", help="Render manifest JSON array")
    args = parser.parse_args()
    if any(p and same_path(args.report,p) for p in (args.case,args.result,args.audit,args.evidence,args.previews)):
        print("check_result: refusing to overwrite case or result JSON", file=sys.stderr)
        return 2
    errors = []
    warnings = []
    try:
        case = read_json(args.case)
        result = read_json(args.result)
        output_dir = Path(args.output_dir)
        if not isinstance(case, dict) or not isinstance(result, dict):
            errors.append({"path": "$", "error": "case_and_result_must_be_objects"})
        else:
            if "case_id" not in case:
                errors.append({"path": "case.case_id", "error": "missing_input_case_id"})
            elif "case_id" not in result or not json_equal(result["case_id"],case["case_id"]):
                errors.append({"path": "case_id", "error": "case_id_mismatch", "expected": case["case_id"], "actual": result.get("case_id")})
            if "output_contract" not in case:
                warnings.append({"path": "$", "warning": "no_output_contract_requires_manual_check"})
            else:
                validate_contract(case["output_contract"], result, errors, warnings)
            declared = set()
            check_artifacts(result, output_dir, errors, input_dir=Path(args.case).parent, declared=declared)
            if any(same_path(args.report,p) for p in declared):
                print("Refusing to overwrite a declared artifact", file=sys.stderr)
                return 2
            if result.get("status") == "completed" and result.get("primary_artifacts") == []:
                errors.append(dict(path="primary_artifacts",error="empty_completed_artifact_list"))
            if args.previews or any(p.suffix.lower() in {".docx",".pptx",".xlsx"} for p in declared):
                check_previews(read_json(args.previews) if args.previews else [],output_dir,declared,errors)
            if args.audit or args.evidence:
                if not (args.audit and args.evidence):
                    raise ValueError("Supply both --audit and --evidence")
                from evidence import validate
                validate(read_json(args.audit), read_json(args.evidence), case["case_id"], errors, warnings,
                         Path(args.case).resolve().parent, output_dir.resolve(),result.get("status"))
        report = {
            "status": "failed" if errors else "completed",
            "review_required": bool(warnings),
            "evidence_checked": bool(args.audit and args.evidence),
            "case_id": result.get("case_id") if isinstance(result, dict) else None,
            "errors": errors,
            "warnings": warnings,
            "scope_limit": "Only machine-readable constraints are checked. Warnings and unexpressed task requirements still need agent review.",
        }
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, AttributeError, OverflowError, re.error) as error:
        report = {"status": "failed", "errors": [{"path": "$", "error": "validation_runtime_failure", "message": str(error)}], "warnings": warnings}
    write_json(args.report, report)
    print(json.dumps({"status": report["status"], "errors": len(report["errors"]), "warnings": len(report["warnings"]), "report": args.report}, ensure_ascii=False))
    return 2 if report["status"] == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
