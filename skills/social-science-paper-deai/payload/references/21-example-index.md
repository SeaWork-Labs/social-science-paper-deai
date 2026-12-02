# 21 · 改句示例速查索引（拿到报告/句子后 30 秒找到改法）

> **怎么用**：两种查法。
> ① **按症状查**（推荐）——看你的句子长什么样，在「第一部分」找到最像的一行，直接跳到对应例子。
> ② **按报告规则查**——report.md 里每条工单都有规则 ID（如 `L4-assert`），在「第二部分」按 ID 找到改法要点与完整例子。
>
> 完整例子分布在三个文件：`15-examples.md`（10 组对照）、`02-rewrite-playbook.md`（15 个招式）、`08-before-after.md`（全流程 + 6 学科速览）。本页只做导航，不改写原则以 `02` 为准、红线以 `07-boundary.md` 为准。

---

## 第一部分 · 按症状查（我的句子长这样）

| 你的句子长这样 | report 大概率报 | 一句话改法 | 完整例子 |
|---|---|---|---|
| 「……至关重要 / 具有重要意义 / 不可或缺」 | L1-hype / L1-empty | 删评价词，写「谁、对谁、做了什么、变了多少」 | 例1 `15 §例1` |
| 「综上所述 / 由此可见 / 值得注意的是，……」 | L1-filler / L1-llm-tic | 整句删，用实质内容承接 | `15 §例2`、`02 招式2` |
| 「此外，……。另外，……。」成串 | L1-cihai | 段内只留一处，其余用实词承接（证据/转折） | `15 §例2` |
| 「对……进行了深入的分析」 | L1-noun | 「对X进行Y」→「Y了X」：分析了…… | `02 招式8` |
| 「同向同行 / 久久为功 / 落地生根」 | L1-slogan | 政策口号→具体机制描述 | `02 招式7` |
| 「从某种程度上说 / 我们有理由相信 / 正因如此」 | L1-llm-tic | 删掉或换成有信息量的判断 | `02 招式2` |
| 「一是……二是……三是……」整段 | L3-enum-para | 拆段：每点独立成段并给证据，去掉编号壳 | `15 §例3`、`02 招式3` |
| 「首先 / 其次 / 最后」领起多段 | L3-enum-seq | 按论证逻辑（主张→证据→机制）重排，删序列词 | `02 招式15` |
| 「不是A，而是B」反复出现 | L2-neg | 改直陈判断；全文≤2处 | `02 招式15` |
| 「A性、B性、C性」三项并列 | L2-tri / L2-xing | 删凑数项，留两项+一句判断 | `15 §例3`、`02 招式3` |
| 「从……到……」拉大范围凑字 | L2-range | 写具体对象与时点，别拿范围当论据 | `02 招式3` |
| 「……——……——……」破折号连用 | L2-dash | 改逗号/冒号/括号；每千字≤2处 | `02 招式9` |
| 「的的的」长链定语 | L2-de | 拆句或把定语改成短句前置 | `06-readable-style.md` |
| 一句超过 78 字 | L2-long | 一拆二/三：先主干判断，再限定条件 | `15 §例4`、`02 招式10` |
| 段末「……正是……的生动写照 / 彰显了……」 | L3-golden | 全文金句≤2处，其余改平实收束或数据收尾 | `15 §例3` |
| 结尾「必将谱写新篇章 / 注入强大动能」 | L3-sublime | 删升华段，结论只写发现与边界 | `15 §例10` |
| 全文每句都差不多长（节拍器） | L3-rhythm | 判断句压到15字内，论据句放30-50字 | `06-readable-style.md` |
| 「有助于 / 有利于 / 能够促进」无主体 | L6-weak | 写清「谁有助于谁、通过什么、程度多大」 | `02 招式1` |
| 「必将 / 必然 / 毫无疑问」 | L6-abs / L4-assert | 加条件与范围：「在X条件下往往……」 | `15 §例6`、`02 招式5` |
| 「应该 / 必须 / 要」倡议连发 | L6-should | 应然转实然：证据表明什么 | `02 招式6` |
| 「有学者指出 / 研究表明」无出处 | L5-vague / L5-vague2 | 具名：「张三（2020）指出」；查无此人则删 | `15 §例7`、`02 招式14` |
| 「调查显示，83.72%」但全文没说谁调查的 | L4-fakeprec / L5-nosrc | 有源才写精确数；无源改约数或删 | `15 §例7` |
| 通篇论断，没有任何引注/数据 | L4-assert / L4-noev | 三选一：补文献、补数据、或降级为假设 | `15 §例5`、`02 招式4` |
| 「因此 / 所以」但不解释怎么导致的 | L4-causal | 补中介机制：通过什么过程导致 | `04-argument-upgrade.md` |
| 全文没有「然而 / 或许 / 往往」 | L3-nohedge | 论据薄弱处主动让步一次 | `04 §让步段` |
| 全文没跟任何学者观点不同 | L4-dialog / Q-rigor-echo | 写明与谁、在哪一点上不同；构建反例→回应 | `17-argument-craft.md §一`、`02 招式12` |
| 综述=「张三认为…李四认为…」罗列 | REV-nodebate / REV-nameheavy | 画地形→标路线→指出空白→立旗帜 | `15 §例9`、`14-review-paper-guide.md` |
| 标题「新时代背景下……研究」 | S0-title-vague / Q-focus-broadtitle | 压缩为「对象+问题+视角」，删空壳词 | `15 §例10`、`17 §三` |
| 摘要只有意义没有结果 | S0-abs-frontload | 前4句：缺口→问题→方法→量化结果 | `17 §四` |
| 「取得良好效果 / 提供有益参考」 | S0-abs-vague-result | 换具体指标与变化量 | `17 §四` |

**英文稿症状**（详见 `20-english-papers.md §三六大破绽 / §五对照`）：

| 你的英文句子长这样 | report 大概率报 | 一句话改法 | 完整例子 |
|---|---|---|---|
| …—…（em-dash 插入语） | EN2-dash | 改逗号/括号或拆句；全文≤2处 | `20 §五⑪` |
| 参考文献从 AI 复制，Word 里空格带小圆圈 | EN0-nbsp | 查找替换清隐形字符；文献从数据库重导 | `20 §三②` |
| 标题写成 `Results: Effects of…` | EN0-headcolon | 章节标题去冒号（主标题副标题可保留） | `20 §三③` |
| 每个分点单独成行（- xxx / 1. xxx） | EN3-frag | 论述合并成段；真列举保留 | `20 §三④` |
| However, … Furthermore, … 成串开头 | EN2-connhead | 内容承接替代逻辑标签 | `20 §五⑦` |
| delve into / pivotal / shed light on / pave the way | EN1-hype / EN1-cliche | 朴素动词+具体对象 | `20 §五①⑩` |
| With the rapid development of… 开头 | EN1-opener | 直接从研究缺口写起 | `20 §五④` |
| advance societal development / far-reaching implications | EN1-grand | 具体化：谁+对谁+变了多少 | `20 §五⑨` |
| promising results / valuable insights | EN1-praise | 证据评级替代形容词评级 | `20 §五⑨` |
| It is not merely X, but rather Y | EN2-neg | 改直陈判断，全文≤2处 | `20 §五⑤` |
| It is widely believed that… | EN2-passive | Author (2020) argues… | `20 §五⑥` |
| Studies have shown that 83.72%… 无出处 | EN1-vagueattr / L4 | 具名来源或删 | `20 §五③` |

---

## 第二部分 · 按规则 ID 查（report 工单里括着的那个码）

| 规则 ID | 层 | 要点 | 例子入口 |
|---|---|---|---|
| L0-typo / L0-punct / L0-quote / L0-ellip | L0 规范 | 错别字与标点：直接按报告建议改 | `01-trace-taxonomy.md §L0` |
| L1-hype / L1-empty / L1-filler / L1-filler2 | L1 词汇 | 删空转，补实义 | `15 §例1` |
| L1-cihai | L1 | 段首连接词只留一处 | `15 §例2` |
| L1-noun | L1 | 「对X进行Y」→「Y X」 | `02 招式8` |
| L1-slogan / L1-unity / L1-urgent / L1-tour | L1 | 政策/宣传腔转分析语 | `02 招式7` |
| L1-llm-tic / L1-llm-soft / L1-logic3 / L1-abstract | L1 | LLM 高频填充与模板 | `02 招式2` |
| L2-tri / L2-tri2 / L2-neg / L2-range | L2 句法 | 三项并列与排比骨架 | `15 §例3`、`02 招式3` |
| L2-4char / L2-dash / L2-colon | L2 | 标点成瘾（顿号四字格/破折号/冒号） | `02 招式9` |
| L2-de / L2-xing / L2-shi / L2-under / L2-degree / L2-passive | L2 | 句法模板各各击破 | `06-readable-style.md` |
| L2-long | L2 | 超长句一拆三 | `15 §例4` |
| L3-enum-para / L3-enum-seq | L3 结构 | 公文式枚举骨架拆解 | `15 §例3` |
| L3-golden / L3-sublime | L3 | 金句与升华降频 | `15 §例3`、`15 §例10` |
| L3-para-bloat / L3-rhythm / L3-nohedge | L3 | 段落纪律与节奏 | `06-readable-style.md` |
| L3-formula / L3-symm / L3-triad / L3-bold / L3-emoji | L3 | 结构模板化 | `11-structure-review.md` |
| L4-assert / L4-noev | L4 论证 | 论断必须配证据 | `15 §例5`、`02 招式4` |
| L4-causal / L4-logic-sparse | L4 | 因果要给机制，逻辑要显性化 | `04-argument-upgrade.md` |
| L4-fakeprec / L4-airtight | L4 | 假数据零容忍；给反驳留门 | `04`、`17 §一` |
| L4-concept / L4-dialog / L4-limit | L4 | 概念界定/理论对话/边界 | `02 招式11/12/13` |
| L5-vague / L5-vague2 / L5-second / L5-pile / L5-nosrc | L5 引证 | 模糊归因具名、引注规范 | `15 §例7`、`05-citation-norms.md` |
| L6-policy / L6-abs / L6-should / L6-weak / L6-praise | L6 立场 | 限定化、实然化、主体化 | `15 §例6`、`02 招式5/6` |
| S0-title-* | S0 合规 | 标题四查（长/短/旧/空） | `15 §例10`、`17 §三` |
| S0-abs-* | S0 | 摘要：长度/方法句/前4句交底/结果可感知 | `17 §四` |
| S0-kw-* / S0-intro / S0-abs-en | S0 | 关键词/引言/英文摘要 | `12-submission-checklist.md` |
| S0-ref-* | S0 | 文献表八查（对应/重复/体例/卷期页码…） | `15 §例8`、`05-citation-norms.md` |
| S0-blind / S0-fig / S0-fig-vague | S0 | 双盲提醒/图表引用与题注 | `12`、`17 §五` |
| REV-* | REV 综述 | 罗列/只综不述/脱节三大病灶 | `15 §例9`、`14-review-paper-guide.md` |
| Q-sys-* / Q-rigor-* / Q-focus-* / Q-contrib-* / Q-method-* | Q 质量 | 结构齐全度/严谨性/聚焦度/贡献/方法匹配 | `16-quality-check.md` |
| EN0-* / EN1-* ~ EN6-* | 英文稿 | 英文 AI 腔对照改法（六大破绽） | `20-english-papers.md §三/§五` |

---

## 第三部分 · 按学科查（换对味的词）

| 学科 | 例子入口 |
|---|---|
| 马理论/思政、教育学、传播学、管理学、人类学/非遗 | `08-before-after.md §多学科改写速览`（每学科 1 组） |
| 社会学/政治学/法学/经济学/历史学/文学/心理学等 | `00-field-map.md` 对应学科节（话语校准 + 高频误用） |
| 找替换词（空转词→学科对味词） | `03-field-glossary.md` |
