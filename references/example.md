# 最小调用示例（合成数据，非正式案例结果）

以下输入仅演示接口与去重解释，不代表真实论文、联网核验结果或平台隐藏案例。DOI 使用保留的示例形式，不应据此推断文献真实存在。

## 1. 合成输入

`case.json`：

```json
{
  "case_id": "synthetic-demo-001",
  "output_contract": {
    "fields": [
      {"name":"case_id","type":"string"},
      {"name":"status","enum":["completed","partial","failed"]},
      {"name":"primary_artifacts","type":"array","minItems":1},
      {"name":"sources","type":"array","minItems":1},
      {"name":"uncertainties","type":"array"},
      {"name":"changes","type":"array"}
    ]
  },
  "task": "盘点稿件引用与重复文献，保留证据；本例不执行正文改写。"
}
```

`manuscript.md`：

```markdown
# Results

The synthetic method improved the illustrated endpoint [@study2024].
```

`library.bib`：

```bibtex
@article{study2024,
  author = {Example, Alice and Demo, Bob},
  title = {An Entirely Synthetic Study},
  journal = {Journal of Examples},
  year = {2024},
  volume = {1},
  pages = {1--5},
  doi = {10.1000/synthetic-example}
}

@article{study2024_duplicate,
  author = {Example, Alice and Demo, Bob},
  title = {An Entirely Synthetic Study},
  journal = {Journal of Examples},
  year = {2024},
  doi = {https://doi.org/10.1000/synthetic-example}
}
```

## 2. 调用

```bash
python /skills/weekly-skill/scripts/citation_tool.py inspect --manuscript /app/work/manuscript.md --library /app/work/library.bib --out /app/output/audit.json
```

在本地已检出的 Skill 中，将 `/skills/weekly-skill` 换成实际 Skill 目录，将输入和输出换成实际工作路径。

## 3. 示意输出

终端摘要应为类似结构；记录 ID 取决于原键或记录内容，同键时还取决于出现次序：

```json
{
  "status": "completed",
  "out": "/app/output/audit.json",
  "counts": {
    "references": 2,
    "citations": 1,
    "reference_labels": 0,
    "duplicate_candidates": 1,
    "issues": 0
  }
}
```

`audit.json` 中应出现一个去重候选，其关键信息示意如下：

```json
{
  "record_ids": ["R由输入生成", "R由输入生成"],
  "input_ids": ["study2024", "study2024_duplicate"],
  "basis": ["exact_normalized_doi", "exact_normalized_title"],
  "recommended_decision": "merge",
  "conflicts": [],
  "field_gaps": [
    {"field": "volume", "present_in": ["含 volume 的记录ID"]},
    {"field": "pages", "present_in": ["含 pages 的记录ID"]}
  ],
  "note": "Candidate only; inspect source evidence before merging. Version relations require explicit evidence."
}
```

这里的 `merge` 是规范化 DOI 与组合字段产生的候选建议，不表示已联网验证论文存在，也不表示原句得到文献支持。实际任务仍需选择主记录、保留字段冲突、更新引用映射并写明证据。

该合成案例只要求审计，最终 `result.json` 可按其合成合同写成：

```json
{
  "case_id": "synthetic-demo-001",
  "status": "completed",
  "primary_artifacts": ["/app/output/audit.json"],
  "sources": ["manuscript.md", "library.bib"],
  "uncertainties": ["未进行外部真实性或论断支持核验；本例不执行正文改写。"],
  "changes": ["仅盘点，未修改合成稿件与文献库。"]
}
```

这里的 `completed` 表示合成任务明确要求的审计已完成；未执行的正文改写与外部核验不属于该任务范围，只作为能力边界列出，不因此降级。将 `result.json` 同样保存到 `/app/output`，再运行：

```bash
python /skills/weekly-skill/scripts/check_result.py --case /input/case.json --result /app/output/result.json --output-dir /app/output --report /app/output/contract_check.json
```

本例的字段和状态可由其合成合同校验；实际案例的状态词汇、字段类型和产物路径必须服从其原始 `output_contract`，不能照搬本例。

## 4. 独立合成示例，改号后再次验收

使用新的临时目录。将下列两段分别存为 paper.md 和 library.bib，照 usage.md 设置实际路径。要求仅改编号和列表顺序，原样保留代码与正文。

```markdown
记录 `v[1]`。先引乙[2]，再引甲[1]。

# 参考文献
1. 高岚. 甲的比较. 示例刊, 2022.
2. 陆星. 乙的比较. 示例刊, 2023.
```

```bibtex
@article{a,author={高岚},title={甲的比较},journal={示例刊},year={2022}}
@article{b,author={陆星},title={乙的比较},journal={示例刊},year={2023}}
```

```bash
python "$S/scripts/citation_tool.py" inspect --manuscript "$I/paper.md" --library "$I/library.bib" --out "$W/start.json"
python "$S/scripts/citation_tool.py" remap --mapping auto --manuscript "$I/paper.md" --library "$I/library.bib" --out "$O/revised.md" --report "$O/changes.json"
python "$S/scripts/citation_tool.py" inspect --manuscript "$O/revised.md" --library "$I/library.bib" --out "$W/end.json"
python "$S/scripts/citation_tool.py" remap --mapping auto --manuscript "$O/revised.md" --library "$I/library.bib" --out "$W/recheck.md" --report "$W/recheck.json"
```

预期正文为“记录 `v[1]`。先引乙[1]，再引甲[2]。”文末第 1 条陆星，第 2 条高岚。第一次报告中 `identity_checked` 为 true，检查两处前后身份相同。两次成稿 SHA-256 一致。此例未附摘要，不能宣称论断得到支持。若另需转换，用独立期望值文件复核。

```json
{"a":{"year":"2022","authors":["高岚"],"title":"甲的比较"},"b":{"year":"2023","authors":["陆星"],"title":"乙的比较"}}
```

```bash
python "$S/scripts/citation_tool.py" convert --library "$I/library.bib" --expected "$W/expected.json" --out "$O/works.json" --report "$O/fields.json"
```

## 5. 样式边界人工验收示意

| 输入情形 | 成品检查 |
|---|---|
| GB/T 7714—2015 中文期刊示例有作者甲、乙、丙、丁 | 按指定规则列前三人后用“等”，结构化库保留四人及原顺序 |
| GB/T 7714—2015 文献分别为图书和学位论文 | 对应标识为 [M] 和 [D]，根据原件核对出版地、出版者或学位授予单位，不能套入期刊卷期 |
| APA 7 同一作者同一年两篇，题名为 Alpha 与 Beta | 按指定排序确定后缀，正文与列表逐项对应为 2023a 和 2023b；不得按首次引用顺序决定后缀 |
| APA 7 的期刊、图书混排 | 期刊文献核对刊名、卷号斜体，图书核对书名斜体与出版社。非英语书目区分原题与译名 |
| 研究 A 只测平原，研究 B 明确否定山地优势，正文却用 A、B 共同证明山地优势 | 分成两条核验记录，分别记 out_of_scope 和 contradicted。只有获准改内容时才修订论断 |
