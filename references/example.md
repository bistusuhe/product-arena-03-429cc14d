# 最小调用示例（合成数据，非正式案例结果）

以下输入仅演示接口与去重解释，不代表真实论文、联网核验结果或平台隐藏案例。DOI 使用保留的示例形式，不应据此推断文献真实存在。

## 1. 合成输入

`case.json`：

```json
{
  "case_id": "synthetic-demo-001",
  "output_contract": {
    "fields": ["case_id", "status", "primary_artifacts", "sources", "uncertainties", "changes"]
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

终端摘要应为类似结构；具体记录 ID 由输入哈希生成：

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

若该案例只要求审计，最终 `result.json` 可按其合成合同写成：

```json
{
  "case_id": "synthetic-demo-001",
  "status": "completed",
  "primary_artifacts": ["audit.json"],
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
