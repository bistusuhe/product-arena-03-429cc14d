# 调用、验收与维护

版本 0.2.0。复制整个目录，保留 scripts 下所有模块。安装到 Agent 的 Skill 扫描目录，或明确指定 SKILL.md 的实际路径。平台挂载于 `/skills/weekly-skill`。Python 3.8+ 标准库，无须安装第三方包或提供密钥。本次在 Python 3.12.14 上测试。所有命令中的路径须替换成真实绝对路径，参数含空格须加引号。以下用 `$S` 指安装目录，`$I`、`$W`、`$O` 分别代表输入、工作、输出目录。Linux 可用下列设置，PowerShell 用等价变量赋值并按实际 Python 路径执行。

```bash
S=/skills/weekly-skill
I=/input
W=/app/work
O=/app/output
```

## 选择任务

- 要求审计、校对引用、定位支撑论断的原文时，先盘点再读原文。只审计则不改稿。普通语法润色不触发。
- 单独转换文献库时只给 `--library`。改稿时先读取 case.json、task.md 和全部实际材料，按合同交付可编辑文件、来源、差异与不确定性。非平台使用时按用户指定目录和文件名操作。无 case 文件时如需机器校验，可在 work 生成本地 case，字段示例见 example.md。
- 使用新路径保存产物。失败时可能仍有上次运行的旧文件，按退出码、当前摘要及状态判定，不可直接复用。不要修改或覆盖原始材料。

## 盘点与重编号

```bash
python "$S/scripts/citation_tool.py" inspect --manuscript "$I/paper.md" --library "$I/library.bib" --out "$W/initial.json"
python "$S/scripts/citation_tool.py" remap --manuscript "$I/paper.md" --library "$I/library.bib" --mapping auto --out "$O/revised.md" --report "$O/changes.json"
python "$S/scripts/citation_tool.py" inspect --manuscript "$O/revised.md" --library "$I/library.bib" --out "$W/final.json"
```

1. 核对 counts、issues、exclusions、引用位置、候选、冲突和未知使用状态。多个库和稿件重复传参。数字条目须位于明确的参考文献标题后，用方括号、点号、顿号或右括号标注。默认检查首次出现及文末升序。非数字任务用 `--style other`，普通作者年份和脚注另行复核。
2. 脚本按完整题名及可核对的 DOI 或首作者和年份确认数字身份，证据不足则退回人工。重复键、中文译名、简称和截断题名先逐条对照。别用库的导出次序代替原号。候选只提供建议。大组按记录 ID 汇总，同一首作者同年组超过 100 条跳过模糊比较，0.96 仅为候选阈值，不能作为合并证据。
3. `remap` 使用原文件所有数字引用和文末标签建立映射。单一明确列表会按完整条目排序，保留行末。支持简单围栏、行内代码、常见公式、链接和引文宏的定位符保护。遇到复杂嵌套、混合结构、数组、文末附加文字，必须复核范围和成品，必要时用源格式工具。未标记的英文标识符紧邻数字方括号会进入人工复核。
4. 优先使用 `--mapping auto --library ...`，按首次出现建立新号并逐点核对重排前后记录。显式表可替换 auto，推荐 `{"input_sha256":"原稿摘要","mapping":{"1":2,"2":1}}`。不含摘要的旧式表仅用于已另行核实的输入。旧映射不能重复应用于改后稿。复跑 auto 到新路径验证成稿字节相同。
5. 多对一需在显式表增加 `"merges":{"1":{"keep_old":2,"reason":"已核实的具体证据"}}`，键为目标号，保留旧号必须映射到它。若对应不同库记录，决定内还要有 evidence 和 reviewed_record_ids，列明证据与组内全部 R 编号。强标识冲突时先核实、修正并保存差异。保留原始和最终库，逐项核对冲突并另行归并库字段。未带库的 remap 只提供文本草稿，缺少归并决定时保留各条并标 partial，禁止当成最终稿。解析不清时不要去掉库参数绕过检查。
6. 正文外的图表注、脚注和附录都要登记。多稿共享全局列表时按任务顺序组合正文并保留统一末表。每章有独立且位于章末的列表时，先 `inspect --chapter-local`，再用以下命令。跨章同一记录出现书目正文差异时先统一有依据的字段。仅适用于允许合成一个 UTF-8 文稿的任务。

```bash
python "$S/scripts/citation_tool.py" join --manuscript "$I/a.md" --manuscript "$I/b.md" --library "$I/library.bib" --out "$O/joined.md" --report "$O/join.json"
```

## 纯库、转换及异常恢复

```bash
python "$S/scripts/citation_tool.py" inspect --library "$I/library.bib" --out "$W/catalog.json"
python "$S/scripts/citation_tool.py" convert --library "$I/library.bib" --out "$O/library.json" --report "$O/fields.json"
```

- 可读 UTF-8 BibTeX、RIS、EndNote XML、CSL 风格及常见数组或键值 JSON。部分 CNKI 导出的 RefWorks 标签 RT、A1、T1、JF、YR、VO、IS、SP、DO 以及 %0、%A、%T 等标记可读。其他编码先显式转码并保留原始快照。BibTeX 支持先定义的字符串及拼接，不执行 TeX。坏条目会列位置，能恢复的记录另存部分盘点。空库或全失败返回非零，部分可读须看 status 与 issues，隔离错误再处理。
- 导出支持 .json、.bib、.ris、.xml。报告保留原记录、字段状态和 ID 对照，重点核对类型、作者顺序、年份、刊名、卷期、页码、文章号、出版者、DOI、URL、PMID 和 arXiv。可加 `--expected expected.json`，由原始材料独立整理全体输入键及需核验的字段，例如 `{"a":{"title":"Alpha","year":"2024","authors":["Li, Ann"]}}`。字段不一致、重复键或读入错误时不发布新库。
- 输出是常见字段的交换文件。JSON 中无法从姓名文本可靠分拆的作者按 literal 保存。附加摘要、注释、特殊类型、精确日期、大小写保护和软件专有字段要结合原件及报告检查。不可将通过内部回读等同于第三方软件已验证。目标软件要求特殊格式时另做导入验证。排版和转换分开验收。

## 证据和合同

```bash
python "$S/scripts/evidence.py" --case "$I/case.json" --audit "$W/final.json" --out "$W/template.json"
```

先读原文，按 method.md 将模板填写为 `$O/citation_map.json`。其中 claims 独立登记逐句应查配对，checks 逐条给出核验结果，source_checks 单独核查身份和元数据。仅做局部任务时不强制提交整套证据模板。先保存实际文件再列入结果，严格沿用合同规定的字段。

```bash
python "$S/scripts/check_result.py" --case "$I/case.json" --result "$O/result.json" --output-dir "$O" --report "$O/contract_check.json" --audit "$W/final.json" --evidence "$O/citation_map.json"
```

- 无逐对核验任务可同时省略最后两项。检查器验证常见字段、嵌套类型、枚举、长度和数量等约束；未实现的规则有警告，仍需人工检查自然语言及合同特有约束。非零返回须复核错误。路径检查按角色进行，输出文件必须在 output 内，来源允许在输入目录。
- 输出摘要需列出范围、异常、尚未裁决的 ID、证据与修改位置。不能把不支持、不可核验和缺少材料混作一类。查看独立报告，复核最终稿及文献库，而非只看退出码。

## 富文本和其他格式

- DOCX 先保留原件，分别清点正文、表格、脚注、尾注、页眉页脚、图注及域。以段落文本与 run 偏移对照变更，保留样式、超链接、书签和上标。遇到文献管理器域用对应工具更新，未能刷新域时报告限制。以实际打开的渲染稿核对分页、目录和引用位置。
- PDF 实际提取文本并按页分隔，扫描页再 OCR，记录 PDF 页序、印刷页码和识别不确定性，核查数字和限定语原图。复杂 LaTeX 交给原工具编译复查。若平台所需工具缺失，明确记录无法完成的部分。
- Office 文件保存后用真实渲染工具生成 PDF/PNG 并逐页检查。校验时加 `--previews 清单.json`。清单是数组，每项含 source、source_sha256、renderer、pages、previews（整份 PDF 或逐页 PNG 的路径数组）、checked_pages（从 1 起的已检页号数组）、failed_pages。相对路径按输出目录解析。检查器只能验证清单、源哈希和基本文件结构，视觉结果由 Agent 实际核查。

## 维护与许可

运行 `python -B -m unittest discover -s tests` 复查常见失效模式。复用或反馈请联系[提交仓库维护者](https://github.com/bistusuhe/product-arena-03-429cc14d)。本包只含项目文本和标准库脚本。仓库未附独立开源许可证，本版不代权利人授予新的许可。实际使用及分发以权利人授权为准。
