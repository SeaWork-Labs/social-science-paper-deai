# 20 · 英文社科稿支持（v2.2 全面升级）

> **定位**：英文**社科**论文（sociology, education, political science, communication, management, law, economics, anthropology…）的去 AI 味检测与改写，校准到 SSCI/顶刊审稿人标准。
> **不适用**：理工科英文实验论文（原因与中文稿相同，见 `07-boundary.md`）。
> **本页何时加载**：稿件判定为英文（scan 自动判定或 `--lang en`），或用户问「英文论文能改吗」。

---

## 一、语言分流（收到稿子第一件事）

| 稿件情况 | 走哪条路 |
|---|---|
| 中文社科论文 | SKILL.md 主流程（本页不用加载） |
| 英文社科论文 | 本页全流程（Step 1–5 与中文一致，改写口径换成本页） |
| 中文稿 + 英文摘要 | 中文主流程；英文摘要按 S0 合规项处理（长度/结构），不单独走英文流程 |
| 中英混合 | 看 scan 判定（英文占比 ≥70% 才切英文模式）；拿不准时问作者「以哪种语言投稿」 |

```bash
python "<SKILL_DIR>/scripts/scan.py" paper_en.md --lang en --flagged
# 不加 --lang 时自动判定：英文占比 ≥ 70% 且无明显中文段落即切英文模式
```

## 二、与中文流程的三点差异（务必知道）

1. **指数口径**：AI 味指数按中文语料校准。英文稿**只看改写前后的相对下降幅度**（如 40.7 → 18，即改善 56%），**不要**套用中文的 ≤20/≤40/≤60 分级阈值。报告首页已自动附此提示。
2. **S0 投稿合规**：GB/T 7714 文献类型标识（[J]/[M]…）、中文「关键词：」格式等中文标准检查自动跳过。英文稿的参考文献按目标刊体例（APA/Chicago/期刊自家格式）人工核对，`S0-ref-year`（出版年）等通用检查仍然有效。
3. **学科初判**：中文学科信号词初判对英文稿失效。助手会请你直接告知研究领域，然后加载 `00-field-map.md` 对应学科节（各学科「对味话语」条目对英文写作同样有参照价值）。

---

## 三、英文 AI 痕迹「六大破绽」（本页核心）

> 这六类破绽是审稿人与 AI 检测器最先抓到的硬指纹。英文稿改写**按此清单逐项过**，每项都有对应规则 ID 自动检测。

### 破绽① 破折号成瘾（EN2-dash）

- **现象**：GPT 高频使用 em-dash（—），2025 年其输出出现率已超 50%；人类写的英文论文极少使用，出现也多在 1–2 处注释性插入。
- **检测**：`EN2-dash` 抓 ` — `、`--`、`word—word`（紧贴式）三种形态。
- **改法**：改逗号、冒号、括号，或拆成两句。全文保留 ≤2 处。
- ✗ The platform reduced response time from 14 days to 6 days—a remarkable improvement that showcases the potential of digital tools.
- ✓ The platform reduced response time from 14 days to 6 days, a gain we attribute to the triage rule introduced in March 2023 (Section 4).

### 破绽② 复制残留：隐形字符（EN0-nbsp）

- **现象**：从 AI 界面直接复制的文字（尤其参考文献）夹带**不间断空格（U+00A0）**、窄空格、零宽字符。Word 开启「显示编辑标记」后，字间空格左上角出现**小圆圈**——人手打字无法产生，是「从 AI 复制」的直接物证。
- **检测**：`EN0-nbsp` 抓 U+00A0/U+2007/U+2009/U+202F/U+200B–U+200D/U+FEFF。命中处在报告里显示为空白，这不是 bug，是字符本身不可见。
- **改法**：交付前让作者在 Word 里「查找替换」清一遍（查找 `^s` 替换为普通空格，或开启显示编辑标记后逐个删除）。**这属于「痕迹物证」，比文风更危险**——文风可以辩解，隐形字符没法辩解。
- **提示作者**：参考文献最好从数据库（Web of Science / Google Scholar 引用导出）重新导出，而不是从 AI 对话框复制。

### 破绽③ 小标题后加冒号（EN0-headcolon）

- **现象**：AI 生成的章节标题常写成 `Result: XXXX`、`Introduction: Background and Significance`。学术惯例是章节标题直接用 `Results` / `Introduction`，不加冒号。
- **检测**：`EN0-headcolon` 抓常见章节词（Introduction/Methods/Results/Discussion…）后接冒号的标题。
- **改法**：删冒号及其后的说明性赘语。**注意区分**：论文**主标题**带副标题（*Results: Evidence from China*）是顶刊惯例，保留；本规则只针对**章节小标题**。

### 破绽④ 分点排版生硬（EN3-frag）

- **现象**：人类作者的分点内容会整合在同一段落内（First, … Second, … Third, … 连排成文）；AI 却把每个分点强制单独成行（`- xxx` / `1. xxx` 各占一行、无句末标点、行与行之间没有推进关系），排版机械感极强。
- **检测**：`EN3-frag` 抓连续 ≥3 条逐行短条目（自动跳过参考文献区与引用条目）。
- **改法**：论述性内容合并进段落——先总起判断，再依次展开；**真正的列举**（假设 H1/H2/H3、变量定义、访谈提纲）保留条目式没问题。

### 破绽⑤ 连接词滥用（EN2-connhead）

- **现象**：AI 在逻辑关联不强的句子之间强行添加 However / Therefore / Moreover / Furthermore 制造「逻辑感」，实际衔接生硬。人类写作的转折是内容驱动的，不是标签驱动的。
- **检测**：`EN2-connhead` 抓句首连接词；每 500 词超过 3 处即需改写。
- **改法**：用**内容承接**替代逻辑标签——以上一句的具体名词开头：
- ✗ However, existing studies have shown that participation remains limited. Furthermore, it is worth noting that few scholars have examined the micro-mechanisms.
- ✓ These studies share one limit: all measure participation as click frequency, none as deliberation. Whether platforms deepen discussion or merely accelerate it remains an open question.

### 破绽⑥ 内容假大空（EN1-grand / EN1-praise）

- **现象**：AI 不了解细分领域的专业细节，只能泛泛而谈——advance societal development / contribute significantly to the field / have far-reaching implications for society。另据大规模实证研究（Warwick 2025，4820 篇学生论文），AI 生成文本存在**系统性正向偏好**：无论结果如何措辞一律积极（promising / remarkable / valuable insights）。
- **检测**：`EN1-grand` 抓宏大空转表述；`EN1-praise` 抓积极性拔高。
- **改法**：具体化是唯一的解药——换成研究对象 + 可检验的效应：
- ✗ Digital governance will certainly advance societal development.
- ✓ Where grievance platforms operated, petition resolution rates rose 18 percentage points across 14 counties (Table 3); in matched counties without platforms, the change was 2 points.

---

## 四、EN 规则全清单（23 项，v2.2）

> 口径说明：外置 scan_rules.json 含 EN 规则 22 条；下表另含引擎内置段落检测 EN3-frag，合计 23 项 EN 检测。

| 规则 | 层 | 抓什么 | 备注 |
|---|---|---|---|
| EN0-nbsp | L0 | 复制残留隐形字符（Word 小圆圈） | 破绽②，权重最高档 |
| EN0-headcolon | L0 | 小标题后加冒号 | 破绽③ |
| EN1-hype | L1 | delve into / pivotal / crucial / robust / harness / foster / leverage / multifaceted / ever-evolving / landscape of | 实证确认的 LLM 指纹词 |
| EN1-cliche | L1 | shed light on / pave the way / a testament to / navigate the complexities / bridge the gap / meticulous / showcase / intricate / nuanced understanding / tapestry / plethora | 2023 年后文献暴增数倍且成簇出现 |
| EN1-tic | L1 | it is worth noting that / needless to say / when it comes to / in the realm of / there is no doubt that | 整句可删 |
| EN1-opener | L1 | With the rapid development of / In recent years, there has been / has attracted increasing attention / In the digital era | 中式 AI 稿最高频起手 |
| EN1-grand | L1 | advance societal development / contribute significantly to / far-reaching implications | 破绽⑥ |
| EN1-praise | L1 | promising results / remarkable / valuable insights / significant strides | GenAI 正向偏好 |
| EN1-noun | L1 | make a comprehensive analysis of / conduct an in-depth study of / pay attention to the role of | 还原为实义动词 |
| EN1-vague | L1 | a large number of / the vast majority of / to a certain extent / play an important role | 给主体与量级 |
| EN1-vagueattr | L1 | some scholars have argued / studies have shown that / as everyone knows | 换「谁+年份」 |
| EN2-dash | L2 | 破折号成瘾（— / -- / 紧贴式） | 破绽① |
| EN2-neg | L2 | it is not merely X, but rather Y | 「不是A而是B」英文版 |
| EN2-notonly | L2 | not only…but also 成串 | 全文≤2处 |
| EN2-tri | L2 | 抽象名词三连（-ity/-tion/-ness… and…） | 删凑数第三项 |
| EN2-passive | L2 | it is widely believed / has been widely studied / it can be seen that | 换有主体主动句 |
| EN2-connhead | L2 | 句首 However/Therefore/Moreover… 成串 | 破绽⑤，每500词≤3处 |
| EN3-seq | L3 | Firstly / Secondly / Finally 机械序列骨架 | 按论证链重组 |
| EN3-frag | L3 | 分点逐行拆条（≥3条连续短条目） | 破绽④，需判断 |
| EN4-assert | L4 | undoubtedly / without a doubt / there can be no question | 删绝对副词补限定 |
| EN4-causal | L4 | therefore/thus 但无机制词 | 补中介机制 |
| EN6-abs | L6 | always / never / inevitably / will certainly | 加条件与范围 |
| EN6-should | L6 | we should / it is imperative to / urgent need to | 改实然陈述 |

## 五、英文改写对照（高频十二组）

**① EN1-hype**
- ✗ Digitalization plays a pivotal role in empowering community governance.
- ✓ Digitalization gave residents' committees direct access to complaint records, cutting response time from 14 to 6 days.

**② EN1-tic（整句删）**
- ✗ It is worth noting that the reform has changed the power structure of the community.
- ✓ The reform shifted complaint handling from street offices to residents' committees, altering who answers to whom.

**③ EN1-vagueattr**
- ✗ Studies have shown that 83.72% of residents are satisfied.
- ✓ In our 2023 survey of 1,204 households, 83.7% reported satisfaction with the renovation.

**④ EN1-opener（中式起手）**
- ✗ With the rapid development of information technology, e-governance has attracted increasing attention.
- ✓ Two decades of e-governance research established that platforms move services online; whether they move residents into deliberation is far less clear.

**⑤ EN2-neg**
- ✗ Participation is not merely a procedural right, but rather a mechanism of accountability.
- ✓ Participation functions as a mechanism of accountability, beyond its procedural form.

**⑥ EN2-passive**
- ✗ It is widely believed that gentrification displaces original residents.
- ✓ Atkinson (2004) argues that gentrification displaces original residents; our data qualify this claim.

**⑦ EN2-connhead（内容承接替代逻辑标签）**
- ✗ Therefore, we hypothesize that platform use increases participation. However, the effect may vary by district.
- ✓ This reasoning yields our first hypothesis: platform use increases participation. The effect, though, should be uneven—districts with older populations rely on offline channels.

**⑧ EN6-should**
- ✗ We should strengthen institutional support for community participation.
- ✓ Where institutions supporting participation were present, maintenance compliance rose 23%; absent them, the effect vanished.

**⑨ EN1-grand（假大空→具体化）**
- ✗ These findings contribute significantly to the field and have far-reaching implications for society.
- ✓ The findings specify the condition under which platform governance works: it requires, and cannot substitute for, responsive street-level bureaucracy.

**⑩ EN1-cliche（指纹词→朴素动词）**
- ✗ Our analysis sheds light on the intricate mechanisms of participation and paves the way for future research.
- ✓ Our analysis identifies one mechanism behind participation gains: automatic escalation of unresolved complaints after 72 hours.

**⑪ EN2-dash（em-dash→标点重构）**
- ✗ The reform covered 47 communities—roughly a third of the district—and ran for two years.
- ✓ The reform covered 47 communities, roughly a third of the district, and ran for two years.

**⑫ EN3-seq（序列骨架→论证链）**
- ✗ Firstly, we describe the institutional background. Secondly, we present the data. Finally, we discuss implications.
- ✓ The next section traces how the 2021 reform reallocated complaint authority; the data section then tests whether reallocation changed response times; the discussion weighs what this implies for accountable governance.

**共性**：删空转词与模板句，换成「谁 + 对谁 + 通过什么 + 变了多少」。与中文改写完全同源，见 `02-rewrite-playbook.md`。

## 六、顶刊风格校准（教授级英文写作要点）

改完规则命中句后，按下面五条做整体校准——这是 SSCI 审稿人实际在看的指标：

1. **句长波动（burstiness）**：AI 文本句长均匀（CV 常低），人类写作长短交错。目标：均句长 15–24 词，其中穿插 8–12 词的短句下判断、30 词左右的长句给限定。报告头部的「离散度 CV」低于 0.38 即警报（中英文一致）。
2. **证据分级措辞（hedging）**：顶刊作者用 may / tends to / is associated with / suggests，而不是 proves / demonstrates conclusively。但 hedging ≠ 含糊：主张收窄、限定具体（in these 14 counties, for salaried migrants）。
3. **引用融入句法**：不要每条引注都挂在句尾 (Author, 2020)。顶刊做法是把作者写进句子做主语或对照：*Atkinson (2004) argues…, yet Chen's (2019) panel data show…*。全文句尾悬挂引注占比 ≤ 一半。
4. **名词化瘦身**：AI 爱写 the implementation of the policy facilitated the improvement of efficiency。人写：*implementing the policy improved efficiency*。每个「the X of Y」结构都问一遍能否还原成动词。
5. **段落纪律**：一段 = 一个论点 + 一组证据；段首句不必是主题句（AI 爱每段都以总结句开头）；段与段之间靠内容递进而非 However/Moreover 缝合。

## 七、AI 检测器与指数口径（给用户解释用）

- 主流英文检测器（Turnitin AI / GPTZero / Originality）核心看**困惑度（perplexity）**与**突发性（burstiness）**：词选择太「标准」、句长太均匀，都会拉高 AI 概率。本 skill 的改法（具体名词替换指纹词、长短句交错、删模板句）正对着这两个指标。
- 实证基线（可向用户引用）：delve/underscore/intricate/pivotal 等词 2023 年后在学术文献中出现率暴增 700%–1500%，且常**成簇共现**（用 delve 的论文 59% 也用 underscore）——所以清指纹词要**全稿**清，不能只清摘要。
- **不承诺包过检测**：各平台算法随时更新；本 skill 承诺的是显著消除已知指纹 + 提升到能过审稿人的学术质感。英文稿最终以目标平台实测为准。

## 八、中文作者英文稿专项（尤其适配中文语境）

中文作者（含本 skill 主要用户群）的 AI 辅助英文稿，除通用指纹外还有高频「中式 AI 腔」，已在规则中优先覆盖：

1. **模板时代开头**：With the rapid development of… / In recent years, … has attracted increasing attention——这是中文「随着…的快速发展」的直译，`EN1-opener` 专抓。
2. **more and more / obviously / as we all know**：口语化填充，分别落入 EN1-vague / EN1-tic。
3. **References 从 AI 复制**：中文作者常让 AI 生成英文文献再直接复制，隐形字符（破绽②）+ 假文献风险双重叠加——**文献存在性必须逐条核查**（Step 2.5 联网核查对英文稿同样必做）。
4. **语法层面（冠词、单复数、主谓一致）不在本 skill 范围**：如实告知作者用 Grammarly / 目标刊语言编辑服务补一道；本 skill 只管 AI 味与学术质感，不承诺消语言错误。

## 九、英文 S0 检查口径

| 检查项 | 英文口径 |
|---|---|
| 主标题过长 | > 16 词提示（建议 12–15 词；副标题不算） |
| 标题空壳 | "A Study of / Research on / An Analysis of" 开头且无 how/why/机制词 |
| 摘要长度 | > 260 词提示（多数刊 150–200 词）；< 80 词提示过短 |
| 摘要方法/贡献句 | 应出现 this paper / we use / we find / contribution 类 |
| 摘要前 4 句交底 | 缺口（yet/however/little…）→ 方法（using/data…）→ 结果（we find/the results…） |
| 结果空泛 | "provide useful reference / play an important role" 且无数字或 p 值 |
| 引言章节 | 识别 Introduction / Background 标题 |
| 引注标记 | (Author, 2020) / [n] / 脚注均可 |
| 关键词 | 3–8 个；未识别到时提示补 |

## 十、保真闸门（英文稿同样必须过）

- 数字、百分比、p 值、引注 (Author, 2020)、直接引语 "…" 一字不动（英文直引号在英文模式下同样受保护）。
- verify.py 流程不变：`--original .deai/source.txt --revised revised.md`，FAIL 不交稿。
- EN0-nbsp 修复（删隐形字符）不触碰任何数字与引注，可放心批量处理。

## 十一、仍属边界外的情形

- 理工科英文稿（实验报告型）——规则误报严重，勿用。
- 英文文学批评、creative writing——不在社科口径内。
- 英文摘要单段（中文稿的 Abstract 部分）——不需要单独扫，属中文稿 S0 合规项。
- 纯语法校对（冠词/时态/介词）——建议 Grammarly 或期刊语言编辑，本 skill 不承诺。
