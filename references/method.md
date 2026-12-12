# 方法细则

本文件规定跨案例稳定的判定规则。当案任务书、原始 `output_contract` 和指定引用规范优先；不适用项必须有依据。

## 1. 身份、证据与修改的稳定锚点

建议分别使用 `Cxxxx`（论断/引用点）、`Rxxxxxxxxxxxx`（原始文献记录）、`Dxxxxxxxxxxxx`（去重候选）和 `CHxxxx`（原子修改）。若案例已有 ID，则保留原 ID 并建立别名，不替换输入身份。

输入清单记录相对路径、SHA-256、文件类型和解析状态。论断映射至少包含：

```json
{
  "claim_id": "C0001",
  "manuscript_anchor": {"section": "原章节", "line_or_paragraph": "原位置"},
  "claim_text": "需要来源的原句",
  "source_artifact": "原稿相对路径",
  "output_artifact": "成品相对路径",
  "output_anchor": {"section": "成品章节", "line_or_paragraph": "成品位置"},
  "before_citation_text": "修改前引用文本",
  "after_citation_text": "修改后引用文本",
  "record_ids": ["R原始记录"],
  "final_reference_ids": ["最终条目ID"],
  "evidence": [{"source_artifact": "原文相对路径", "source_record_id": "R原始记录", "locator": "PDF页序与印刷页码/章节/图表", "excerpt": "与判断直接相关的原文"}],
  "support": "supported | partially_supported | not_supported | not_verifiable",
  "reason": "说明覆盖范围，而非仅写题名相关",
  "uncertainty": []
}
```

证据定位优先原文页码、章节、图表和精确文本；PDF 页序与论文印刷页码不一致时分别记录。摘要只能支持其实际表达的结论。数据库记录可核验书目信息，不能替代原文语义证据。摘录保持原意和限定条件，不把相关、体外或小样本结果扩大为因果、临床或普遍结论。

## 2. 保守、版本感知的去重判据

先保留每条原始记录，再按以下顺序生成候选：

1. **强标识**：DOI 经过去除 `doi:`、DOI URL 前缀、首尾括号与句末标点后大小写不敏感比较。相同有效 DOI 可判同一记录身份，但冲突字段仍需来源裁决。PMID、arXiv ID 等标识仅在类型明确且规范化规则明确时使用，不能跨标识类型直接相等。
2. **组合字段**：规范题名完全一致，并且完整作者序列与年份一致，可形成高置信候选。仅题名相似、仅第一作者相同或仅年份相同均不足以合并。
3. **版本关系**：预印本—正式版、会议—期刊版须有共享标识、原文相互声明或可信数据库关系。若正式版被任务指定为优先引用版本，可将旧引用指向正式版，但保留预印本 ID、版本关系和字段来源；扩展版内容实质不同则应保持独立。
4. **冲突处理**：年份差异常来自在线优先与正式卷期，卷期页差异可能反映版本变化，均不能静默覆盖。保留各值及来源，并在无法裁决时设 `needs_review`。

每个候选必须落到 `merge`、`keep_separate` 或 `needs_review`。`keep_separate` 也记录判据，尤其是同名作者、同名短篇论文、不同研究共用近似项目名称等易误并情形。合并操作以最终条目 ID 为汇点，把所有引用键、编号和证据映射同步到该 ID。

## 3. 编号更新的事务式顺序

对顺序编码制，以原引用点的稳定 ID 为基准，而不是用全局字符串依次替换：

1. 在全部目标范围内按原规则确定首次出现顺序，包括正文、图表注、脚注、附录和当案指定范围。
2. 先确定去重后的最终文献身份，再为每个身份分配新编号。被合并旧编号构成多对一映射；新增或删除造成其余编号整体平移。
3. 生成完整旧→新映射并检查每个旧引用均有去向。保留共引成员与范围的展开形式，映射后去重、排序，再按目标规范压缩连续范围。
4. 同步更新所有引用位置和交叉引用，按新编号重建文末列表。不能仅替换正文，也不能只重排列表。
5. 以输入快照和修改报告复核差异。再次执行时不应产生额外变化；多对一映射对应的重复文末条目必须已归并。

`citation_tool.py remap` 只负责文本中可明确识别的数字标记，并以新文件保存。它会展开再压缩数字范围，可能规范化组内空格；自动替换后必须检查这些差异。脚本不物理重排多行条目、不更新 Office 域、不处理语义歧义，故不是完整事务的替代品。

著者—出版年制按目标规范核对作者消歧、年份后缀、共引排序和 `et al.` 用法；同一作者同年不同文献的 `2020a/2020b` 必须与列表一致。脚注制保持注释号和文献身份分离，不把脚注号直接当参考文献号。

## 4. 字段映射与目标格式

| 规范字段 | BibTeX 常见字段 | RIS 常见字段 | CSL-JSON 常见字段 | 处理要求 |
|---|---|---|---|---|
| 记录键/ID | citation key | ID | id | 保留原 ID 与最终 ID 映射 |
| 文献类型 | `@article` 等 | TY | type | 不凭期刊名猜类型 |
| 题名 | title | TI/T1 | title | 保留原语言、大小写信息和副题名 |
| 作者 | author | AU/A1 | author | 保留顺序、姓名颗粒度和团体作者 |
| 年份 | year/date | PY/Y1 | issued | 区分在线年与卷期年 |
| 期刊/会议 | journal/booktitle | JO/JF/T2 | container-title | 不用缩写覆盖要求的全称 |
| 卷 | volume | VL | volume | 缺失不补猜 |
| 期 | number/issue | IS | issue | 缺失不补猜 |
| 页码/文章号 | pages | SP/EP | page/article-number | 区分页码范围与文章号 |
| DOI | doi | DO | DOI | 规范化存储，保留原始字段 |
| 出版者 | publisher | PB | publisher | 按文献类型使用 |
| URL/存档 | url/eprint/archive | UR/AV | URL/archive | 不将普通 URL 当 DOI |

CNKI 等导出先识别实际字段标签和编码，再建立当案映射；不要把未经解析的全文字段当作标准 RIS。转换后比较输入与输出字段集合，记录保留、规范化、补充、缺失和冲突，不允许静默字段丢失。

### GB/T 7714—2015 顺序编码制

在当案确实指定该规范时，常用期刊条目骨架为：

```text
主要责任者. 题名[J]. 刊名, 年, 卷(期): 起止页码. DOI.
```

图书、会议论文、学位论文和电子资源分别使用与其实际类型相符的标识，如 `[M]`、`[C]`、`[D]`、`[EB/OL]` 或适用的联机文献组合标识；载体和访问日期按材料与规范处理。作者超过三人时按规范使用“等”或 `et al.`，具体语言形式与当案要求一致。文章号不得伪造成页码，缺少卷或期时保留真实可得结构，不补写虚构占位数字。

### APA 第 7 版著者—出版年制

在当案确实指定 APA 7 时，期刊条目骨架为：

```text
Author, A. A., & Author, B. B. (Year). Article title in sentence case. Journal Title, volume(issue), pages. https://doi.org/...
```

作者列示、`et al.`、斜体、题名大小写和 DOI 展示遵循 APA 7，而不是混用其他版本。非英语文献保留原题名；是否附英文译名按 APA 7 和当案语言要求处理，不把机器翻译冒充原始题名。

目标规范未明确版本时，记录采用的版本及依据；不能一边声称严格遵循某规范，一边省略其版本或选择性混用规则。

## 5. 来源核验的状态语义

分别记录：

- `identity_verified`：已由原文、DOI 注册记录或可信数据库确认该记录身份；
- `metadata_matched`：题名、作者、年份、载体及卷期页等已与具体来源比对；
- `claim_supported`：原文具体位置支持当前句子；
- `metadata_conflict`：不同来源字段不一致；
- `not_verifiable`：当前材料不足以判断；
- `lookup_failed`：解析、网络或工具失败，包含实际错误类型。

DOI 语法有效只是格式检查；DOI 可解析通常只支持身份与部分元数据；数据库主题相关不等于支持论断。三个层次不可合并成一句“来源已核验”。无网络时仍可完成本地身份归一化、原文比对和一致性检查，但外部真实性核验须标为未完成。

## 6. 结构化结果与最小自检

若当案没有更具体的合同，可用 `citation_map.json` 保存完整证据，用 `result.json` 提供合同要求的摘要。建议内部证据结构为：

```json
{
  "case_id": "与输入一致",
  "input_snapshots": [],
  "actions": {
    "citation_placement": {"status": "completed", "scope_count": 0, "processed_count": 0, "unresolved_ids": [], "artifact_refs": [], "items": []},
    "numbering_cross_references": {"status": "not_applicable", "reason": "仅在有依据时使用", "scope_count": 0, "processed_count": 0, "unresolved_ids": [], "artifact_refs": [], "items": []},
    "deduplication": {"status": "completed", "scope_count": 0, "processed_count": 0, "unresolved_ids": [], "artifact_refs": [], "decisions": []},
    "format_conversion": {"status": "partial", "scope_count": 0, "processed_count": 0, "unresolved_ids": [], "artifact_refs": [], "field_changes": [], "limits": []},
    "source_verification": {"status": "partial", "scope_count": 0, "processed_count": 0, "unresolved_ids": [], "artifact_refs": [], "checks": []},
    "claim_reference_consistency": {"status": "completed", "scope_count": 0, "processed_count": 0, "unresolved_ids": [], "artifact_refs": [], "checks": []}
  },
  "number_map": {},
  "uncertainties": [],
  "anomalies": [],
  "changes": []
}
```

`scope_count` 是实际盘点出的目标对象数，`processed_count` 是已处理对象数，`unresolved_ids` 列出二者差异；不能用空数组代替范围计数。去重无候选时应表达为“已检查全部原始记录，候选为 0”，而不是仅凭空决定列表宣称完成。章节、引用点和原始条目分别保留总数及最终去向。

最终自检必须回答：

- 六个动作是否都有状态、覆盖范围和不适用依据？
- 所有原引用点与所有原始条目是否有最终去向？
- 每个正文引用是否唯一解析，每个最终条目是否按要求被引用？
- 所有新增数字、术语和关键论断是否有真实来源或修改记录？
- 去重决定是否有证据，预印本/正式版是否被错误等同？
- 编号、范围、交叉引用、作者—年份后缀是否全稿一致？
- 缺失、冲突、无法判断和运行失败是否分别表达？
- 成品和预览是否真实存在、可编辑或可检查，并与结果 JSON 一致？
- `result.json` 是否严格保留当案 `output_contract` 和 `case_id`？
- 相同输入的重复检查是否稳定，是否只产生有意图的改动？
