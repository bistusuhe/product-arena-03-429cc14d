#!/usr/bin/env python3
"""Check case_id, machine-readable output contracts, and declared artifact paths.

Unsupported natural-language contract rules produce warnings, not false passes.
Standard library only; no input files are modified.
"""

import argparse
import json
import os
import sys
from pathlib import Path


TYPE_NAMES = {"object", "array", "string", "number", "integer", "boolean", "null"}
PATH_LIST_KEYS = {"primary_artifacts", "artifacts", "output_files", "files"}
PATH_VALUE_KEYS = {"path", "file_path", "artifact_path", "output_path"}
ARTIFACT_SUFFIXES = {
    ".json", ".md", ".txt", ".pdf", ".png", ".jpg", ".jpeg", ".docx",
    ".pptx", ".bib", ".bibtex", ".ris", ".xml", ".tex", ".html", ".csv",
}


def same_path(first, second):
    if Path(first).resolve() == Path(second).resolve():
        return True
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def read_json(path):
    def no_duplicates(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON key: " + key)
            result[key] = value
        return result

    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle, object_pairs_hook=no_duplicates)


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
        "integer": lambda: isinstance(value, int) and not isinstance(value, bool),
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


def validate_schema(schema, value, path, errors, warnings):
    if not isinstance(schema, dict):
        return
    expected_type = schema.get("type")
    if expected_type is not None:
        known = expected_type if isinstance(expected_type, list) else [expected_type]
        unknown = [item for item in known if not (isinstance(item, str) and item.strip().lower() in TYPE_NAMES)]
        if unknown:
            warnings.append({"path": path, "warning": "unknown_type_requires_manual_check", "value": unknown})
        elif not type_matches(value, expected_type):
            errors.append({"path": path, "error": "type_mismatch", "expected": expected_type, "actual": type(value).__name__})
            return
    if "enum" in schema and value not in schema["enum"]:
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
            if "type" in spec or "properties" in spec or "items" in spec or "enum" in spec:
                validate_schema(spec, result[name], path + "." + name, errors, warnings)
            if isinstance(spec.get("fields"), (list, dict)):
                if not isinstance(result[name], dict):
                    errors.append({"path": path + "." + name, "error": "type_mismatch", "expected": "object"})
                else:
                    validate_fields(spec["fields"], result[name], path + "." + name, errors, warnings)
        elif isinstance(spec, str) and spec.strip().lower() in TYPE_NAMES:
            validate_schema({"type": spec}, result[name], path + "." + name, errors, warnings)
        elif isinstance(spec, str):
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
    if any(key in contract for key in ("type", "properties", "required", "items", "enum")):
        validate_schema(contract, result, "$", errors, warnings)
    recognized = {"fields", "required_fields", "type", "properties", "required", "items", "enum", "additionalProperties", "$schema", "title", "description"}
    unrecognized = [key for key in contract if key not in recognized]
    if unrecognized:
        warnings.append({"path": "$", "warning": "unvalidated_contract_keys_require_manual_check", "keys": unrecognized})
    if not contract:
        warnings.append({"path": "$", "warning": "empty_contract_requires_manual_check"})


def within_directory(path, directory):
    try:
        path.resolve().relative_to(directory.resolve())
        return True
    except ValueError:
        return False


def check_artifact_reference(reference, base, output_dir, errors):
    if not isinstance(reference, str) or not reference.strip():
        return
    text = reference.strip()
    candidate = Path(text)
    if not candidate.is_absolute() and not any(char in text for char in "/\\") and candidate.suffix.lower() not in ARTIFACT_SUFFIXES:
        return
    full = candidate if candidate.is_absolute() else base / candidate
    if not within_directory(full, output_dir):
        errors.append({"path": text, "error": "artifact_outside_output_directory"})
    elif not full.is_file():
        errors.append({"path": text, "error": "declared_artifact_missing", "resolved": str(full)})


def check_artifacts(value, output_dir, errors, key=None, base=None):
    base = base or output_dir
    if isinstance(value, dict):
        for child_key, child in value.items():
            if child_key in PATH_VALUE_KEYS and isinstance(child, str):
                check_artifact_reference(child, base, output_dir, errors)
            else:
                check_artifacts(child, output_dir, errors, child_key, base)
    elif isinstance(value, list):
        for child in value:
            check_artifacts(child, output_dir, errors, key, base)
    elif key in PATH_LIST_KEYS:
        check_artifact_reference(value, base, output_dir, errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--report", required=True)
    args = parser.parse_args()
    if same_path(args.report, args.case) or same_path(args.report, args.result):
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
            elif result.get("case_id") != case["case_id"]:
                errors.append({"path": "case_id", "error": "case_id_mismatch", "expected": case["case_id"], "actual": result.get("case_id")})
            if "output_contract" not in case:
                warnings.append({"path": "$", "warning": "no_output_contract_requires_manual_check"})
            else:
                validate_contract(case["output_contract"], result, errors, warnings)
            check_artifacts(result, output_dir, errors)
        report = {
            "status": "failed" if errors else "completed",
            "case_id": result.get("case_id") if isinstance(result, dict) else None,
            "errors": errors,
            "warnings": warnings,
            "scope_limit": "Only machine-readable constraints are checked. Warnings and unexpressed task requirements still need agent review.",
        }
    except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as error:
        report = {"status": "failed", "errors": [{"path": "$", "error": "validation_runtime_failure", "message": str(error)}], "warnings": warnings}
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with open(report_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(json.dumps({"status": report["status"], "errors": len(report["errors"]), "warnings": len(report["warnings"]), "report": str(report_path)}, ensure_ascii=False))
    return 2 if report["status"] == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
