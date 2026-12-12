# 使用与维护说明

## 用途与触发范围

本 Skill 用于从实际稿件和文献库完成引用插入、编号同步、去重、格式转换、来源核验及正文—文献一致性检查，并交付可编辑成品和证据链。普通语法润色、没有引用管理需求的写作不触发本 Skill。只有文献库而无稿件的独立格式转换仍应触发，但只执行格式转换及必要的身份核验，其余动作在有依据时标记 `not_applicable`。

## 依赖与安装

- Skill 本体：安装到 Agent 的 Skill 扫描目录。评测平台使用 `/skills/weekly-skill`。
- 辅助脚本：Python 3.8+，标准库即可运行，无第三方包和网络依赖；本次合成回归使用 Python 3.12.14。
- 实际案例：由调用环境提供 `/input/case.json`、当案 `task.md`、稿件、文献库和可能的 PDF。
- 可选外部工具：PDF 文本提取/OCR、Office 或 LaTeX 渲染、DOI/数据库检索。是否可用须在实际环境检查；不可用不会阻止本地盘点，但相应外部核验和预览必须标为未完成。

不需要 API key，不访问作者个人文件，不修改 `/input`。运行时中间文件放 `/app/work`，最终文件放 `/app/output`。

## 一次完整调用

1. 向 Agent 提供稿件、文献库、目标规范及版本、允许修改范围和输出合同，并明确要求使用 `reference-citation-manager`。
2. Agent 读取当案材料，保存输入快照并生成初始盘点。对支持的 UTF-8 文本，可直接运行：

   ```bash
   python /skills/weekly-skill/scripts/citation_tool.py inspect --manuscript /app/work/manuscript.md --library /app/work/library.bib --out /app/work/audit.json
   ```

   多个稿件或文献库通过重复 `--manuscript`、`--library` 传入。多稿件按命令行顺序确定引用锚点。数字引用只通过文末标签中的唯一规范题名匹配解析，不假定文献库导出顺序；多文献库或重复题名造成歧义时必须人工建立身份映射。
3. Agent 阅读任务和来源，完成六类动作。去重候选必须人工/模型审阅证据后决策；数字重排使用完整映射并同步所有位置。
4. 对需要显式数字映射的 UTF-8 文本，可运行：

   ```bash
   python /skills/weekly-skill/scripts/citation_tool.py remap --manuscript /app/work/manuscript.md --mapping /app/work/number_map.json --out /app/work/remapped.md --report /app/work/remap_report.json
   ```

   映射示例为 `{"mapping": {"1": 2, "2": 1}}`。输入和输出同路径时脚本拒绝运行。映射未覆盖识别到的数字时也会失败，避免静默漏改。
5. Agent 重建并核对最终文献表，保存修订稿、结构化文献库、论断—来源映射和修改日志，再次运行盘点及语义复核。
6. 按当案原 `output_contract` 写 `/app/output/result.json`，包含一致的 `case_id`、真实状态、主结果、来源、不确定性和修改记录。实际成品先于引用它的 JSON 保存，并在合同已有字段中列出证据文件。随后运行：
   ```bash
   python /skills/weekly-skill/scripts/check_result.py --case /input/case.json --result /app/output/result.json --output-dir /app/output --report /app/output/contract_check.json
   ```
   非零状态表示已识别规则未通过；警告和自然语言要求仍需人工复核。

## 输入与输出

### 脚本直接支持

- 稿件：UTF-8 Markdown/纯文本中的 `[1]`、数字共引和范围、Pandoc `[@key]`、LaTeX `\cite{key}`；能识别明确参考文献区域内的常见数字条目标签和围栏代码块。
- 文献库：BibTeX、RIS、EndNote XML、CSL 风格或常见记录数组/映射 JSON。
- 输出：审计 JSON、显式映射后的文本和逐行修改报告。

### 需要 Agent 或外部工具处理

- DOCX/Office 域、复杂 LaTeX 宏、脚注系统、著者—出版年消歧、扫描 PDF/OCR、跨章节复杂结构；
- 论断级语义支持、版本关系裁决、冲突字段选择、目标规范排版和文献表物理重排；
- Office/幻灯片/图示的真实 PDF/PNG 预览。

脚本审计无问题不表示引用语义正确。数字样式的方括号也可能出现在数学、数组或其他非引用文本中，故 `remap` 后必须检查逐行差异。当前脚本不自动联网、不自动合并、不自动补字段，也不宣称完成这些工作。

## 异常与降级

| 情况 | 处置 |
|---|---|
| 文献字段缺失 | 保留缺失状态，不猜测；必要时列人工确认项 |
| DOI 语法错误 | 报告具体记录；不等同于文献不存在 |
| 网络或 DOI 解析失败 | 记录实际失败，降级为本地核验，不声称已联网确认 |
| 候选歧义或版本关系不清 | `needs_review`，保留独立记录及冲突 |
| 数字映射不完整 | 脚本以非零状态退出，不保存看似成功的结果 |
| 文献库格式不支持或文件损坏 | 报告具体文件与解析错误；可恢复部分单独交付 |
| 稿件格式不支持 | 不输出空稿冒充成功；说明替代格式及保真限制 |
| 原始材料缺失 | `material_missing`，与无法核验和运行失败分开记录 |
| 预算不足 | 先保留有效部分成品、合同 JSON 和限制，再做低优先级润色 |

## 可复用资源与维护

- `SKILL.md`：任务编排、六动作完成标准和输出约束；
- `scripts/citation_tool.py`：可独立调用的只读盘点和显式编号映射工具；
- `scripts/check_result.py`：检查 `case_id`、机器可读输出合同和声明产物路径；
- `references/method.md`：去重、编号、字段、格式、来源和证据规则；
- `references/example.md`：合成最小示例，不是正式案例结果。

维护时应使用真实失败稿和同一文献库做前后对照，记录可复现输入、实际工具版本、错误类型、人工确认数和修改结果；不要虚构增益分数。新增解析器须测试缺失字段、损坏输入、重复键、多对一合并和重复运行。

GitHub 仓库见 [product-arena-03-429cc14d](https://github.com/bistusuhe/product-arena-03-429cc14d)。

维护者占位符：`YOUR_NAME <YOUR_EMAIL@example.com>`

当前版本：`0.1.0`。许可与第三方资源：脚本和方法为本 Skill 自带文本；无随附第三方库。发布前由维护者补充实际许可证、仓库与维护信息。
