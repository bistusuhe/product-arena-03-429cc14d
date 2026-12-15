"""Synthetic, offline integration tests. All writes stay in a temporary directory."""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import citation_tool as tool
import check_result
import evidence
from ref_core import load_json, write_json, load_library, duplicate_candidates

A = dict(id="a", title="Alpha Study", author="Li, Ann", year=2022, type="article-journal")
B = dict(id="b", title="Beta Study", author="Yu, Nan", year=2023, type="article-journal")
REFS = "# References\n[1] Li. Alpha Study. 2022.\n[2] Yu. Beta Study. 2023.\n"
RAW = "B [2]. A [1].\n"+REFS
FINAL = "B [1]. A [2].\n# References\n[1] Yu. Beta Study. 2023.\n[2] Li. Alpha Study. 2022.\n"


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root/"output"
        self.out.mkdir()
        self.lib = self.file("lib.json",[A,B])
        self.doc = self.file("doc.md",RAW)
        self.revised = self.out/"revised.md"
        self.report = self.out/"changes.json"
        self.audit = self.root/"audit.json"

    def file(self, name, data):
        path = self.root/name
        if isinstance(data,str):
            path.write_bytes(data.encode())
        else:
            write_json(path,data)
        return path

    def invoke(self, *args, module=tool, code=0):
        buf = io.StringIO()
        with patch.object(sys,"argv",[module.__name__,*map(str,args)]), \
                contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            result = module.main()
        self.assertEqual(result,code,buf.getvalue())

    def inspect(self, text=None, lib=None, *extra):
        params = ["--manuscript", self.file("doc.md",text)] if text is not None else []
        self.invoke("inspect","--library",lib or self.lib,*params,*extra,"--out",self.audit)
        return load_json(self.audit)

    def remap(self, text=None, mapping=None, verify=True, code=0):
        if text is not None:
            self.file("doc.md",text)
        self.invoke("remap","--manuscript",self.doc,"--mapping",
                    "auto" if mapping is None else self.file("map.json",mapping),
                    "--out",self.revised,"--report",self.report,
                    *(["--library",self.lib] if verify else []),code=code)
        if not code:
            return self.revised.read_bytes().decode()

    def test_remap_reorders_and_rechecks_every_site(self):
        self.assertEqual(self.remap(),FINAL)
        report = load_json(self.report)
        self.assertTrue(report["identity_checked"])
        self.assertEqual(len(report["citation_transitions"]),2)
        for row in report["citation_transitions"]:
            self.assertEqual(row["records_before"],row["records_after"])
        self.assertEqual(self.remap(FINAL),FINAL)
        self.assertFalse(load_json(self.report)["changes"])

    def test_no_newline_bom_crlf_and_multiline(self):
        for end in ("\n","\r\n"):
            for eol in ("","\n"):
                text = "\ufeff"+RAW
                text = text.replace("[1] Li.","1. Li.\n    ").replace("[2] Yu.","2. Yu.")
                text = (text.rstrip()+eol).replace("\n",end)
                out = self.remap(text)
                self.assertTrue(out.startswith("\ufeff"))
                self.assertEqual(out.count(end),text.count(end))
                self.assertEqual(out.endswith(end),bool(eol))
                self.assertLess(out.index("1. Yu."),out.index("2. Li."))
                self.assertIn("2. Li."+end+"     Alpha",out)

    def test_protected_text(self):
        fixed = ("`v[1]` [1](url) $[1,2]$ \\parencite[1]{a} \\textcite[2]{b}\n"
                 "~~~~\n~~~\n[1]\n~~~~\n\\begin{equation}\n[1]\n\\end{equation}\n"
                 "$$\n[1]\n$$\n<!-- [1] -->\n")
        self.assertEqual(self.remap(fixed+RAW),fixed+FINAL)

    def test_plain_text_and_fullwidth(self):
        t = "中文［1］。\n参考文献\n［1］ Li. Alpha Study. 2022.\n"
        self.assertEqual(self.inspect(t)["counts"]["citations"],1)
        self.assertEqual(self.remap(t),t)

    def test_stale_map_and_missing_numbers(self):
        self.remap(mapping={"input_sha256":"wrong","mapping":{"1":2,"2":1}},code=2)
        self.remap(mapping={"1":2},code=2)
        self.assertFalse(self.revised.exists())

    def test_ambiguous_index_requires_review(self):
        self.remap("v[1] = 4.\n"+RAW,code=2)
        self.assertFalse(self.revised.exists())

    def test_mixed_key_citation_must_resolve(self):
        self.remap("Earlier [@missing].\n"+RAW,code=2)
        self.assertFalse(self.revised.exists())
        self.assertEqual(self.remap("Earlier [@a].\n"+RAW),"Earlier [@a].\n"+FINAL)

    def test_unapproved_many_to_one_is_draft(self):
        self.remap(mapping={"1":1,"2":1},verify=False)
        self.assertEqual(load_json(self.report)["status"],"partial")
        self.remap(mapping={"1":1,"2":1},code=2)

    def test_same_identity_at_two_labels(self):
        t = "Both [1, 2].\n# References\n[1] Li. Alpha Study. 2022.\n[2] Li. Alpha Study. 2022.\n"
        self.assertIn("multiple_labels_for_record",[x["type"] for x in self.inspect(t)["issues"]])
        out = self.remap(t,{"mapping":{"1":1,"2":1},"merges":{"1":{"keep_old":1,"reason":"same record"}}})
        self.assertEqual(out,"Both [1].\n# References\n[1] Li. Alpha Study. 2022.\n")

    def test_chapter_local_ids(self):
        one = self.file("one.md","# Chapter 1\nOne [1].\n# References\n[1] Yu. Beta Study. 2023.\n")
        two = self.file("two.md","# Chapter 2\nTwo [1].\n# References\n[1] Li. Alpha Study. 2022.\n")
        self.invoke("join","--library",self.lib,"--manuscript",one,"--manuscript",two,
                    "--out",self.revised,"--report",self.report)
        out = self.revised.read_text(encoding="utf8")
        self.assertIn("Two [2].",out)
        self.assertEqual(out.count("# References"),1)
        self.assertEqual(self.inspect(out)["issues"],[])

    def test_identity_requires_evidence(self):
        lib = self.file("lib.json",[dict(A,doi="10.1234/one")])
        for ref in ("Li. Alpha Study in Cities. 2022.", "Yu. Alpha Study. 2022.",
                    "Liu. Alpha Study. 2022.", "Wang, Li. Alpha Study. 2022.",
                    "Li. Alpha Study. 2023.","Li. Alpha Study. 2022. 10.1234/other"):
            result = self.inspect("Ref [1].\n# References\n[1] "+ref,lib)
            self.assertFalse(result["citations"][0]["resolved_record_ids"],ref)
            self.assertTrue(result["issues"])

    def test_orphan_order_and_unknown_usage(self):
        order = "A [1]. B [2].\n# References\n[2] Yu. Beta Study. 2023.\n[1] Li. Alpha Study. 2022.\n"
        self.assertIn("reference_label_order",[x["type"] for x in self.inspect(order)["issues"]])
        result = self.inspect("A [1].\n"+REFS+"[3] Unknown Work.\n")
        self.assertIn("unresolved_reference_label",[x["type"] for x in result["issues"]])
        for text in (None,"Li (2022) reports.", "[@a] [@missing]"):
            audit = self.inspect(text)
            self.assertFalse(audit["uncited_record_ids"])
            self.assertTrue(audit["unknown_usage_record_ids"])

    def test_large_numbers_are_bounded(self):
        issues = self.inspect("Possible [999999999].")["issues"]
        self.assertIn([[1,999999998]],[i.get("intervals") for i in issues])

    def test_long_document_does_not_switch_records(self):
        count = 250
        rows = [dict(A, id="key%d"%i, title="Study number %d"%i, author="Name%d, Ann"%i)
                for i in range(1,count+1)]
        self.file("lib.json",rows)
        body = "".join("Result [%d].\n"%i for i in range(count,0,-1))
        tail = "".join("[%d] Name%d. Study number %d. 2022.\n"%(i,i,i)
                       for i in range(1,count+1))
        result = self.remap(body+"# References\n"+tail)
        self.assertIn("[1] Name250. Study number 250. 2022.",result)
        self.assertEqual(result,self.remap(result))
        self.assertEqual(len(load_json(self.report)["citation_transitions"]),count)

    def test_unapproved_distinct_records_are_not_consolidated(self):
        records = [dict(A,doi="10.1234/a"),dict(B,doi="10.1234/b")]
        self.file("lib.json",records)
        ids = [r["record_id"] for r in load_library(self.lib)[0]]
        decision = {"keep_old":1,"reason":"similar","evidence":"separate versions",
                    "reviewed_record_ids":ids}
        self.remap(mapping={"mapping":{"1":1,"2":1},"merges":{"1":decision}},code=2)
        self.assertFalse(self.revised.exists())

    def test_strict_schema_fallback_and_duplicate_json_keys(self):
        errors, warnings = [], []
        schema = {"properties":{"deep":{"type":"string","unsupportedRule":"x"}}}
        check_result.validate_contract(schema,{"deep":"Y"},errors,warnings)
        self.assertEqual(warnings[0]["path"],"$.deep")
        with self.assertRaises(ValueError):
            load_json(self.file("bad.json",'{"x":1,"x":2}'))
        with self.assertRaises(ValueError):
            load_json(self.file("inf.json",'{"x":1e999}'))

    def test_same_path_does_not_damage_input(self):
        self.invoke("inspect","--library",self.lib,"--manuscript",self.doc,"--out",self.doc,code=2)
        self.assertEqual(self.doc.read_bytes(),RAW.encode())

    def test_key_and_record_stability(self):
        first = self.inspect("A [@a].")
        second = self.inspect("New [@b]. A [@a].",self.file("lib.json",[dict(B,year=2025),A]))
        for collection, field in (("citations","citation_id"),("references","record_id")):
            self.assertEqual(first[collection][0][field],second[collection][-1][field])

    def test_bad_input_partial_and_macros(self):
        t = '@string{j="Example"}\n@article{a,author={Li},title={Demo},journal=j # " Journal",year=2024}\n'
        audit = self.inspect(None,self.file("lib.bib",t+"@article{broken,"))
        self.assertEqual(audit["status"],"partial")
        self.assertEqual(audit["references"][0]["venue"],"Example Journal")
        self.assertEqual(audit["issues"][0]["line"],3)
        self.assertFalse(audit["uncited_record_ids"])

    def test_conflict_downgrade_and_shared_pmid(self):
        for vals in ([dict(A,doi="10.1234/x"),dict(B,doi="10.1234/x")],
                     [dict(A,type="book",publisher="P"),dict(A,id="b",publisher="Z")],
                     [dict(A,PMID="1234"),dict(B,title="其他",PMID="1234")]):
            audit = self.inspect(None,self.file("lib.json",vals))
            cand = audit["duplicate_candidates"][0]
            self.assertEqual(cand["recommended_decision"],"needs_review")
            self.assertNotEqual(cand["confidence"],"high")

    def test_grouped_records(self):
        rows = [dict(A,id=str(i)) for i in range(101)]
        records,_ = load_library(self.file("big.json",rows))
        candidates,groups = duplicate_candidates(records)
        self.assertEqual(len(candidates),0)
        self.assertEqual(len(groups[0]["record_ids"]),101)

    def test_endnote_identifier_and_tagged_exports(self):
        xml = '<xml><records><record><ref-type name="Journal Article">17</ref-type><rec-number>7</rec-number>' \
              '<titles><title>A</title><secondary-title>J</secondary-title></titles><url>u</url></record></records></xml>'
        record = load_library(self.file("lib.xml",xml))[0][0]
        self.assertEqual((record["input_id"],record["entrytype"],record["venue"],record["url"]),
                         ("7","Journal Article","J","u"))
        tagged = "RT Journal Article\nA1 王甲;李乙\nT1 示例\nJF 示例刊\nYR 2023\n"
        record = load_library(self.file("lib.txt",tagged))[0][0]
        self.assertEqual(record["authors"],["王甲","李乙"])
        self.assertEqual(record["year"],"2023")

    def test_independent_field_manifest(self):
        lib = self.file("lib.json",[dict(A,**{"article-number":"e32","DOI":"10.1234/ABC"})])
        expected = self.file("known.json",{"a":{"article-number":"e32","authors":["Li, Ann"],
                                               "doi":"10.1234/abc","year":"2022"}})
        for ext in ("json","bib","ris","xml"):
            target = self.out/("export."+ext)
            self.invoke("convert","--out",target,"--report",self.report,"--library",lib,"--expected",expected)
            self.assertEqual(load_library(target)[0][0]["article-number"],"e32")
        self.file("known.json",{"a":{"title":"Wrong"}})
        self.invoke("convert","--out",self.out/"wrong.json","--report",self.report,
                    "--library",lib,"--expected",expected,code=2)
        self.assertFalse((self.out/"wrong.json").exists())

    def test_evidence_required_for_each_pair(self):
        audit = self.inspect("See [@a; @b].")
        data = evidence.template(audit,"T")
        for action in data["actions"].values():
            action.update(status="not_applicable",reason="not requested")
        links = []
        for row in data["checks"]:
            links.append(dict(citation_id=row["citation_id"],record_id=row["record_id"]))
            row.update(claim_id="Q",support="supported",relation="direct",reason="explicit",
                       evidence=[dict(source_artifact="doc.md",locator="line 1",line=1,excerpt="See")])
        data["claims"]=[dict(claim_id="Q",text="See",links=links)]
        data["actions"]["claim_reference_consistency"].update(status="completed",processed_count=2,unresolved_ids=[])
        errors = []
        evidence.validate(audit,data,"T",errors,[],self.root,self.out,"completed")
        self.assertEqual(errors,[])
        data["checks"][0]["anchor"]["line"] += 1
        data["checks"].pop()
        data["checks"][0]["evidence"][0]["excerpt"]="absent"
        evidence.validate(audit,data,"T",errors,[],self.root,self.out,"completed")
        self.assertIn("missing_planned_checks",[e["error"] for e in errors])
        self.assertIn("excerpt_not_found",[e["error"] for e in errors])
        self.assertIn("citation_anchor_mismatch",[e["error"] for e in errors])

    def test_adjacent_brackets_and_footnote_body_follow_reorder(self):
        text="B [2]. A [1]. More [2][1]. Note[^s].\n[^s]: More [2].\n"+REFS
        revised=self.remap(text)
        self.assertIn("More [1][2]. Note[^s].\n[^s]: More [1].",revised)
        self.assertEqual(len(load_json(self.report)["citation_transitions"]),5)
        self.assertEqual(self.remap(revised),revised)
        self.assertIn("[2][1]",self.remap("[1]: https://example.org\nLink [2][1].\n"+RAW))

    def test_narrative_unique_or_ambiguous(self):
        q=self.inspect("Li (2022) reports.",self.lib,"--style","other")
        self.assertEqual(q["citations"][0]["resolved_record_ids"],[q["references"][0]["record_id"]])
        lib=self.file("other.json",[A,dict(A,id="c",title="Another work")])
        for value in ("Li (2022)", "Li (2022a)", "Li and Yu (2023)"):
            a=self.inspect(value,lib,"--style","other")
            self.assertFalse(a["used_record_ids"])
            self.assertFalse(a["uncited_record_ids"])

    def test_venue_conflict(self):
        lib=self.file("library.json",[dict(A,journal="Journal One")])
        result=self.inspect("A [1].\n# References\n[1] Li. Alpha Study. Journal Two, 2022.\n",lib)
        self.assertEqual(result["status"],"partial")
        self.assertIn("venue_requires_confirmation",result["reference_label_matches"][0]["conflicts"][0]["reasons"])

    def test_arxiv_base_only_suggests_review(self):
        data=[dict(A,arxiv="2212.01234v1"),dict(B,arxiv="2212.01234v2")]
        a=self.inspect(None,self.file("versions.json",data))
        self.assertEqual(len(a["duplicate_candidates"]),1)
        self.assertEqual(a["duplicate_candidates"][0]["recommended_decision"],"needs_review")
        self.assertIn("shared_arxiv_base",a["duplicate_candidates"][0]["basis"])

    def test_csl_date_and_abstract(self):
        row=dict(A,issued={"date-parts":[[2022,4,7]]},abstract="A short summary")
        target=self.out/"csl.json"
        self.invoke("convert","--library",self.file("source.json",[row]),"--out",target,"--report",self.report)
        for key in ("issued","abstract"):
            self.assertEqual(load_json(target)[0][key],row[key])
            self.assertEqual(load_json(self.report)["records"][0]["fields"][key],"preserved")

    def test_claim_review_against_current_draft(self):
        audit=self.inspect("An introduction. Rate 9% [@a].")
        sites={c["citation_id"]:c for c in audit["citations"]}
        cid=next(iter(sites))
        claims=[dict(claim_id="Q1",text="Rate 6%",links=[dict(citation_id=cid)])]
        warnings=[]
        evidence.review_claims(audit,claims,sites,self.root,warnings)
        self.assertIn("claim_text_not_at_citation",[w["warning"] for w in warnings])
        self.assertIn("sentence_without_claim_or_disposition",[w["warning"] for w in warnings])
        self.assertEqual(evidence.percentages("6.00％"),evidence.percentages("6%"))

    def test_contract_and_source_roles(self):
        schema = {"type":"object","required":["primary_artifacts","text"],"properties":{
            "primary_artifacts":{"type":"array","minItems":1},"text":{"type":"string","minLength":1}}}
        case = self.file("case.json",dict(case_id="T",output_contract=schema))
        good = dict(case_id="T",text="ok",primary_artifacts=["ok.md"],sources=[dict(path=str(self.doc))])
        self.file("output/ok.md","Valid")
        self.file("output/zero.txt","")
        for result,code in [(good,0),(dict(good,text=""),2),(dict(good,primary_artifacts=[]),2),
                            (dict(good,primary_artifacts=["zero.txt"]),2),
                            (dict(good,primary_artifacts=["absent.xlsx"]),2),
                            (dict(good,primary_artifacts=["../doc.md"]),2),
                            ('{"case_id":"T","text":"x","primary_artifacts":["ok.md"],"v":NaN}',2)]:
            self.invoke("--case",case,"--result",self.file("output/result.json",result),
                        "--output-dir",self.out,"--report",self.report,module=check_result,code=code)

    def test_render_manifest_detects_stale_source(self):
        manifest = [{"source":"ok.md","renderer":"example","source_sha256":"stale","pages":1,
                     "previews":["missing.pdf"],"checked_pages":[1]}]
        self.file("output/ok.md","valid")
        errors = []
        check_result.check_previews(manifest,self.out,set(),errors)
        self.assertEqual({e["error"] for e in errors},{"hash_mismatch","declared_artifact_missing"})


if __name__ == "__main__":
    unittest.main()
