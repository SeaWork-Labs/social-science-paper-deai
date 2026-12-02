#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scan.py — 社科论文 AI 痕迹确定性扫描器（零依赖，仅标准库）

作用：在模型阅读全文之前，用规则先把"哪里有AI味、有多重、属于哪一层"机械算出来。
模型只需要读几百行报告 + 改被点名的句子，不必把整篇论文吞进上下文。

用法：
    python scan.py 论文.docx
    python scan.py 论文.md -o .deai --top 60
    python scan.py 论文.txt --protect 术语表.txt --flagged
    python scan.py 论文.docx --format json --quiet

产出（默认写到 <输入同目录>/.deai/）：
    index.json    段落/句子切分 + 字符偏移 + 保护区 → 供 patch.py 精准回填
    report.md     人读的诊断报告（AI味指数、六层得分、按严重度排序的工单）
    flagged.md    仅命中句原文（加 --flagged 时生成，供模型定向改写）

六层检测：
    L1 词汇层  空转学术词、AI高频虚词、宣传文旅腔
    L2 句法层  三项并列、否定式排比、四字格堆叠、长句、连接词密度
    L3 结构层  小标题同构、公式化章节、段落均齐、Markdown 残留
    L4 论证层  论断堆叠无证据、概念未界定、无理论对话、反例缺席
    L5 引证层  模糊归因、无源数据、引注扎堆、二手转引
    L6 立场层  政策话语替代分析、绝对化断言、应然句堆叠

设计原则：直接引语（“…”「…」）内部一律不判罚——别人的原话不能改。
"""

import argparse
import json
import math
import os
import re
import sys
import zipfile
from html import unescape

# 友好错误提示共用模块（与本脚本同目录）
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from errs import CnParser, check_input, die, die_locked  # noqa: E402
import runtime  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ---------------------------------------------------------------- 规则定义
# 每条：(id, 层, 说明, 正则, 权重, 处理建议)
# 权重越高＝越像 AI 特征。低权重项标注"需判断"，命中≠必改。

# ---------------------------------------------------------------- 规则定义（外置为 scan_rules.json）
# 每条：(id, 层, 说明, 正则, 权重, 处理建议)；权重越高＝越像 AI 特征。
# 调阈值 / 词表不用改引擎：直接编辑同目录的 scan_rules.json 即可。
_RULES_PATH = runtime.find_resource("scan_rules.json") or os.path.join(_HERE, "scan_rules.json")
if not os.path.exists(_RULES_PATH):
    die("找不到 scan_rules.json（应与 scan.py 同目录，或在工作目录内）：" + _RULES_PATH,
        ("技能脚本与规则文件被分散到了不同目录",),
        ("把 scan_rules.json 与 scan.py 放在同一目录，或用 --workspace 指向含该文件的目录",))
try:
    with open(_RULES_PATH, "r", encoding="utf-8") as _rf:
        RULES = json.load(_rf)
except Exception as _e:
    die("scan_rules.json 解析失败：" + str(_e))
COMPILED = [(rid, layer, label, re.compile(pat), w, act) for rid, layer, label, pat, w, act in RULES]

# 重新导出规则数据（开发/调阈值用，不改动引擎）：DUMP_RULES=1 python scan.py
if os.environ.get("DUMP_RULES"):
    import json as _json
    with open(_RULES_PATH, "w", encoding="utf-8") as _df:
        _json.dump(RULES, _df, ensure_ascii=False, indent=1)
    print("DUMP_RULES_OK", _RULES_PATH)
    sys.exit(0)


LAYER_NAMES = {
    "L0": "规范层·错别字与标点",
    "L1": "词汇层·空转与宣传腔",
    "L2": "句法层·公式化句型",
    "L3": "结构层·模板化骨架",
    "L4": "论证层·论断堆叠",
    "L5": "引证层·悬浮与模糊",
    "L6": "立场层·政策话语与绝对化",
    "S0": "投稿合规层·格式与文献规范",
    "Q": "学术质量层·系统性与严谨性",
}
# 写作痕迹层（计入 AI 味指数）
WRITING_LAYERS = ["L0", "L1", "L2", "L3", "L4", "L5", "L6"]
# 每层饱和尺度：加权命中/千字 达到该值时该层得分≈63
LAYER_SCALE = {"L0": 6.0, "L1": 9.0, "L2": 7.0, "L3": 3.5, "L4": 3.0, "L5": 2.5, "L6": 5.0, "S0": 8.0, "Q": 8.0}
LAYER_WEIGHT = {"L0": 0.08, "L1": 0.15, "L2": 0.17, "L3": 0.13, "L4": 0.24, "L5": 0.10, "L6": 0.13, "S0": 0.0, "Q": 0.0}

# v2.5 体裁 / 体制感知（P0-D）：不同体裁对痕迹层权重有差异，用于重标定 AI 味指数合成。
# 仅缩放 index 合成权重，各层「得分」本身不变，便于同稿跨体裁对照。
GENRE_PROFILES = {
    "journal": {},                                   # 期刊论文：基准权重，不调整
    "thesis":  {"L1": 0.90, "L6": 0.85},             # 学位论文：允许更多「本文研究发现」类总结，应然句略宽容
    "grant":   {"L4": 1.15, "L6": 1.10, "Q": 1.10},  # 课题申报书：更看重问题聚焦 / 贡献鲜明 / 论证严谨
    "report":  {"L0": 1.10, "S0": 1.20},             # 咨询 / 决策报告：更看重格式规范与合规
}
GENRE_LABEL = {"journal": "期刊论文", "thesis": "学位论文", "grant": "课题申报书", "report": "咨询报告"}

# 高置信度错别字对照表（错→对）。只收确定错误的；需语法判断的（的地得/度渡等）不收。
TYPOS = {
    "迫不急待": "迫不及待", "按耐不住": "按捺不住", "既使": "即使", "既便": "即便",
    "另人": "令人", "一如继往": "一如既往", "人才倍出": "人才辈出", "不可或却": "不可或缺",
    "言简意骇": "言简意赅", "穿流不息": "川流不息", "出奇不意": "出其不意", "布署": "部署",
    "按步就班": "按部就班", "世外桃园": "世外桃源", "甘败下风": "甘拜下风", "走头无路": "走投无路",
    "饮鸠止渴": "饮鸩止渴", "竟争": "竞争", "侯选": "候选", "报歉": "抱歉", "增涨": "增长",
    "面面具到": "面面俱到", "蜂涌": "蜂拥", "缈茫": "渺茫", "幅射": "辐射", "振撼": "震撼",
    "峻工": "竣工", "廖廖无几": "寥寥无几", "必竟": "毕竟", "试目以待": "拭目以待",
    "变本加利": "变本加厉", "浮想连翩": "浮想联翩", "墨守陈规": "墨守成规", "功亏一匮": "功亏一篑",
    "好高鹜远": "好高骛远", "嘎然而止": "戛然而止",
}

# 证据标记：段落里有这些，说明不是纯论断
EVIDENCE_RE = re.compile(
    r"\[\d+\]|（[^（）]{2,30}[,，]\s*\d{4}|\([^()]{2,30},\s*\d{4}"
    r"|\d+(\.\d+)?%|\d{4}年|\d+(\.\d+)?(人|名|份|例|次|万|亿|元|个)"
    r"|例如|据.{0,6}(统计|调查|显示|报道)|访谈|问卷|田野|个案|案例|表\s*\d|图\s*\d|注："
)
ASSERT_RE = re.compile(r"是|应|必须|需要|要|关键|核心|重要|决定|意味着|体现|反映|表明")
# 显性逻辑连接词全集（v1.11 扩充）：原表过窄，把「因而/所以/但/然而/却/于是/尽管」等
# 常用连接排除在外，导致逻辑严谨的好稿被误判为「连接过疏」。
CONNECT_RE = re.compile(
    r"(因此|因而|因为|所以|致使|使得|导致|进而|从而|由此|由于|可见|但|但是|然而|不过|"
    r"却|于是|尽管|虽然|即便|相反|反过来|这样一来|基于此|有鉴于此|故此|，故|，则|"
    r"在此基础上|同时|一方面|换言之|具体来说|具体而言|也就是说|"
    r"不仅[^。；]{1,14}(?:更|也|还))")
# 全文是否有「自己的数据」基础设施：无问卷/样本/N= 却出现精确百分比，是 AI 编数据的典型指纹
OWN_DATA_RE = re.compile(
    r"(问卷|样本量|样本为|有效问卷|N\s*=\s*\d|n\s*=\s*\d|访谈了|访谈对象|课题组|"
    r"我们(于|在)\s*(19|20)\d{2}年?\s*(进行|开展)|(19|20)\d{2}年\d{1,2}月.{0,12}(调查|调研|访谈|田野)|"
    r"数据库|统计年鉴|档案(藏|馆)|原始(记录|账册|材料))")
# 句内「结果汇报词」：出现即视为数字有交代，不判罚
SELF_SAFE_RE = re.compile(
    r"(表\s*\d|图\s*\d|系数|效应量?|显著|相关|平均值?|中位|"
    r"每(提升|增|减|变|提高|降|移动|压缩)|升至|降至|缩短|提前|R2|R²|p\s*[<＜=])")
# 句内「自称研究」词：只有在全文确实交代了数据基础设施时才认账
SELF_NEEDS_DATA_RE = re.compile(
    r"(本(文|研究|次)|笔者|课题组|问卷|访谈|受访者?|被试|样本|"
    r"调查(显示|数据|中)|调研(显示|数据)|统计(数据|年鉴)|我们(的)?(调查|样本|问卷|访谈))")


def self_evidence(sent_text, has_own_data):
    """句内数字是否有可信来源。返回 True = 有来源，不判罚。

    关键点：旧版把「调查显示/受访者」无条件列入白名单，于是
    「调查显示，83.72%的受访者表示满意」这种 AI 编数据最高频的句式被整体放过。
    现在改为：自称调查/样本的句子，必须全文确有问卷|样本量|N=|档案 等基础设施才认。
    """
    if SELF_SAFE_RE.search(sent_text):
        return True
    if SELF_NEEDS_DATA_RE.search(sent_text):
        return has_own_data
    return False
CITE_RE = re.compile(r"\[\d+(?:[-–,，]\s*\d+)*\]|（[^（）]{2,40}[,，]\s*\d{4}[a-z]?(?::\s*[\d\-–]+)?）|\([^()]{2,40},\s*\d{4}[a-z]?\)")
QUOTE_RE = re.compile(r"“[^”]{1,400}”|「[^」]{1,400}」|『[^』]{1,400}』")
# 英文稿：直引号是规范写法，需在保真闸门里同样受到保护（中文稿不启用，避免误保护）
QUOTE_RE_EN = re.compile(r"“[^”]{1,400}”|「[^」]{1,400}」|『[^』]{1,400}』|\"[^\"\n]{2,400}\"")
# 英文稿跳过的中文专属规则（套在英文上必误报）
EN_SKIP_RULES = {"L0-quote", "L0-punct", "L0-typo", "L2-4char", "L2-xing", "L2-shi",
                 "L2-under", "L2-degree", "L2-passive", "L2-de", "L1-slogan",
                 "L1-unity", "L1-llm-tic", "L1-llm-soft", "L1-urgent", "L1-cihai",
                 "L1-logic3", "L1-abstract", "L1-tour", "L1-noun", "L3-enum-para",
                 "L3-enum-seq", "L6-policy", "L5-second", "L5-pile"}
NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")
CONNECT_HEAD_RE = re.compile(r"^\s*(因此|然而|同时|此外|另外|首先|其次|再次|最后|一方面|另一方面|总之|并且|而且|不过|但是)")

FORMULA_HEADING_RE = re.compile(r"挑战与展望|问题与(对策|建议|展望)|存在的?问题|对策建议|未来展望|结语与展望|反思与展望|困境与出路|现状与问题")
# 公文式枚举起手：一是/二是/三是、其一/其二、首先/其次/再次/最后、（一）（二）（三）、第N
ENUM_HEAD_RE = re.compile(
    r"^\s*(?:#{0,6}\s*)?(?P<tok>（[一二三四五六七八九十]+）|\([一二三四五六七八九十]+\)|"
    r"第[一二三四五六七八九十]+[，、．.、]|"
    r"一是|二是|三是|四是|五是|六是|其一|其二|其三|其四|"
    r"首先|其次|再次|最后|一方面|另一方面)[，、：:]?")
SYMM_SUFFIX_RE = re.compile(r"(困境|路径|机制|逻辑|进路|审思|考察|向度|意蕴|张力|图景|表征|理路|镜鉴|启示)$")

# 学科信号词：用于自动初判研究领域（免问答，猜错由用户纠正，成本极低）
FIELD_HINTS = {
    "社会学": "社会资本 布迪厄 吉登斯 涂尔干 韦伯 费孝通 结构功能 阶层 阶层流动 社区治理 民间信仰 宗族 乡土 社会行动者 互动仪式",
    "人类学/民族学": "民族志 田野调查 深描 格尔茨 列维-斯特劳斯 亲属制度 仪式 萨满 口述史 地方性知识 文化遗产 非遗 传承人 民俗",
    "马理论/思政": "马克思主义 思政 课程思政 立德树人 意识形态 三全育人 大思政课 习近平新时代中国特色社会主义思想 铸魂育人 劳动教育 党建",
    "教育学": "教学 课程改革 高职 职业教育 人才培养 产教融合 校企合作 教学改革 学情 双高 教学评价 课程体系 实训",
    "传播学": "媒介 传播 受众 议程设置 话语分析 短视频 平台算法 媒介化 主流媒体 舆论 跨文化传播 符号传播",
    "管理学/公共管理": "组织 绩效 激励 治理结构 供应链 人力资源 行政管理 政务服务 绩效评估 协同治理 公共政策 领导力",
    "法学": "法治 合同 司法 立法 权利义务 行政法 民法典 宪法 侵权 责任构成 法律适用 法秩序",
    "经济学": "GDP 通胀 供需 面板数据 实证检验 边际 弹性 回归分析 区域经济 产业结构 计量经济 变量显著性",
    "历史学": "清代 民国 方志 史料 考证 档案 近代史 史实 爬梳 史学研究 断代 史料辨伪",
    "文学/语言学": "叙事 意象 修辞 审美 文本细读 话语批评 语法 语用 方言 翻译研究 作家作品 文学批评",
    "心理学": "心理 量表 因素分析 信效度 被试 实验组 对照组 认知 情绪调节 心理健康 中介效应",
    "艺术学": "艺术创作 美术 设计学 音乐 戏曲 工艺美术 视觉艺术 艺术表现 审美意象 创作实践",
}


# ---------------------------------------------------------------- 读入
def read_docx(path):
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    xml = xml.replace("<w:tab/>", "\t").replace("<w:br/>", "\n")
    blocks = []
    for m in re.finditer(r"<w:p\b[^>]*>(.*?)</w:p>|<w:p\b[^>]*/>", xml, re.S):
        body = m.group(1) or ""
        style = re.search(r'<w:pStyle w:val="([^"]+)"', body)
        lvl = 0
        if style:
            hm = re.search(r"(\d)", style.group(1))
            if "eading" in style.group(1) or "标题" in style.group(1):
                lvl = int(hm.group(1)) if hm else 1
        txt = unescape("".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", body, re.S)))
        txt = txt.strip()
        if txt:
            blocks.append(("#" * lvl + " " + txt) if lvl else txt)
    return "\n\n".join(blocks)


def load_text(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".docx":
        return read_docx(path)
    for enc in ("utf-8", "utf-8-sig", "gbk", "gb18030"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, LookupError):
            continue
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


# ---------------------------------------------------------------- 英文稿支持（v1.12）
# 中文规则表按中文语料校准，直接套在英文稿上会大面积误报（如 L0-quote 会把英文直引号
# 判成「西文引号」、L3-para-bloat 的 280 字阈值在英文里只是一个普通段落）。
# 因此：语言自动判定 → 英文稿走独立的英文词表与阈值，中文行为保持逐字不变。
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
LATIN_RE = re.compile(r"[A-Za-z]")
EN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'\-]*")

# 英文缩写：句点后不切句
EN_ABBR = {
    "al.", "e.g.", "i.e.", "cf.", "vs.", "etc.", "fig.", "figs.", "no.", "nos.",
    "dr.", "prof.", "mr.", "mrs.", "ms.", "pp.", "vol.", "vols.", "ed.", "eds.",
    "approx.", "inc.", "ltd.", "st.", "ibid.", "viz.", "resp.", "min.", "max.",
    "jan.", "feb.", "mar.", "apr.", "jun.", "jul.", "aug.", "sep.", "sept.",
    "oct.", "nov.", "dec.",
}
# 英文显性逻辑连接词（治 L4-logic-sparse）
CONNECT_RE_EN = re.compile(
    r"\b(therefore|thus|hence|because|since|so that|consequently|as a result|"
    r"thereby|moreover|furthermore|however|but|yet|whereas|although|though|"
    r"nevertheless|nonetheless|by contrast|in contrast|instead|accordingly|"
    r"in turn|in other words|that is|specifically|namely|"
    r"not only\b[^.]{1,60}\b(?:but also|but)\b)", re.I)
# 英文数据基础设施信号（治 L4-fakeprec / L5-nosrc 误放 AI 编数据）
OWN_DATA_RE_EN = re.compile(
    r"(questionnaire|survey(ed)?|interview(ed|s)?|respondents|participants|"
    r"\bN\s*=\s*\d|\bn\s*=\s*\d|sample of|our sample|the sample|dataset|"
    r"we (conducted|carried out|administered|collected)|fieldwork|field work|"
    r"archive|archival|census|yearbook|regression|panel data|wave[s]? of)", re.I)
# 英文数据句内「结果汇报词」
SELF_SAFE_RE_EN = re.compile(
    r"(table\s*\d|figure\s*\d|fig\.\s*\d|coefficient|effect size|significant|"
    r"correlat|mean|median|odds ratio|p\s*[<≤=]|\bR2\b|R-squared|\bfound that\b)", re.I)
SELF_NEEDS_DATA_RE_EN = re.compile(
    r"(our (survey|study|sample|data|analysis|interviews|questionnaire)|"
    r"we (surveyed|interviewed|collected|observed|found)|the respondents|"
    r"the participants|\bin this study\b|\bthis paper\b.{0,20}(survey|data|sample))", re.I)
# 英文转折/犹豫（治 L3-nohedge）
HEDGE_RE_EN = re.compile(
    r"\b(however|yet|whereas|although|though|nevertheless|nonetheless|"
    r"perhaps|maybe|may|might|could|tend[s]? to|likely|unlikely|arguably|"
    r"to some extent|in part|partly|largely|generally|in most cases|seems?)\b", re.I)
# 英文核心概念界定（治 L4-concept）
CONCEPT_RE_EN = re.compile(
    r"(is defined as|we define|refers to|is understood as|by\b.{1,40}\bwe mean|"
    r"conceptualize[d]?|operationalize[d]?|is here understood)", re.I)
# 英文段末拔高（治 L3-golden）
GOLDEN_RE_EN = re.compile(
    r"\b(undoubtedly|it is (therefore )?clear that|this (fully )?demonstrates|"
    r" bears witness to|testifies to|a living fossil|"
    r"paves the way|lights the way|marks a new era|opens a new chapter)\b", re.I)
# 英文口号式升华（治 L3-sublime）
SUBLIME_RE_EN = re.compile(
    r"\b(will surely|is bound to|a new journey|a new chapter|a new blueprint|"
    r"inject.{0,12}momentum|write a new|brighter future|sail toward)\b", re.I)
# 英文堵死反驳（治 L4-airtight）
AIRTIGHT_RE_EN = re.compile(
    r"\b(beyond doubt|without doubt|no doubt|self-evident|undisputable|"
    r"unquestionabl|the only (possible )?(explanation|answer|path)|"
    r"irrefutable|incontestable|hard fact)\b", re.I)
# 英文模糊归因（已并入 EN-* 规则表，此处保留给 L5 复用）
VAGUE_RE_EN = re.compile(
    r"\b(some scholars|researchers have argued|it is well known|"
    r"as everyone knows|studies have shown that|practice has proved)\b", re.I)
# 英文证据标记（段落有这些即不算纯论断）
EVIDENCE_RE_EN = re.compile(
    r"(\[\d+\]|\((?:[A-Z][A-Za-z-]+(?: et al\.)?,?\s*(?:19|20)\d{2}[a-z]?)\)"
    r"|\d+(\.\d+)?%|\b(19|20)\d{2}\b|"
    r"\b(for example|for instance|according to|as shown in|as reported|"
    r"table\s*\d|figure\s*\d|fig\.\s*\d|appendix)\b|"
    r"\b(interview|survey|questionnaire|fieldwork|case study|the data|"
    r"we found|we observed|archival)\w*)", re.I)
# 英文论断动词（判定论断堆叠段）
ASSERT_RE_EN = re.compile(
    r"\b(is|are|should|must|need(s)? to|ought to|key|crucial|essential|"
    r"central|determines?|implies?|reflects?|shows? that|demonstrates? that|"
    r"means that|suggests? that)\b", re.I)
# ---- 与中文原规则等价的中/英成对正则（中文分支逐字保持 v1.11 行为）----
ZH_CAUSAL_RE = re.compile(r"(因此|从而|使得|导致|促使|决定了)")
CAUSAL_RE_EN = re.compile(
    r"\b(therefore|thereby|thus|leads? to|led to|results? in|resulting in|"
    r"causes?|drives?|determines?|gives rise to)\b", re.I)
ZH_CONCEPT_RE = re.compile(r"(是指|所谓|界定为|操作化|定义为|本文所(说|称|指)的|内涵界定)")
ZH_DIALOG_RE = re.compile(r"(不同于|与.{1,12}不同|相反|争论|分歧|商榷|质疑|挑战了|回应了|补充了.{0,10}的观点|有别于)")
DIALOG_RE_EN = re.compile(
    r"\b(unlike|in contrast to|differs? from|contrary to|we argue against|"
    r"challenges? the|contested|debate|disagreement|dispute|"
    r"contradicts?|our account differs)\b", re.I)
ZH_LIMIT_RE = re.compile(r"(局限|边界|例外|反例|不足之处|有待|需谨慎|无法解释|不适用于|未能)")
ZH_SUBLIME_RE = re.compile(
    r"(必将|新征程|新篇章|新蓝图|注入[^，。；]{0,6}动能|谱写[^，。；]{0,10}(篇章|华章)|奏响|"
    r"扬帆(起航)?|宏伟画卷|美好明天|更加辉煌|行稳致远)")
ZH_HEDGE_RE = re.compile(
    r"(然而|但是|但|可是|不过|或许|可能|也许|往往|未必|在一定程度上|似乎|大体上|一般而言|倾向于)")
ZH_GOLDEN_RE = re.compile(
    r"(正是|无疑是|恰恰|本质上|归根结底|彰显了?|折射出|昭示着|见证了|承载着?|不可忽视|"
    r"不可或缺|精神力量|生生不息|薪火相传|活化石|融为一体|交相辉映)")
LIMIT_RE_EN = re.compile(
    r"\b(limitation|limited|caveat|exception|counterexample|"
    r"does not (?:hold|apply|explain)|fails to|cannot explain|"
    r"should be (?:treated|interpreted) with caution|boundary condition)\w*", re.I)


def detect_lang(text):
    """判定稿件语言，返回 'en' / 'zh'。

    只有**明显英文主导**才切英文模式；中文论文里的英文摘要、英文参考文献
    不会把整篇误判为英文稿（这也是 v1.12 之前英文稿几乎不可用的原因之一）。
    """
    t = text[:30000]
    cjk = len(CJK_RE.findall(t))
    lat = len(LATIN_RE.findall(t))
    if cjk + lat < 120:
        return "zh"
    if cjk == 0 and lat >= 120:
        return "en"
    return "en" if cjk < 0.10 * (cjk + lat) else "zh"


def is_en_seg(t):
    """句/段是否以英文为主（用于英文切句与阈值换算）。"""
    cjk = len(CJK_RE.findall(t))
    lat = len(LATIN_RE.findall(t))
    return lat >= 12 and cjk < 0.15 * max(lat, 1)


def eff_len(t):
    """句长：中文按字（与原算法逐字一致），英文主导按词折算。

    英文一句 20 词≈100 字符，若按字符算会被 L2-long（≥78）整篇误报。
    """
    cjk = len(CJK_RE.findall(t))
    words = len(EN_WORD_RE.findall(t))
    if cjk >= words:
        return len(re.sub(r"[^\u4e00-\u9fa5a-zA-Z]", "", t)), False
    return cjk + int(words * 2.2), True


def _en_is_abbrev(text, i):
    """英文句点 i 处是否为缩写 / 小数点 / 单字母人名缩写（不切句）。"""
    if text[i] == ".":
        if i > 0 and i + 1 < len(text) and text[i - 1].isdigit() and text[i + 1].isdigit():
            return True  # 3.14
    m = re.search(r"([A-Za-z][A-Za-z.]*)$", text[:i + 1])
    if not m:
        return False
    w = m.group(1)
    if w.lower() in EN_ABBR:
        return True
    return len(w) == 2 and w[0].isupper() and w[1] == "."  # J. Smith


def split_sentences_en(text, base):
    """ASCII 主导文本按英文句点切句，缩写/小数点/人名缩写处不切。
    返回 [(start, end, sent)]，偏移约定与 split_sentences 一致。"""
    out, start, i, n = [], 0, 0, len(text)
    while i < n:
        if text[i] in ".!?":
            j = i + 1
            while j < n and text[j] in "\"'\u2019\u201d)":
                j += 1
            if j < n and text[j].isspace():
                k = j
                while k < n and text[k].isspace():
                    k += 1
                if k < n and (text[k].isupper() or text[k].isdigit() or text[k] in "\"'("):
                    if not _en_is_abbrev(text, i):
                        seg = text[start:j].strip()
                        if seg:
                            off = start + (len(text[start:j]) - len(text[start:j].lstrip()))
                            out.append((base + off, base + j, seg))
                        start = k
                        i = k
                        continue
        i += 1
    tail = text[start:].strip()
    if tail:
        off = start + (len(text[start:]) - len(text[start:].lstrip()))
        out.append((base + off, base + len(text.rstrip()), tail))
    return out


# ---------------------------------------------------------------- 切分
SENT_END = "。！？；!?;…"


def split_sentences(text, base):
    """按中文句末标点切句，跳过括号/引号内部。返回 [(start, end, sent)]。"""
    out, start, depth = [], 0, 0
    pairs = {"（": "）", "(": ")", "“": "”", "「": "」", "《": "》", "【": "】", "[": "]"}
    closers = set(pairs.values())
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in pairs:
            depth += 1
        elif ch in closers and depth > 0:
            depth -= 1
        elif ch in SENT_END and depth == 0:
            j = i + 1
            while j < len(text) and text[j] in SENT_END + "”』」)）":
                j += 1
            seg = text[start:j].strip()
            if seg:
                off = start + (len(text[start:j]) - len(text[start:j].lstrip()))
                out.append((base + off, base + j, seg))
            start = j
            i = j
            continue
        i += 1
    tail = text[start:].strip()
    if tail:
        off = start + (len(text[start:]) - len(text[start:].lstrip()))
        out.append((base + off, base + len(text.rstrip()), tail))
    return out


def segment(text):
    """切成 blocks（段落/标题），每个 block 内切句，记录字符偏移。"""
    blocks, pos, in_code = [], 0, False
    for raw in text.split("\n"):
        line = raw.strip()
        ln_start = pos
        pos += len(raw) + 1
        if line.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not line:
            continue
        btype, level = "para", 0
        hm = re.match(r"^(#{1,6})\s*(.+)$", line)
        if hm:
            btype, level = "heading", len(hm.group(1))
        elif re.match(r"^(第[一二三四五六七八九十百]+[章节部分]|[一二三四五六七八九十]+[、.．]|\d+(\.\d+)*[、.．\s])\s*\S{0,40}$", line) and len(line) <= 42:
            btype, level = "heading", 2
        elif line.startswith("|") or re.match(r"^[-*+]\s", line) or re.match(r"^!\[", line):
            btype = "other"
        offset = ln_start + (len(raw) - len(raw.lstrip()))
        blocks.append({
            "id": "P%d" % (len(blocks) + 1),
            "type": btype, "level": level,
            "start": offset, "end": offset + len(line),
            "text": line,
            "sents": [],
        })
    for b in blocks:
        if b["type"] == "para":
            sents = []
            # 英文稿：中文句末标点切不断英文句，需按英文句点二次切分。
            # 只对「以英文为主的片段」启用，中文段落逐字保持原样。
            for (s, e, t) in split_sentences(b["text"], b["start"]):
                if is_en_seg(t) and re.search(r"[a-z]{2}[.!?]\s", t):
                    sents.extend(split_sentences_en(t, s))
                else:
                    sents.append((s, e, t))
            for k, (s, e, t) in enumerate(sents, 1):
                b["sents"].append({"id": "%sS%d" % (b["id"], k), "start": s, "end": e, "text": t})
        else:
            b["sents"].append({"id": b["id"] + "S1", "start": b["start"], "end": b["end"], "text": b["text"]})
    return blocks


def protected_spans(text, lang="zh"):
    """直接引语区间：内部不判罚（不能改别人的原话）。英文稿同时保护 ASCII 双引号。"""
    rx = QUOTE_RE_EN if lang == "en" else QUOTE_RE
    return [(m.start(), m.end()) for m in rx.finditer(text)]


# ---------------------------------------------------------------- 检测
def scan(text, blocks, protect_terms, lang="zh"):
    en = (lang == "en")
    prot = protected_spans(text, lang)

    def guarded(a, b):
        return any(s <= a and b <= e for s, e in prot)

    # 全文是否交代了自己的数据基础设施。没有它，「调查显示，83.72%」就是典型的
    # AI 编数据句式——旧版把「调查显示」直接列进白名单，恰好放过了最高频的造假写法。
    # 要求 ≥2 处信号（或 1 处强信号）：只出现一次「样本量」这类顺带提及不足以放行，
    # 否则一句「调查显示，83.72%」就能靠上下文里的零星术语躲过检查。
    if en:
        has_own_data = len(OWN_DATA_RE_EN.findall(text)) >= 2 or bool(
            re.search(r"(\bN\s*=\s*\d|\bn\s*=\s*\d|valid questionnaire|"
                      r"response rate|we (surveyed|interviewed|collected))", text, re.I))
    else:
        has_own_data = len(OWN_DATA_RE.findall(text)) >= 2 or bool(
            re.search(r"(N\s*=\s*\d|n\s*=\s*\d|有效问卷|回收(有效)?问卷\s*[\d一二三四五六七八九十百千]+)", text))

    # 英文稿用英文版「数字是否有来源」判据，中文稿逐字沿用原逻辑
    def has_src(sent_text):
        if en:
            if SELF_SAFE_RE_EN.search(sent_text):
                return True
            if SELF_NEEDS_DATA_RE_EN.search(sent_text):
                return has_own_data
            return False
        return self_evidence(sent_text, has_own_data)

    findings = []
    for b in blocks:
        for s in b["sents"]:
            if b["type"] == "other":
                continue
            for rid, layer, label, rx, w, act in COMPILED:
                if b["type"] == "heading" and layer in ("L5", "L6"):
                    continue
                # 英文稿跳过纯中文规范类规则：英文直引号不是「西文引号错误」
                if en and rid in EN_SKIP_RULES:
                    continue
                seen = set()
                for m in rx.finditer(s["text"]):
                    hit = m.group(0)
                    if hit in seen:
                        continue
                    seen.add(hit)
                    ga, gb = s["start"] + m.start(), s["start"] + m.end()
                    if guarded(ga, gb):
                        continue
                    if any(t and t in hit for t in protect_terms):
                        continue
                    findings.append({"sid": s["id"], "rule": rid, "layer": layer,
                                     "label": label, "hit": hit, "weight": w, "action": act})

    # ---- L2 句长 / 段首连接词
    for b in blocks:
        if b["type"] != "para":
            continue
        for s in b["sents"]:
            n, is_en = eff_len(s["text"])
            if n >= 78:
                findings.append({"sid": s["id"], "rule": "L2-long", "layer": "L2",
                                 "label": ("超长句（约%d词）" % len(EN_WORD_RE.findall(s["text"])))
                                 if is_en else ("超长句（%d字）" % n),
                                 "hit": s["text"][:18] + "…",
                                 "weight": 1.6, "action": "拆成2-3句；先给主干判断，再给限定条件"})
    heads = [b for b in blocks if b["type"] == "para" and CONNECT_HEAD_RE.match(b["text"])]
    run, prev_idx = [], -9
    para_ids = {b["id"]: i for i, b in enumerate(blocks)}
    for b in heads:
        i = para_ids[b["id"]]
        if i - prev_idx <= 2:
            run.append(b)
        else:
            run = [b]
        prev_idx = i
        if len(run) >= 3:
            findings.append({"sid": b["id"] + "S1", "rule": "L2-conn", "layer": "L2",
                             "label": "连续段落以连接词开头", "hit": CONNECT_HEAD_RE.match(b["text"]).group(1),
                             "weight": 1.5, "action": "删掉段首连接词，用具体名词开头承接"})
            run = []

    # ---- v1.9.0 L2 解释性冒号成瘾（排除 摘要：/关键词：/图N： 等标签行；只抓「总—分列举」式冒号）
    n_colon = 0
    for b in blocks:
        if b["type"] == "other":
            continue
        t = b["text"]
        if re.match(r"^(#{0,6}\s*)?(摘要|内容提要|关键词|Abstract|Key\s*words|图\s*\d|表\s*\d|注|基金|项目|作者|中图|文献标识)", t):
            t = re.sub(r"^[^：:]{0,24}[：:]", "", t, count=1)
        n_colon += len(re.findall(r"[：:][^。；\n]{0,25}(?:、|以下|一是|首先|其次)", t))
    if n_colon >= 3:
        findings.append({"sid": "DOC", "rule": "L2-colon", "layer": "L2",
                         "label": "总—分式冒号成瘾（%d处）" % n_colon,
                         "hit": "「核心在于：A、B、C」×%d" % n_colon,
                         "weight": 1.2, "action": "「体现在三个方面：A、B、C」式总起冒号改逗号或拆句；冒号只保留题注与真正的列举用途"})

    # ---- v1.11 L3 公文式枚举骨架（一是/二是/三是 · 首先/其次/再次/最后 · （一）（二）（三））
    # 中文社科·思政类 AI 稿最突出的骨架特征，旧版完全缺失。
    # 段内：同一段 ≥3 句以枚举词开头；段间：≥3 个连续段落以枚举词开头。
    enum_in_para = 0
    for b in blocks:
        if b["type"] != "para":
            continue
        n_enum = sum(1 for s in b["sents"] if ENUM_HEAD_RE.match(s["text"]))
        if n_enum >= 3:
            enum_in_para += 1
            findings.append({"sid": b["id"], "rule": "L3-enum-para", "layer": "L3",
                             "label": "段内公文式枚举（%d句：一是/二是…或首先/其次…）" % n_enum,
                             "hit": b["text"][:26] + "…", "weight": 2.0,
                             "action": "改成有推进关系的论述：先给判断，再给理由，最后给限定；不要靠「一是二是三是」撑起段落"})
    run_e, prev_e = [], -9
    for i, b in enumerate(blocks):
        if b["type"] != "para" or not ENUM_HEAD_RE.match(b["text"]):
            if len(run_e) >= 3:
                findings.append({"sid": run_e[0]["id"], "rule": "L3-enum-seq", "layer": "L3",
                                 "label": "连续 %d 段以枚举词开头（套壳骨架）" % len(run_e),
                                 "hit": " / ".join(ENUM_HEAD_RE.match(x["text"]).group("tok") for x in run_e[:4]),
                                 "weight": 2.4,
                                 "action": "这是 AI 与公文最常见的骨架：把「一是二是三是」换成回答研究问题的论证链（主张→证据→机制→边界）"})
            run_e, prev_e = [], -9
            continue
        if i - prev_e > 1 and run_e:
            if len(run_e) >= 3:
                findings.append({"sid": run_e[0]["id"], "rule": "L3-enum-seq", "layer": "L3",
                                 "label": "连续 %d 段以枚举词开头（套壳骨架）" % len(run_e),
                                 "hit": " / ".join(ENUM_HEAD_RE.match(x["text"]).group("tok") for x in run_e[:4]),
                                 "weight": 2.4,
                                 "action": "这是 AI 与公文最常见的骨架：把「一是二是三是」换成回答研究问题的论证链（主张→证据→机制→边界）"})
            run_e = []
        run_e.append(b)
        prev_e = i
    if len(run_e) >= 3:
        findings.append({"sid": run_e[0]["id"], "rule": "L3-enum-seq", "layer": "L3",
                         "label": "连续 %d 段以枚举词开头（套壳骨架）" % len(run_e),
                         "hit": " / ".join(ENUM_HEAD_RE.match(x["text"]).group("tok") for x in run_e[:4]),
                         "weight": 2.4,
                         "action": "这是 AI 与公文最常见的骨架：把「一是二是三是」换成回答研究问题的论证链（主张→证据→机制→边界）"})

    # ---- v2.2 EN3-frag 分点排版生硬（英文稿）：AI 把本应成段论述的内容逐行拆成短条目
    # 人类作者的分点内容多整合在同一段落内（First, … Second, … 连排成文），AI 输出却把
    # 每个分点强制单独成行（- xxx / 1. xxx 各占一行、无句末标点、行内无推进关系）。
    if en:
        REF_HEAD_RE = re.compile(r"^(?:references?|bibliography|works cited)\s*$", re.I)
        REF_ITEM_RE = re.compile(r"\(\s*(?:19|20)\d{2}[a-z]?\s*\)|doi\.org|et al\.|vol\.\s*\d+", re.I)
        run_f, frag_runs, in_refs = [], [], False
        for b in blocks:
            if b["type"] == "heading" and REF_HEAD_RE.match(re.sub(r"^#+\s*|\d+[.\s]+", "", b["text"]).strip()):
                in_refs = True
            if in_refs:
                continue
            is_item = bool(re.match(r"^([-*+•]|\d+[.)])\s+", b["text"]))
            short_item = len(EN_WORD_RE.findall(b["text"])) <= 28
            is_cite = bool(REF_ITEM_RE.search(b["text"]))
            if b["type"] in ("para", "other") and is_item and short_item and not is_cite:
                run_f.append(b)
            else:
                if len(run_f) >= 3:
                    frag_runs.append(run_f)
                run_f = []
        if len(run_f) >= 3:
            frag_runs.append(run_f)
        for rf in frag_runs:
            findings.append({"sid": rf[0]["id"], "rule": "EN3-frag", "layer": "L3",
                             "label": "分点排版生硬（%d 条逐行短条目，需判断）" % len(rf),
                             "hit": rf[0]["text"][:26] + "…", "weight": 1.6,
                             "action": "真正的列举（假设、变量清单、访谈提纲）可保留条目式；论述性内容合并进段落：先总起判断，再依次展开。人类作者的分点通常写成一段连贯文字，逐行拆分是 AI 排版的机械指纹"})

    # ---- v1.9.0 L3 段落纪律（一段=一个观点+一组论据）/ 段末金句
    for b in blocks:
        if b["type"] != "para":
            continue
        if re.match(r"^(#{0,6}\s*)?(摘要|内容提要|关键词|Abstract|Key\s*words|参考文献|注[:：]|\[\d+\])", b["text"]):
            continue
        n_para = len(re.sub(r"\s", "", b["text"]))
        # 英文 280 字符只是一个普通段落（约 45 词），按词设阈值才不误报
        too_long = (len(EN_WORD_RE.findall(b["text"])) > 90 or len(b["sents"]) > 6) if en \
            else (n_para > 280 or len(b["sents"]) > 6)
        if too_long:
            findings.append({"sid": b["id"], "rule": "L3-para-bloat", "layer": "L3",
                             "label": "段落堆叠（%s/%d句）" % (
                                 ("约%d词" % len(EN_WORD_RE.findall(b["text"]))) if en
                                 else ("%d字" % n_para), len(b["sents"])),
                             "hit": b["text"][:26] + "…", "weight": 1.2,
                             "action": "一段=一个观点+一组论据：按论点切分；与段首观点无关的内容删掉或另起一段"})
        if b["sents"]:
            tail = b["sents"][-1]["text"]
            if (GOLDEN_RE_EN if en else ZH_GOLDEN_RE).search(tail):
                findings.append({"sid": b["id"], "rule": "L3-golden", "layer": "L3",
                                 "label": "段末金句/句尾拔高", "hit": tail[:24] + "…", "weight": 1.5,
                                 "action": "金句全文≤2处，其余段末改平实收束或具体数据收尾——段段警句是AI的高频指纹"})

    # ---- L3 结构层
    headings = [b for b in blocks if b["type"] == "heading"]
    for b in headings:
        if FORMULA_HEADING_RE.search(b["text"]):
            findings.append({"sid": b["id"] + "S1", "rule": "L3-formula", "layer": "L3",
                             "label": "公式化章节标题", "hit": b["text"][:24],
                             "weight": 2.0, "action": "换成该节真实结论做标题（可判真伪的陈述）"})
    by_lvl = {}
    for b in headings:
        by_lvl.setdefault(b["level"], []).append(b)
    for lvl, hs in by_lvl.items():
        if len(hs) < 3:
            continue
        sufs = [SYMM_SUFFIX_RE.search(re.sub(r"^[#\s\d.、．一二三四五六七八九十百章节]+", "", h["text"])) for h in hs]
        n_suf = sum(1 for x in sufs if x)
        lens = [len(re.sub(r"^[#\s\d.、．]+", "", h["text"])) for h in hs]
        if n_suf >= 3 or (len(set(lens)) <= 2 and len(hs) >= 4):
            findings.append({"sid": "DOC", "rule": "L3-symm", "layer": "L3",
                             "label": "同级小标题同构（%d个）" % len(hs),
                             "hit": " / ".join(re.sub(r"^[#\s]+", "", h["text"])[:12] for h in hs[:4]),
                             "weight": 2.2, "action": "打破对称：让标题承载不同层级的结论，而非排比修辞"})
    # 三段式骨架：要求在同一级（排除主标题 h1）的多个小标题中分别出现 内涵/价值/路径 三类，
    # 避免单篇标题同时含三词即误判
    body_headings = [b for b in headings if b["level"] >= 2]
    cat = {"内涵": False, "价值": False, "路径": False}
    for b in body_headings:
        t = re.sub(r"^[#\s\d.、．一二三四五六七八九十百章节]+", "", b["text"])
        if re.search(r"(内涵|界定|是什么)", t):
            cat["内涵"] = True
        if re.search(r"(价值|意义|为什么)", t):
            cat["价值"] = True
        if re.search(r"(路径|对策|策略|怎么办)", t):
            cat["路径"] = True
    if cat["内涵"] and cat["价值"] and cat["路径"]:
        findings.append({"sid": "DOC", "rule": "L3-triad", "layer": "L3",
                         "label": "「内涵—价值—路径」三段式骨架（小标题）", "hit": "全文结构",
                         "weight": 3.0, "action": "改为问题驱动结构：研究问题→争论→材料→分析→结论与边界"})
    if re.search(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", text):
        findings.append({"sid": "DOC", "rule": "L3-emoji", "layer": "L3", "label": "正文含 emoji",
                         "hit": "emoji", "weight": 2.0, "action": "全部删除"})
    if re.search(r"\*\*[^*\n]{2,30}\*\*[：:]", text):
        findings.append({"sid": "DOC", "rule": "L3-bold", "layer": "L3", "label": "「粗体小标题＋冒号」列表",
                         "hit": "**X：**", "weight": 1.8, "action": "改写成连贯段落；论文正文不用这种清单排版"})

    # ---- v1.9.0 L3 节奏过于固定 / 结尾升华
    lens = []
    for b in blocks:
        if b["type"] != "para":
            continue
        for s in b["sents"]:
            lens.append(eff_len(s["text"])[0])
    if len(lens) >= 15:
        mean_l = sum(lens) / len(lens)
        sd_l = (sum((x - mean_l) ** 2 for x in lens) / len(lens)) ** 0.5
        if sd_l < 8 and 12 <= mean_l <= 45:
            findings.append({"sid": "DOC", "rule": "L3-rhythm", "layer": "L3",
                             "label": "句长节奏过于固定（均值%.0f%s/标准差%.1f）" % (
                                 mean_l, "词" if en else "字", sd_l),
                             "hit": "节拍器式行文", "weight": 1.5,
                             "action": "刻意长短句交错：短判断句与长论据句交替，让行文有呼吸感（英文：8–12 词与 25–35 词交替）"
                             if en else
                             "刻意长短句交错：判断句压到15字内，论据句放到30-50字，让行文有呼吸感"})
    for b in blocks:
        if b["type"] != "para":
            continue
        if (SUBLIME_RE_EN if en else ZH_SUBLIME_RE).search(b["text"]):
            findings.append({"sid": b["id"], "rule": "L3-sublime", "layer": "L3",
                             "label": "结尾升华式表态", "hit": b["text"][:24] + "…", "weight": 2.0,
                             "action": "结论=判断+边界+下一步；「必将…新征程」式升华句整句删除——学术论文不为时代代言"})

    # ---- L4 论证层
    for b in blocks:
        if b["type"] != "para":
            continue
        n = len(b["text"])
        if en:
            w_n = len(EN_WORD_RE.findall(b["text"]))
            has_ev = bool(EVIDENCE_RE_EN.search(b["text"]))
            long_enough = w_n >= 45
        else:
            w_n = n
            has_ev = bool(EVIDENCE_RE.search(b["text"]))
            long_enough = n >= 110
        if long_enough and not has_ev:
            asserts = sum(1 for s in b["sents"]
                          if (ASSERT_RE_EN if en else ASSERT_RE).search(s["text"]))
            if asserts >= max(2, int(len(b["sents"]) * 0.7)):
                findings.append({"sid": b["id"], "rule": "L4-assert", "layer": "L4",
                                 "label": "论断堆叠段（%d句无证据）" % len(b["sents"]),
                                 "hit": b["text"][:26] + "…", "weight": 3.2,
                                 "action": "三选一：补文献/数据/材料；降级为待检验假设；整段删除"})
            else:
                findings.append({"sid": b["id"], "rule": "L4-noev", "layer": "L4",
                                 "label": "长段无任何证据标记（%s）" % (
                                     ("约%d词" % w_n) if en else ("%d字" % n)),
                                 "hit": b["text"][:26] + "…", "weight": 2.0,
                                 "action": "补引注或经验材料"})
        if ((CAUSAL_RE_EN if en else ZH_CAUSAL_RE).search(b["text"])) and not has_ev:
            findings.append({"sid": b["id"], "rule": "L4-causal", "layer": "L4",
                             "label": "因果断言无机制说明", "hit": "因果词×无证据",
                             "weight": 2.0, "action": "补中介机制：通过什么过程导致；或改为相关性表述"})

    # ---- v1.9.0 L4 显性逻辑连接过疏 / 堵死反驳 / 假精确
    per_k_all = max(len(re.sub(r"\s", "", text)), 1) / 1000.0
    n_conn = len((CONNECT_RE_EN if en else CONNECT_RE).findall(text))
    if per_k_all >= 1.5 and n_conn / per_k_all < 1.2:
        findings.append({"sid": "DOC", "rule": "L4-logic-sparse", "layer": "L4",
                         "label": "显性逻辑连接过疏（%.1f处/千字）" % (n_conn / per_k_all),
                         "hit": "句子各自正确但互不勾连", "weight": 2.2,
                         "action": ("把隐性因果写成显性连接：补 however / therefore / because 等；"
                                    "每个关键论断前先问「凭什么」，答案写进句首") if en else
                         "把隐性因果写成显性连接：每千字≥2处「因此/进而/由于」；每个关键论断前先问「凭什么」，答案写进句首"})
    m_air = AIRTIGHT_RE_EN.search(text) if en else re.search(
        r"(毋庸置疑|无须(要)?质疑|不证自明|不言自明|唯一(的)?(解释|答案|路径|可能|标准)|无可辩驳|无懈可击|铁的事实|颠扑不破)", text)
    if m_air:
        findings.append({"sid": "DOC", "rule": "L4-airtight", "layer": "L4",
                         "label": "面面俱到堵死反驳", "hit": m_air.group(0),
                         "weight": 2.4, "action": "留口子并预回应质疑：写出最强反例再回应，可信度反而上升（构建反例→回应反例→强化论点，见 references/17 §一）"})
    for b in blocks:
        if b["type"] != "para":
            continue
        for s in b["sents"]:
            m = re.search(r"\d+\.\d{2,}\s*(?:%|％)|\d+\.\d+\s*倍", s["text"])
            if m and not CITE_RE.search(s["text"]) and not has_src(s["text"]):
                findings.append({"sid": s["id"], "rule": "L4-fakeprec", "layer": "L4",
                                 "label": "异常精度数据无出处（疑似编造）", "hit": m.group(0),
                                 "weight": 3.0, "action": "有源才写精确数（挂引注或注明数据来源）；无源改约数或删除——一个假数字被审稿人抓住，全文信用清零"})
    body = re.sub(r"\s", "", text)
    if len(body) > 2500:
        if not ((CONCEPT_RE_EN if en else ZH_CONCEPT_RE).search(text)):
            findings.append({"sid": "DOC", "rule": "L4-concept", "layer": "L4", "label": "全文无核心概念界定",
                             "hit": "缺少「X是指…」" if not en else "缺少 X is defined as / we define …",
                             "weight": 3.0,
                             "action": "在引言或理论部分给出核心概念的界定与可观察指标"})
        if not ((DIALOG_RE_EN if en else ZH_DIALOG_RE).search(text)):
            findings.append({"sid": "DOC", "rule": "L4-dialog", "layer": "L4", "label": "无理论对话对象",
                             "hit": "缺少与既有研究的分歧点", "weight": 3.2,
                             "action": "明确写出本文与谁的观点不同、在哪一点上不同"})
        if not ((LIMIT_RE_EN if en else ZH_LIMIT_RE).search(text)):
            findings.append({"sid": "DOC", "rule": "L4-limit", "layer": "L4", "label": "无局限/边界讨论",
                             "hit": "缺少反例与适用边界", "weight": 2.4,
                             "action": "补一段：本文结论在什么条件下不成立"})

    # ---- L5 无源数据
    for b in blocks:
        if b["type"] != "para":
            continue
        for s in b["sents"]:
            if re.search(r"\d+(\.\d+)?%|\d+(\.\d+)?(万|亿)", s["text"]) and not CITE_RE.search(s["text"]) and not has_src(s["text"]):
                findings.append({"sid": s["id"], "rule": "L5-nosrc", "layer": "L5", "label": "数据无来源",
                                 "hit": re.search(r"\d+(\.\d+)?%?", s["text"]).group(0),
                                 "weight": 2.6, "action": "补数据出处（统计年鉴/文献/本研究调查）"})

    # ---- L0 错别字（高置信对照表，逐句定位便于 patch 回填）
    for b in blocks:
        if b["type"] != "para":
            continue
        for s in b["sents"]:
            for wrong, right in TYPOS.items():
                st_ = s["text"].find(wrong)
                if st_ < 0:
                    continue
                ga = s["start"] + st_
                if guarded(ga, ga + len(wrong)):
                    continue
                findings.append({"sid": s["id"], "rule": "L0-typo", "layer": "L0",
                                 "label": "错别字：%s → %s" % (wrong, right), "hit": wrong,
                                 "weight": 1.2, "action": "改为「%s」" % right})

    # ---- L0 结构规范：主标题 / 摘要 / 引言 / 文献来源 / 图表引用 / 破折号
    h1 = [b for b in blocks if b["type"] == "heading" and b["level"] <= 1]
    title = re.sub(r"^[#\s]+", "", h1[0]["text"] if h1 else (blocks[0]["text"] if blocks else ""))
    # v1.9.0 主标题长度只计「——」之前的主标题部分（副标题分隔符为规范用法）
    title_main = re.split(r"——|\s*[::]\s+", title)[0].strip()
    if en:
        n_title_w = len(EN_WORD_RE.findall(title_main))
        if n_title_w > 16:
            findings.append({"sid": "DOC", "rule": "S0-title-long", "layer": "S0",
                             "label": "主标题过长（%d词，不含副标题）" % n_title_w, "hit": title_main[:40] + ("…" if len(title_main) > 40 else ""),
                             "weight": 1.2, "action": "英文主标题压缩到 12-15 词；删除 A Study of / Research on 类空壳前缀，细节移入副标题"})
    elif len(title_main) > 26:
        findings.append({"sid": "DOC", "rule": "S0-title-long", "layer": "S0",
                         "label": "主标题过长（%d字，不含副标题）" % len(title_main), "hit": title_main[:30] + ("…" if len(title_main) > 30 else ""),
                         "weight": 1.2, "action": "压缩到25字内，按「对象+问题+视角/方法」公式重拟；细节移入副标题"})
    if not en and 0 < len(title) < 8 and len(blocks) > 6:
        findings.append({"sid": "DOC", "rule": "S0-title-short", "layer": "S0",
                         "label": "主标题偏短（%d字）" % len(title), "hit": title,
                         "weight": 1.0, "action": "补研究对象或理论视角，避免泛题"})
    if re.search(r"(浅析|试论|浅谈|略论|刍议)", title):
        findings.append({"sid": "DOC", "rule": "S0-title-old", "layer": "S0",
                         "label": "「浅析/试论」式陈旧标题", "hit": title[:24],
                         "weight": 0.8, "action": "改为直接给出核心判断或发现；C 刊标题忌陈词套式"})
    # v1.9.0 标题应为「结果句」：研究对象+解决问题+核心价值
    if len(blocks) > 6:
        if en:
            m_en = re.search(r"\b(a study of|research on|an? analysis of|thoughts on|"
                             r"reflections on|discussion of|a review of)\b", title, re.I)
            if m_en and not re.search(r"\b(how|why|what|when|who|which|does|do|can|"
                                      r"mechanism|effect|impact|conditions?|boundary|"
                                      r"comparison|difference|versus|vs\.?)\b", title, re.I):
                findings.append({"sid": "DOC", "rule": "S0-title-vague", "layer": "S0",
                                 "label": "标题是「领域句」而非「结果句」（空壳前缀：%s）" % m_en.group(0), "hit": title[:40],
                                 "weight": 1.5, "action": "删掉 A Study of / Research on 类空壳前缀，按「对象+问题+价值」重拟；能用疑问词或机制/条件/边界词收尾更好（见 references/20 §三）"})
        elif re.search(r"(研究|思考|探析|探讨|浅析|分析|考察|审视|综述|论|刍议|漫谈)$", title) \
                and not re.search(r"(\d|？|\?|如何|为何|何以|何种|什么|何时|谁|多大|多少|机制|效应|影响|条件|边界|比较|差异|基于)", title):
            findings.append({"sid": "DOC", "rule": "S0-title-vague", "layer": "S0",
                             "label": "标题是「领域句」而非「结果句」", "hit": title[:26],
                             "weight": 1.5, "action": "按「研究对象+解决问题+核心价值」重拟，让编务3秒看懂你做成了什么（如「老旧小区改造如何走向长效？——基于…数据的分析」，见 references/17 §三）"})

    abs_idx = None
    for i, b in enumerate(blocks):
        if re.match(r"^(#{0,6}\s*)?(摘要|内容提要|Abstract|ABSTRACT)\s*[:：]?", b["text"], re.I):
            abs_idx = i
            break
    if abs_idx is not None:
        cand = blocks[abs_idx]
        body = re.sub(r"^(#{0,6}\s*)?(摘要|内容提要|Abstract|ABSTRACT)\s*[:：]?", "", cand["text"], flags=re.I).strip()
        if len(body) < 40 and abs_idx + 1 < len(blocks) and blocks[abs_idx + 1]["type"] == "para":
            cand = blocks[abs_idx + 1]
            body = cand["text"]
        n_abs = len(EN_WORD_RE.findall(body)) if en else len(re.sub(r"\s", "", body))
        if en and n_abs > 260:
            findings.append({"sid": cand["id"], "rule": "S0-abs-long", "layer": "S0",
                             "label": "摘要过长（%d词）" % n_abs, "hit": body[:30] + "…",
                             "weight": 1.2, "action": "英文摘要压到 150-200 词（目标刊要求为准）：问题—方法—发现—贡献"})
        elif not en and n_abs > 400:
            findings.append({"sid": cand["id"], "rule": "S0-abs-long", "layer": "S0",
                             "label": "摘要过长（%d字）" % n_abs, "hit": body[:24] + "…",
                             "weight": 1.2, "action": "压到300字内：问题—方法—发现—贡献，四句说完"})
        if en and 0 < n_abs < 80:
            findings.append({"sid": cand["id"], "rule": "S0-abs-short", "layer": "S0",
                             "label": "摘要过短（%d字）" % n_abs, "hit": body[:24],
                             "weight": 1.0, "action": "补「采用X方法，解决了什么问题，有何创新贡献」"})
        if en and n_abs >= 80 and not re.search(
                r"\b(this (paper|study|article)|we (use|employ|draw|analyze|argue|find|show)|"
                r"using|based on|by means of|our (data|analysis|results)|"
                r"we (find|show|argue)|the results|evidence|contribution)\b", body, re.I):
            findings.append({"sid": cand["id"], "rule": "S0-abs-weak", "layer": "S0",
                             "label": "摘要缺方法/贡献句", "hit": "未出现「we use…/we find…/contribution」",
                             "weight": 1.0, "action": "突出最大学术贡献：用什么方法解决学界什么问题（this paper / we find / our contribution）"})
        elif not en and n_abs >= 100 and not re.search(r"(本文|本研究|文章|采用|运用|基于|通过|发现|表明|提出|贡献|创新)", body):
            findings.append({"sid": cand["id"], "rule": "S0-abs-weak", "layer": "S0",
                             "label": "摘要缺方法/贡献句", "hit": "未出现「采用…/发现…/贡献…」",
                             "weight": 1.0, "action": "突出最大学术贡献：用什么方法解决学界什么问题"})
        # v1.9.0 摘要前 4 句交底（缺口/问题/方法/结果）+ 结果可感知
        first4 = " ".join(s["text"] for s in (cand.get("sents") or [])[:4])
        missing = []
        if en:
            if first4 and not re.search(r"\b(yet|however|little|rarely|overlook|unexplained|"
                                        r"gap|unresolved|debate|contested|despite|"
                                        r"has (not|rarely) been)\b", first4, re.I):
                missing.append("研究缺口")
            if first4 and not re.search(r"\b(using|based on|by means of|survey|interview|"
                                        r"data|dataset|regression|case stud|method|"
                                        r"we (analyze|examine|employ|match)|evidence from)\b", first4, re.I):
                missing.append("方法路径")
            if first4 and not re.search(r"\b(we find|we show|the results|our (analysis|findings)|"
                                        r"increas|decreas|reduc|higher|lower|stronger|weak|"
                                        r"associated|effect|contribut)\b", first4, re.I):
                missing.append("结果推进")
        else:
            if first4 and not re.search(r"(尚未|缺乏|不足|缺口|悬而未决|一直没有|空白|未解决|有待|存在争议|尚存)", first4):
                missing.append("研究缺口")
            if first4 and not re.search(r"(基于|通过|采用|运用|利用|匹配|数据|方法|模型|访谈|问卷|案例|档案|实证|量化|固定效应)", first4):
                missing.append("方法路径")
            if first4 and not re.search(r"(发现|表明|显示|结果|推进|实现|提升|高出|提前|缩短|更强|更稳健|提升至|降至)", first4):
                missing.append("结果推进")
        if missing:
            findings.append({"sid": cand["id"], "rule": "S0-abs-frontload", "layer": "S0",
                             "label": "摘要前4句未交底（缺：%s）" % "、".join(missing),
                             "hit": "编辑只看前4句", "weight": 1.5,
                             "action": "前4句依次交代：①缺口（尚未解决什么）②问题（本文做什么）③方法（用什么分析）④结果（推进了多少，能量化必量化）"})
        if en:
            vague_en = re.search(
                r"\b(provide[sd]? (a )?(useful|valuable|important) (reference|insight|implication)|"
                r"of great (significance|importance)|play[sd]? an important role|"
                r"enrich(es|ed)? the (research|study)|broaden[sd]? the (horizon|vision)|"
                r"has (certain|some) (progress|effect))\b", body, re.I)
            if vague_en and not re.search(r"\d+(\.\d+)?\s*(?:%|percent|fold|times|pp|"
                                          r"percentage points)|\bp\s*[<>=]\s*0?\.\d|"
                                          r"\b(?:R2|R²|coefficient|beta|odds ratio)\b", body, re.I):
                findings.append({"sid": cand["id"], "rule": "S0-abs-vague-result", "layer": "S0",
                                 "label": "摘要结果空泛不可感知", "hit": "「provide useful reference / play an important role」类套话",
                                 "weight": 1.8, "action": "结果写具体：什么指标、变化多少、什么条件下仍有效；能量化的必须量化（含 p 值/效应量）"})
        elif re.search(r"(取得(了)?(良好|显著|明显|一定)?的?效果|提供(了)?(有益|重要|一定)?的?(参考|借鉴|启示)|有一定(的)?(推进|进展|作用|帮助)|丰富了?(研究)?(的)?内容|拓展了?(研究)?视野|有益参考|提供了新?的?视角)", body) \
                and not re.search(r"\d+(\.\d+)?\s*(?:%|％|倍|万|亿|天|年|个百分点)|R2|R²|系数", body):
            findings.append({"sid": cand["id"], "rule": "S0-abs-vague-result", "layer": "S0",
                             "label": "摘要结果空泛不可感知", "hit": "「取得良好效果/提供有益参考」类套话",
                             "weight": 1.8, "action": "结果写具体：什么指标、强多少、什么条件下仍有效（如「传递时间从42天降至19天」）；能量化的必须量化，不能量化就写具体差异"})

    if len(blocks) > 12 and not any(b["type"] == "heading" and re.search(
            (r"(Introduction|Background|Motivation)" if en else r"(引言|绪论|导论|问题的提出)"),
            b["text"], re.I if en else 0) for b in blocks):
        findings.append({"sid": "DOC", "rule": "S0-intro", "layer": "S0",
                         "label": "未识别到引言章节", "hit": "无「引言/问题的提出」标题",
                         "weight": 1.0, "action": "规范结构应有引言：背景—缺口—问题—思路（部分刊物允许直接开始，需判断）"})

    ref_start = None
    for i, b in enumerate(blocks):
        if (b["type"] in ("heading", "para")) and re.search(r"^(#{0,6}\s*)?(参考文献|references|REFERENCES)", b["text"], re.I):
            ref_start = i
            break
    if ref_start is not None:
        for b in blocks[ref_start + 1:]:
            if b["type"] != "para":
                continue
            if re.search(r"(公众号|微信公众平台|搜狐号|百家号|网易号|今日头条|企鹅号|知乎|微博|博客|百度百科|百度文库|道客巴巴|豆丁)", b["text"]):
                findings.append({"sid": b["id"], "rule": "S0-ref-web", "layer": "S0",
                                 "label": "参考文献含自媒体/网络来源", "hit": b["text"][:44],
                                 "weight": 2.0, "action": "替换为该方向正式期刊论文（优先 CSSCI/北大核心）；自媒体与网络文章不可作学术依据"})

    has_table = any(b["type"] == "other" and b["text"].startswith("|") for b in blocks)
    has_fig = any(re.match(r"^(图\s*\d|!\[)", b["text"]) for b in blocks)
    if (has_table and not re.search(r"(见|如|如表|见表|参见)\s*表\s*\d|表\s*\d+\s*(显示|表明|呈现|所示|列出|中)", text)) or \
       (has_fig and not re.search(r"(见|如|如图|见图|参见)\s*图\s*\d|图\s*\d+\s*(显示|表明|呈现|所示|描绘|中)", text)):
        findings.append({"sid": "DOC", "rule": "S0-fig", "layer": "S0",
                         "label": "图表存在但正文未引用", "hit": "图/表未获正文引用与解读",
                         "weight": 1.8, "action": "每张图表必须在正文被引用并解读其要点；无解读价值的建议删除或合并"})

    # v1.9.0 图表标题应承载核心结果（最有价值的内容不能藏起来）
    for b in blocks:
        m_cap = re.match(r"^(#{0,6}\s*)?(图|表)\s*\d+\s*[：:．\.]?\s*(.{2,})", b["text"])
        if not m_cap:
            continue
        cap = m_cap.group(3)
        if not re.search(r"(\d+(?:\.\d+)?|%|％|高于|低于|提升|提高|下降|增长|减少|缩短|相关|差异|占比|达到|显著|更快|更慢|倍|r\s*=|p\s*[<＜=]|N\s*=)", cap):
            findings.append({"sid": b["id"], "rule": "S0-fig-vague", "layer": "S0",
                             "label": "图表标题中性（未承载核心结果）", "hit": b["text"][:30],
                             "weight": 1.2, "action": "题注写成结果句：对象+核心结果（如「表2 改造长效率随居民自治组织密度上升（r=0.62）」）——读者只看图表标题就能复述论点"})

    per_k = max(len(re.sub(r"\s", "", text)), 1) / 1000.0
    # v1.9.0 L2 破折号成瘾：只统计正文段落（主副标题分隔符「——」为规范用法，不计）
    n_dash = sum(b["text"].count("——") for b in blocks if b["type"] == "para")
    if n_dash and n_dash / per_k > 1.2:
        findings.append({"sid": "DOC", "rule": "L2-dash", "layer": "L2",
                         "label": "破折号成瘾（%d处/千字%.1f）" % (n_dash, n_dash / per_k),
                         "hit": "——×%d" % n_dash,
                         "weight": 1.5, "action": "AI 爱用「——」制造顿悟感；改逗号/冒号/括号，每千字≤2处仅保留注释性插入"})
    # v1.9.0 L3 全文无转折/犹豫（过于顺滑）——真人在论据薄弱处会停顿，AI 一路平推
    body_tx = "\n".join(b["text"] for b in blocks[:ref_start]) if ref_start is not None else text
    if len(re.sub(r"\s", "", body_tx)) > 1500 and \
            not ((HEDGE_RE_EN if en else ZH_HEDGE_RE).search(body_tx)):
        findings.append({"sid": "DOC", "rule": "L3-nohedge", "layer": "L3",
                         "label": "全文无转折/犹豫（过于顺滑）",
                         "hit": "缺 however / perhaps / may 类思考痕迹" if en
                                else "缺「然而/或许/往往」类思考痕迹",
                         "weight": 1.8, "action": ("在论据薄弱处主动让步：补 however / perhaps / "
                                          "tends to——敢于让步才像真人在思考") if en else
                         "在论据薄弱处主动让步：补「然而/或许/在很大程度上」——敢于写「然而」才像真人在思考"})

    # ---- S0 投稿合规：关键词 / 英文摘要 / 参考文献格式（GB/T 7714）/ 双盲匿名提醒
    kw_block = None
    for b in blocks:
        if re.match(r"^(#{0,6}\s*)?(关键词|Key\s*words?|Keywords?)\s*[:：]", b["text"], re.I):
            kw_block = b
            break
    if kw_block is None:
        if abs_idx is not None:  # 有摘要却无关键词
            findings.append({"sid": "DOC", "rule": "S0-kw-none", "layer": "S0",
                             "label": "未识别到关键词", "hit": "缺「关键词：」行",
                             "weight": 1.2, "action": "补 3-8 个关键词，与标题/摘要核心概念呼应"})
    else:
        kw_text = re.sub(r"^(#{0,6}\s*)?(关键词|Key\s*words?|Keywords?)\s*[:：]", "", kw_block["text"], flags=re.I)
        n_kw = len([k for k in re.split(r"[；;，,、]", kw_text) if k.strip()])
        if n_kw < 3 or n_kw > 8:
            findings.append({"sid": kw_block["id"], "rule": "S0-kw-n", "layer": "S0",
                             "label": "关键词数量异常（%d个）" % n_kw, "hit": kw_text.strip()[:30],
                             "weight": 0.8, "action": "规范 3-8 个：过少不利检索，过多说明主题不聚焦"})

    if abs_idx is not None and not en and not any(re.match(r"^\s*(#{0,6}\s*)?(Abstract|ABSTRACT|Key\s*words)", b["text"]) for b in blocks):
        findings.append({"sid": "DOC", "rule": "S0-abs-en", "layer": "S0",
                         "label": "缺英文摘要（多数核心期刊要求）", "hit": "无 Abstract 段",
                         "weight": 0.8, "action": "按目标刊物要求补英文题目+摘要+关键词；刊物明确不要求时可忽略"})

    if ref_start is not None:
        for b in blocks[ref_start + 1:]:
            if b["type"] != "para":
                continue
            t = b["text"]
            if not re.search(r"(19|20)\d{2}", t):
                findings.append({"sid": b["id"], "rule": "S0-ref-year", "layer": "S0",
                                 "label": "参考文献条目缺出版年", "hit": t[:40],
                                 "weight": 1.2, "action": "GB/T 7714 要求出版年，补齐"})
            if not en and not re.search(r"\[[JMDGNRSCPZBEAO]", t):
                findings.append({"sid": b["id"], "rule": "S0-ref-type", "layer": "S0",
                                 "label": "参考文献缺文献类型标识", "hit": t[:40],
                                 "weight": 1.0, "action": "按 GB/T 7714 标注：[J]期刊 [M]专著 [D]学位论文 [C]会议 [R]报告 [N]报纸 [EB/OL]网络"})

    if re.search(r"(基金项目|基金资助|Funded\s*by)[:：]", text) or \
       any(re.match(r"^\s*(#{0,6}\s*)?(致谢|鸣谢|ACKNOWLEDG)", b["text"], re.I) for b in blocks):
        findings.append({"sid": "DOC", "rule": "S0-blind", "layer": "S0",
                         "label": "含基金/致谢信息（双盲审稿提醒）", "hit": "基金项目/致谢",
                         "weight": 0.6, "action": "目标刊若为双盲评审：基金与致谢按刊社要求匿名化（常放标题页单独处理）；非双盲可忽略"})

    # ---- S0 投稿合规（深化）：参考文献引注对应 / 重复 / 缺卷期页码 / 体例混用 / 通篇无引注
    if ref_start is not None:
        ref_blocks = [b for b in blocks[ref_start + 1:] if b["type"] == "para"]
        body_text = "\n".join(b["text"] for b in blocks[:ref_start])
        # 文献表编号（顺序编码制 [n]）
        ref_nums = []
        for b in ref_blocks:
            m = re.match(r"^\s*\[(\d+)\]", b["text"])
            if m:
                ref_nums.append(int(m.group(1)))
        ref_set = set(ref_nums)
        # 正文引注编号集合（展开 [1-3]、[1,3]、[1][2]）
        cite_groups = re.findall(r"\[\s*\d+(?:\s*[-,]\s*\d+)*\s*\]", body_text)
        body_nums = set()
        for g in cite_groups:
            for n in re.findall(r"\d+", g):
                body_nums.add(int(n))
        if ref_set:
            # v1.11：逐条报错会把同一类问题刷成十几条重复工单（实测噪声极大），改为聚合
            orphan = sorted(n for n in body_nums if n not in ref_set)
            if orphan:
                findings.append({"sid": "DOC", "rule": "S0-ref-cite-mismatch", "layer": "S0",
                                 "label": "正文引用了 %d 个文献表没有的编号：%s" % (
                                     len(orphan), "、".join("[%d]" % n for n in orphan[:8])
                                     + ("…" if len(orphan) > 8 else "")),
                                 "hit": "、".join("[%d]" % n for n in orphan[:8]),
                                 "weight": 1.6, "action": "补列这些文献，或核对正文/文献表编号是否整体错位（编辑初筛常见退改点）"})
            unused = sorted(n for n in ref_set if n not in body_nums)
            if unused:
                findings.append({"sid": "DOC", "rule": "S0-ref-unused", "layer": "S0",
                                 "label": "文献表有 %d 条未被正文引用：%s" % (
                                     len(unused), "、".join("[%d]" % n for n in unused[:8])
                                     + ("…" if len(unused) > 8 else "")),
                                 "hit": "、".join("[%d]" % n for n in unused[:8]),
                                 "weight": 1.2, "action": "删除多余条目，或在正文补引（避免「列而未引」）；若正文用著者-年制、文献表用顺序编码制，先统一体例再判"})
        # 著者-年制 与 顺序编码制 混用
        has_seq = bool(ref_set) or bool(re.search(r"\[\d+\]", body_text))
        has_ay = bool(re.search(r"[（(][^（）()]{1,20}[,，]\s*\d{4}[）)]", body_text))
        has_fn = bool(re.search(r"[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳]", body_text))
        if has_seq and has_ay:
            findings.append({"sid": "DOC", "rule": "S0-ref-style-mix", "layer": "S0",
                             "label": "引注体例混用（顺序编码制 [n] 与著者-年制并存）", "hit": "两种引注格式并存",
                             "weight": 1.0, "action": "按目标刊要求统一为一种：核心刊多为 GB/T 7714 顺序编码制，部分刊用著者-年制"})
        # 重复文献（同内容不同编号）
        seen = {}
        for b in ref_blocks:
            norm = re.sub(r"\s+", "", re.sub(r"^\s*\[\d+\]", "", b["text"]).strip().lower())
            if not norm:
                continue
            seen.setdefault(norm, []).append(b["text"][:36])
        for norm, occ in seen.items():
            if len(occ) > 1:
                findings.append({"sid": "DOC", "rule": "S0-ref-dup", "layer": "S0",
                                 "label": "疑似重复文献（同内容不同编号）", "hit": "；".join(occ[:2]) + ("…" if len(occ) > 2 else ""),
                                 "weight": 1.0, "action": "合并为一条，保留一个编号；重复文献会被编辑视为不规范"})
        # 期刊条目缺卷期页码
        for b in ref_blocks:
            t = b["text"]
            if "[J]" in t and not re.search(r",\s*\d{4}\s*,\s*\d+\s*\(?\d*\)?\s*[:：]\s*\d+", t):
                findings.append({"sid": b["id"], "rule": "S0-ref-detail", "layer": "S0",
                                 "label": "期刊文献缺卷期页码", "hit": t[:40],
                                 "weight": 0.8, "action": "GB/T 7714：作者.题名[J].刊名,年,卷(期):页码."})
        # 通篇无引注标记（且非脚注体例）
        if ref_blocks and not (body_nums or has_ay or has_fn):
            findings.append({"sid": "DOC", "rule": "S0-ref-nocite", "layer": "S0",
                             "label": "正文无引注标记（通篇未见 [n] /（作者,年）/ (Author, 2020) / 脚注圈号）",
                             "hit": "无引注",
                             "weight": 1.2, "action": "社科论文须有学术依据；逐论断补引（期刊论文/权威报告/一手数据），勿用自媒体来源"})

    return findings


def sentence_stats(blocks):
    lens = []
    for b in blocks:
        if b["type"] != "para":
            continue
        for s in b["sents"]:
            lens.append(len(re.sub(r"[^\u4e00-\u9fa5a-zA-Z]", "", s["text"])))
    if not lens:
        return {}
    mean = sum(lens) / len(lens)
    sd = math.sqrt(sum((x - mean) ** 2 for x in lens) / len(lens))
    return {"n": len(lens), "mean": round(mean, 1), "sd": round(sd, 1),
            "cv": round(sd / mean, 3) if mean else 0}


# ---------------------------------------------------------------- 纯综述专项
REVIEW_TITLE_RE = re.compile(r"(综述|述评|研究进展|研究回顾|回顾与展望|研究现状|文献述评|学术史|知识图谱|研究热点|热点与趋势|研究前沿|百年回顾|研究述要)")
REVIEW_TITLE_RE_EN = re.compile(
    r"\b(literature review|review of (the )?(literature|research)|"
    r"a (systematic|scoping|narrative) review|research (progress|advances)|"
    r"state of (the art|research)|bibliometric| scientometric|"
    r"hotspots and trends|research front(s)?|"
    r"\d+ years of .{0,30}research)\b", re.I)
EMPIRICAL_RE = re.compile(r"(研究设计|研究方法|数据来源|数据与变量|样本|问卷|访谈提纲|实证分析|案例分析|变量|模型构建|测量|信度|效度|研究发现|结果与讨论|实验|对策建议)")
ATTRIB_RE = re.compile(r"(认为|指出|提出|主张|强调|揭示了?|分析了?|探讨了?|研究了?|论证了?|考察了?|研究表明|实证显示|实证表明)")
DEBATE_RE = re.compile(r"(分歧|争论|争议|对立|两派|阵营|商榷|质疑|挑战|反驳|论战|回应了|批判)")
EVO_RE = re.compile(r"(演进|脉络|学术史|转向|范式|修正了|超越了?|推进了|推进到|深化了?|突破了?|继承了?|发展历程|从[^。，]{1,10}到|研究进路|迭代)")
GAP_RE = re.compile(r"(空白|盲区|尚未|未见|鲜有|罕有|忽略了?|忽视了?|有待|缺位|付之阙如|薄弱环节)")
CRIT_RE = re.compile(r"(局限|不足之处|缺陷|未解决|值得商榷|囿于|偏颇|难以解释|无法回答|失之|片面化|简单化)")
ANALYSIS_RE = re.compile(r"(分析(?!了)|比较|对比|审视|批判|权衡|评析|评价|辨析|洞察|厘清|检视|反思)")
LINK_RE = re.compile(r"(本文|本研究|笔者|拙文)")
NAME_ATTRIB_RE = re.compile(r"[\u4e00-\u9fa5]{2,4}(（[^（）]{1,12}[,，]\s*(?:19|20)\d{2}[^（）]{0,4}）)?\s*(?:认为|指出|提出|主张|强调|发现)")

# ===== 学术质量体检（系统性 / 严谨性 + 三大问题）=====
# 章节信号：判定稿件是否具备社科论文应有的核心结构块
SEC_REVIEW_RE = re.compile(r"(文献综述|研究综述|研究述评|文献回顾|相关?研究|国内外?研究|研究进展|研究回顾|文献[与、和])")
SEC_THEORY_RE = re.compile(r"(理论框架|分析框架|理论基础|理论视角|理论进路|概念框架|分析视角)")
SEC_METHOD_RE = re.compile(r"(研究方法|研究设计|数据来源|样本与数据|资料来源|数据说明|研究材料|案例(选取|说明)|对象与?方法|数据与方法|数据与变量)")
SEC_ANALYSIS_RE = re.compile(r"(结果(与讨论)?|研究发现|实证分析|数据分析|案例(分析|呈现)|访谈(分析|发现)|讨论|分析(发现|与?讨论|部分|结果)?|研究发现与?讨论)")
SEC_CONCL_RE = re.compile(r"(结论|结语|研究结论|总结与?展望|讨论与?启示|研究启示|结语与展望)")
SEC_PROBLEM_RE = re.compile(r"(问题提出|引言|绪论|一[、\.、](引言|问题)|研究背景|问题的提出)")

# v1.11 正文信号：章节标题未必出现，但正文里有这些表述即视为该结构块已具备
BODY_REVIEW_RE = re.compile(
    r"(既有(研究|文献|解释|讨论)|已有(研究|文献)|相关(研究|文献)|"
    r"文献(回顾|梳理|综述|述评)|研究现状|学界(对|关于|普遍)|两支解释|"
    r"既有解释|回顾(了)?(既有|相关)(研究|文献)|学界(的)?(争(论|议)|分歧))")
BODY_THEORY_RE = re.compile(
    r"(理论框架|分析框架|概念框架|本文(采用|沿用|借鉴|基于|以)[^。；]{0,24}"
    r"(框架|视角|理论|范式|模型)|在[^。；]{0,24}理论基础[上之]|"
    r"本文的?分析(视角|框架|思路)|作为分析(工具|视角|框架))")
BODY_METHOD_RE = re.compile(
    r"(数据来源|数据(来|取)自|样本(量|为|选取|来自|构成)|材料(来自|来源|取自)|"
    r"选取标准|抽样|研究(方法|设计|策略)|本文采用[^。；]{0,20}(方法|策略|设计)|"
    r"过程追踪|扎根理论|内容分析|个案(研究|分析)|田野(调查|材料)|访谈(对象|提纲|了)|"
    r"档案(藏|馆藏)|变量(定义|测量|操作化)|模型(设定|构建))")
BODY_ANALYSIS_RE = re.compile(
    r"(结果(显示|表明|见表)|数据(显示|表明)|本文(发现|观察到)|实证(分析|结果|检验)|"
    r"研究发现|回归(结果|分析)显示|如表\s*\d|见图\s*\d|统计(结果|显示)|"
    r"系数(为|显著)|效应(量)?(为|显著))")
BODY_CONCL_RE = re.compile(
    r"(本文(认为|指出|主张|的结论是)|综上(所述)?|结论(是|在于|如下)|"
    r"本文的?(贡献|局限|不足)|局限(在于|是|性)|有待(进一步|后续)(研究|检验))")
# v1.12 英文稿：Q 层结构块判定用英文关键词，否则英文论文会被整篇判为「缺五章」
SEC_REVIEW_RE_EN = re.compile(
    r"\b(literature review|review of (the )?literature|related (work|research)|"
    r"previous (research|studies)|research background|theoretical background)\b", re.I)
SEC_THEORY_RE_EN = re.compile(
    r"\b(theoretical framework|analytical framework|conceptual framework|"
    r"theoretical (approach|perspective|lens)|framework of analysis)\b", re.I)
SEC_METHOD_RE_EN = re.compile(
    r"\b(methods?|methodology|research design|data (and|&)? (methods|sources)|"
    r"data and variables|materials and methods|case selection|"
    r"sample (and|&) (data|method)|empirical strategy)\b", re.I)
SEC_ANALYSIS_RE_EN = re.compile(
    r"\b(results?|findings?|empirical (analysis|results|findings)|"
    r"data analysis|case analysis|discussion|analysis and (results|discussion)|"
    r"results and discussion)\b", re.I)
SEC_CONCL_RE_EN = re.compile(
    r"\b(conclusion|concluding remarks|discussion and conclusion|"
    r"conclusion and (implications|discussion)|summary and outlook)\b", re.I)
BODY_REVIEW_RE_EN = re.compile(
    r"\b(previous (research|studies|literature)|existing (research|literature)|"
    r"the literature (on|has)|scholars have (argued|examined|shown)|"
    r"two (competing )?(strands|camps|schools)|prior studies)\b", re.I)
BODY_THEORY_RE_EN = re.compile(
    r"\b(theoretical framework|analytical framework|conceptual framework|"
    r"we (draw on|build on|adopt|employ)\b[^.]{0,60}\b(framework|theory|lens|approach)|"
    r"as an analytical (tool|lens|framework)|our analytical (framework|approach))\b", re.I)
BODY_METHOD_RE_EN = re.compile(
    r"\b(data (come|are|were) (from|drawn from)|our (data|sample) (comes|consists)|"
    r"sample (of|size|consists)|sampling|research (method|design|strategy)|"
    r"we (employ|adopt|use)\b[^.]{0,40}\b(method|design|approach|strategy)|"
    r"process tracing|grounded theory|content analysis|case study|"
    r"fieldwork|interview(s|ed|ees)?|archival|variable (definition|measurement)|"
    r"model specification)\b", re.I)
BODY_ANALYSIS_RE_EN = re.compile(
    r"\b(the results (show|indicate|suggest)|our (analysis|findings) (show|suggest)|"
    r"we find( that)?|as (shown in|reported in) (table|figure)|"
    r"the coefficient (is|of)|statistically significant|regression results)\b", re.I)
BODY_CONCL_RE_EN = re.compile(
    r"\b(we argue( that)?|this (paper|study) (argues|shows|contributes)|in conclusion|"
    r"our (contribution|findings) (is|are|suggest)|limitations? of this study|"
    r"future research (should|may|could))\b", re.I)
# 英文稿：明确研究问题 / 理论贡献 / 标题过宽
RQ_RE_EN = re.compile(
    r"\b(research question|this (paper|study) (asks|examines|investigates|focuses on)|"
    r"we ask|our (central|core) question|this article (explores|examines))\b", re.I)
CONTRIB_KEY_RE_EN = re.compile(
    r"\b(contribution|we contribute|this (paper|study) contributes|"
    r"our contribution|theoretical implication|marginal contribution|"
    r"we (extend|refine|challenge|advance))\b", re.I)
CONTRIB_VAGUE_RE_EN = re.compile(
    r"\b(enrich(es|ed)? (the|our) (understanding|literature)|"
    r"broadens? (the|our) (horizon|perspective)|provides? a new perspective|"
    r"offers? (useful|valuable) (insights|reference)|"
    r"sheds? light on|adds? to the literature)\b", re.I)
BROAD_TITLE_RE_EN = re.compile(
    r"\b(comprehensive|holistic|multi-dimensional|systematic study of|"
    r"a global (analysis|study)|the whole of|a study of everything|"
    r"in the new era)\b", re.I)
# 标题过宽信号（系统性/聚焦度）
BROAD_TITLE_RE = re.compile(r"(全域|全面|多维|多维度|整体|系统(性)?(研究|考察|审视)|新时代|高质量发展|中国式现代化|全球|全国|改革开放以来|百年|新时代背景下)")
BROAD_VERB_RE = re.compile(r"(研究|思考|探析|浅析|刍议|论|漫谈|审视|考察|刍论)$")

BROAD_VERB_RE_EN = re.compile(
    r"\b(a study of|research on|an? analysis of|thoughts on|"
    r"reflections on|discussion of|a (brief|preliminary) (study|exploration))\s*$", re.I)
SAMPLE_RE_EN = re.compile(
    r"\b(sample (size|of|consists)|\bN\s*=\s*\d|\bn\s*=\s*\d|respondents|"
    r"participants|interviewees|questionnaire|survey(ed)?|"
    r"data (come|are|were) (from|drawn from)|case (studies|selection)|"
    r"archival (material|sources)|dataset|wave[s]? of)\w*", re.I)
CONTRIB_SPECIFIC_RE_EN = re.compile(
    r"\b(fill(s|ed)? (a|the|this) gap|challenge(s|d)? the (assumption|view|claim)|"
    r"refine(s|d)? the|extend(s|ed)? (the )?(theory|model|framework)|"
    r"correct(s|ed)? the|goes beyond|contrary to the (standard|prevailing) (view|assumption)|"
    r"unexplained|overlooked by (prior|previous) (research|studies)|"
    r"has (not|rarely) been (examined|tested|studied))\b", re.I)
COUNTER_RE_EN = re.compile(
    r"\b(to be sure|admittedly|one might object|a (possible )?(objection|counterexample)|"
    r"contrary evidence|does not support|critics?( might)? (argue|object)|"
    r"the strongest (challenge|objection|counterargument)|"
    r"an alternative (explanation|account)|we acknowledge)\b", re.I)
ZH_COUNTER_RE = re.compile(
    r"(诚然|反例|相反的?证据|与之相反|并不支持|相悖|相左|批评者|反对者|质疑者|"
    r"最(强|有力)的?挑战|这一(质疑|批评)|不得不承认|无可讳言|"
    r"有人(或许|可能)会? ?(认为|质疑)|或有?异议)")

# 明确研究问题表述
RQ_RE = re.compile(r"(研究问题|本文的研究|本文试图(回答|回答|探讨)|本文(拟)?(以|围绕|聚焦|基于)|本文关注|本文旨在|本文的?核心(问题|关切)|本文要(回答|解决))")
# 理论贡献 / 创新点
CONTRIB_KEY_RE = re.compile(r"(创新点|理论贡献|边际贡献|本文的?贡献|本文推进|理论意义|学术价值|本文(拓展|丰富|深化|修正|挑战|填补)|将.{1,14}(推进|拓展|深化|修正|挑战)了?)")
CONTRIB_VAGUE_RE = re.compile(r"(丰富了|丰富了?…|拓展了?视野|拓宽了?视角|提供了?新?(的)?视角|一定(的)?理论意义|为…?提供(了)?(参考|借鉴|启示)|具有(重要|一定)?的?理论价值|添砖加瓦|有益补充)")
CONTRIB_SPECIFIC_RE = re.compile(r"(填补(了)?(空白|缺位)|修正(了)?|挑战(了)?|突破(了)?|纠正(了)?|颠覆(了)?|重新审视|重新界定|弥补(了)?(不足|缺陷)|回应(了)?(争议|争论)|推进了?认知|厘清(了)?|划清(了)?)")
# 实证研究信号（用于触发方法严谨性检查；综述稿跳过）
STRICT_EMPIRICAL_RE = re.compile(r"(实证(分析|研究|检验)|定量(分析|研究)|问卷(调查|星|法)|量表|回归(分析|模型)|访谈(提纲|对象|法)|案例(研究|分析)|样本(量|量)?(为|共|选取)|扎根理论|内容分析|实验(法|组)?)")
SAMPLE_RE = re.compile(r"(样本(量)?(为|共|选取|来自)?\s*[\d一二三四五六七八九十百千]+|访谈(了|对象)?\s*[\d一二三四五六七八九十百千]+|个案|案例(之一?)?\s*[\d一二三四五六七八九十百千]+|数据(来源|来自)|材料(来源|来自|取自)|调研(对象|地点)|回收(有效)?问卷\s*[\d一二三四五六七八九十百千]+|N\s*=|n\s*=\s*\d|档案(藏|馆藏)|共?[\d一二三四五六七八九十百千]+\s*(册|封|份|件|卷|条|篇))")


def detect_review(text, blocks, lang="zh"):
    """判定是否为纯学科综述类稿件。返回 (是否综述, 依据说明)。
    标题信号为主（综述/述评/研究进展等），辅以结构旁证（无实证章节+转述动词密度极高）。"""
    title = ""
    for b in blocks:
        if b["type"] == "heading":
            title = re.sub(r"^#+\s*", "", b["text"]).strip()
            break
    if not title:
        for b in blocks:
            if b["type"] == "para" and len(b["text"].strip()) >= 5:
                title = b["text"][:60].strip()
                break
    if title and (REVIEW_TITLE_RE_EN if lang == "en" else REVIEW_TITLE_RE).search(title):
        return True, "标题命中综述类信号词"
    chars = len(re.sub(r"\s", "", text))
    if chars < 1500:
        return False, ""  # 篇幅过短，结构旁证不足，不做误判
    per_k = chars / 1000.0
    n_attrib = len(ATTRIB_RE.findall(text))
    if not EMPIRICAL_RE.search(text) and n_attrib / per_k >= 6.0:
        return True, "无实证/方法/对策章节且转述动词密度≥6处/千字"
    return False, ""


def scan_review(text, blocks):
    """纯综述专项：三大病灶检查。仅在 detect_review 为 True（或 --review yes）时调用。
    病灶：①罗列式综述（无分歧/无演进/无盲区）②只综不述（无评判无分析）③综述与研究问题脱节。"""
    findings = []
    ref_start = None
    for i, b in enumerate(blocks):
        if re.match(r"^(#{0,6}\s*)?(参考文献|references|REFERENCES)", b["text"], re.I):
            ref_start = i
            break
    body = "\n".join(b["text"] for b in blocks[:ref_start]) if ref_start is not None else text
    per_k = max(len(re.sub(r"\s", "", body)), 1) / 1000.0

    n_attrib = len(ATTRIB_RE.findall(body))
    n_debate = len(DEBATE_RE.findall(body))
    n_evo = len(EVO_RE.findall(body))
    n_gap = len(GAP_RE.findall(body))
    n_crit = len(CRIT_RE.findall(body))
    n_ana = len(ANALYSIS_RE.findall(body))
    n_link = len(LINK_RE.findall(body))
    n_name = len(NAME_ATTRIB_RE.findall(body))

    if n_debate == 0:
        findings.append({"sid": "DOC", "rule": "REV-nodebate", "layer": "L3",
                         "label": "【综述①】罗列式综述：未点出专家分歧在哪",
                         "hit": "分歧/争论/质疑类信号 0 处",
                         "weight": 2.5, "action": "画地形：把相关专家按观点分派归类陈述（不按时间、不按人名排队）——先摆对立面，再谈交集；每派给一句自己的判断"})
    if n_evo == 0:
        findings.append({"sid": "DOC", "rule": "REV-noevo", "layer": "L3",
                         "label": "【综述①】未呈现学术演进逻辑（谁修正了谁、谁被谁挑战）",
                         "hit": "演进/修正/挑战/脉络类信号 0 处",
                         "weight": 2.5, "action": "标路线：以最新观点（当前最先进最合理）为终点倒着写——先立终点，再逐级回溯此前观点各缺在哪里、被谁修正、被谁挑战"})
    if n_gap == 0:
        findings.append({"sid": "DOC", "rule": "REV-nogap", "layer": "L4",
                         "label": "【综述①】未指出当前研究盲区在哪",
                         "hit": "空白/盲区/尚未/鲜有类信号 0 处",
                         "weight": 2.5, "action": "指出空白：从最新观点出发倒着找——学界忽略了什么？极少人关注什么？逐条列出未解问题"})
    if n_attrib / per_k >= 4.0 and (n_crit + n_ana) / per_k < 1.0:
        findings.append({"sid": "DOC", "rule": "REV-nocrit", "layer": "L4",
                         "label": "【综述②】只有「综」没有「述」：只转述、不评判",
                         "hit": "转述 %.1f处/千字 vs 评判分析 %.1f处/千字" % (n_attrib / per_k, (n_crit + n_ana) / per_k),
                         "weight": 2.5, "action": "逐派介入观点：该派解释力在哪、局限在哪、与你的研究问题何干；对比两派而非并列复述——少复述、多分析"})
    if n_link == 0:
        findings.append({"sid": "DOC", "rule": "REV-disconnect", "layer": "L4",
                         "label": "【综述③】综述与研究问题脱节（全文未见本文/本研究落脚）",
                         "hit": "本文/本研究/笔者 0 处",
                         "weight": 2.0, "action": "立旗帜：每一小节收束到你的研究问题，结尾一针见血点出本文要占住哪个空白——综述必须成为问题意识的地基，不能论证缺口的文献建议删除"})
    if n_name >= 10 or n_name / per_k >= 3.0:
        findings.append({"sid": "DOC", "rule": "REV-nameheavy", "layer": "L1",
                         "label": "【综述②】人名堆砌：转述以「某某认为/指出」领起",
                         "hit": "「某某（认为/指出/提出）」%d 处" % n_name,
                         "weight": 1.5, "action": "少一点人名，多一点判断：按观点归类陈述，代表人物一笔带过，把笔墨从复述转向分析"})
    return findings


def scan_quality(text, blocks, is_review=False, lang="zh"):
    """学术质量体检：系统性（结构完整度）+ 严谨性（论证/方法），以及三大问题：
    ①研究问题不聚焦 ②理论贡献/创新点不鲜明（未挑战假设/未填空白）③论证方法设计缺陷。
    普通论文默认启用；综述稿跳过方法类检查（综述不要求实证方法）。
    返回 layer="Q" 的 findings，单独计分，不计入 AI 味指数。"""
    findings = []
    # 收集章节标题文本
    head_text = " ".join(b["text"] for b in blocks if b["type"] == "heading")
    body = text
    ref_start = None
    for i, b in enumerate(blocks):
        if re.match(r"^(#{0,6}\s*)?(参考文献|references|REFERENCES)", b["text"], re.I):
            ref_start = i
            break
    if ref_start is not None:
        body = "\n".join(b["text"] for b in blocks[:ref_start])
    per_k = max(len(re.sub(r"\s", "", body)), 1) / 1000.0
    en = (lang == "en")

    # v1.11：只看标题正则会把「把综述写进问题的提出」「把方法写进理论框架与分析策略」
    # 这类完全规范的好稿误判为缺章（实测误报率高）。改为「标题 或 正文信号」双重证据。
    def has_sec(heading_re, body_re, min_body_hits=2):
        return bool(heading_re.search(head_text)) or len(body_re.findall(body)) >= min_body_hits

    if en:
        has_review = has_sec(SEC_REVIEW_RE_EN, BODY_REVIEW_RE_EN)
        has_theory = has_sec(SEC_THEORY_RE_EN, BODY_THEORY_RE_EN)
        has_method = has_sec(SEC_METHOD_RE_EN, BODY_METHOD_RE_EN)
        has_analysis = has_sec(SEC_ANALYSIS_RE_EN, BODY_ANALYSIS_RE_EN)
        has_concl = has_sec(SEC_CONCL_RE_EN, BODY_CONCL_RE_EN)
    else:
        has_review = has_sec(SEC_REVIEW_RE, BODY_REVIEW_RE)
        has_theory = has_sec(SEC_THEORY_RE, BODY_THEORY_RE)
        has_method = has_sec(SEC_METHOD_RE, BODY_METHOD_RE)
        has_analysis = has_sec(SEC_ANALYSIS_RE, BODY_ANALYSIS_RE)
        has_concl = has_sec(SEC_CONCL_RE, BODY_CONCL_RE)
    has_problem = bool(SEC_PROBLEM_RE.search(head_text))

    # ---- 系统性：结构完整度 ----
    # 综述稿本就无实证方法章节，不要求方法块；普通论文要求方法块
    if not is_review and not has_review:
        findings.append({"sid": "DOC", "rule": "Q-sys-noreview", "layer": "Q",
                         "label": "【系统性】缺文献综述/研究述评章节",
                         "hit": "标题中无 文献综述/研究述评/相关研究",
                         "weight": 2.0,
                         "action": "补一节文献综述：按领域争论归类（非按人名排队），落到本文要占的空白——综述须成为问题意识的地基"})
    if not has_theory:
        findings.append({"sid": "DOC", "rule": "Q-sys-notheory", "layer": "Q",
                         "label": "【系统性】缺理论/分析框架（观点散落、无统摄视角）",
                         "hit": "标题中无 理论框架/分析框架/理论视角",
                         "weight": 2.0,
                         "action": "明确一个理论框架/分析视角，让全文分析有统一抓手；避免就事论事、论断无依托"})
    if not is_review:
        if not has_method:
            findings.append({"sid": "DOC", "rule": "Q-sys-nomethod", "layer": "Q",
                             "label": "【系统性/严谨性】缺研究方法/数据说明章节",
                             "hit": "标题中无 研究方法/数据来源/样本",
                             "weight": 2.5,
                             "action": "补研究方法：说明数据/样本/案例来源、选取标准、分析策略，使结论可被检验"})
        elif not (SAMPLE_RE_EN if en else SAMPLE_RE).search(body):
            findings.append({"sid": "DOC", "rule": "Q-rigor-nosample", "layer": "Q",
                             "label": "【严谨性】有方法章节但未说明样本/数据来源",
                             "hit": "方法章节未见 样本量/访谈对象/案例数/数据来源",
                             "weight": 2.0,
                             "action": "在方法部分写明样本量、对象选取、数据出处或案例范围，否则结论缺乏支撑"})
    if not has_analysis:
        findings.append({"sid": "DOC", "rule": "Q-sys-noanalysis", "layer": "Q",
                         "label": "【系统性】缺分析/发现章节（只有观点堆砌、无论证展开）",
                         "hit": "标题中无 结果/研究发现/实证分析/讨论",
                         "weight": 1.5,
                         "action": "补分析章节：用材料展开论证，而非直接下结论；每节给出证据→机制→边界"})
    if not has_concl:
        findings.append({"sid": "DOC", "rule": "Q-sys-noconcl", "layer": "Q",
                         "label": "【系统性】缺结论/讨论/启示章节",
                         "hit": "标题中无 结论/研究启示/结语",
                         "weight": 1.5,
                         "action": "收束全文：回应研究问题、点明贡献与边界、给出启示或展望"})

    # ---- 问题①：研究问题不聚焦 ----
    title = ""
    for b in blocks:
        if b["type"] == "heading":
            title = re.sub(r"^#+\s*", "", b["text"]).strip()
            break
    if not title:
        for b in blocks:
            if b["type"] == "para" and len(b["text"].strip()) >= 5:
                title = b["text"][:60].strip()
                break
    if en:
        broad_hit = bool(BROAD_TITLE_RE_EN.search(title)) and bool(
            BROAD_VERB_RE_EN.search(title))
    else:
        broad_hit = bool(BROAD_TITLE_RE.search(title)) and bool(
            BROAD_VERB_RE.search(title))
    if title and broad_hit:
        findings.append({"sid": "DOC", "rule": "Q-focus-broadtitle", "layer": "Q",
                         "label": "【聚焦度①】标题过宽：含全域/全面/新时代等词+泛动词",
                         "hit": title[:40],
                         "weight": 2.0,
                         "action": "收窄切口：用「具体对象+具体机制+具体情境」替换泛化词；好标题自带一个可证伪的研究问题"})
    if not (RQ_RE_EN if en else RQ_RE).search(body):
        findings.append({"sid": "DOC", "rule": "Q-focus-noRQ", "layer": "Q",
                         "label": "【聚焦度①】全文未见明确研究问题表述",
                         "hit": "无 研究问题/本文研究/本文聚焦 等表述",
                         "weight": 2.0,
                         "action": "在引言收束处用一两句点明：本文要回答什么、为什么值得回答（避免多问题并行、避免只写意义不写问题）"})

    # ---- 问题②：理论贡献/创新点不鲜明 ----
    if not (CONTRIB_KEY_RE_EN if en else CONTRIB_KEY_RE).search(body):
        findings.append({"sid": "DOC", "rule": "Q-contrib-none", "layer": "Q",
                         "label": "【贡献②】未见理论贡献/创新点陈述",
                         "hit": "全文无 创新点/理论贡献/边际贡献 等表述",
                         "weight": 2.0,
                         "action": "明确写出贡献：本文挑战了哪个理论假设？填补了哪块空白？推进了哪一步认知？旗帜鲜明、一针见血"})
    else:
        has_vague = bool((CONTRIB_VAGUE_RE_EN if en else CONTRIB_VAGUE_RE).search(body))
        has_specific = bool((CONTRIB_SPECIFIC_RE_EN if en else CONTRIB_SPECIFIC_RE).search(body))
        if has_vague and not has_specific:
            findings.append({"sid": "DOC", "rule": "Q-contrib-vague", "layer": "Q",
                             "label": "【贡献②】创新点表述空泛（仅「丰富/拓展视角/提供参考」）",
                             "hit": "贡献类信号存在但无 填补空白/修正/挑战 等具体指向",
                             "weight": 1.5,
                             "action": "把「丰富了…研究」改成具体判断：挑战了什么假设、弥补了什么缺口、边界在哪——少复述多论证"})

    # ---- 问题③：论证方法设计缺陷（仅实证稿）----
    if STRICT_EMPIRICAL_RE.search(body) and not is_review:
        if not has_method:
            # 已在 Q-sys-nomethod 报过，避免重复
            pass
        elif not SAMPLE_RE.search(body):
            # 已在 Q-rigor-nosample 报过
            pass
        # 方法—问题匹配轻量检查：量化信号但方法章节只见定性词
        method_block = ""
        if has_method:
            # 取方法章节附近文本（简单取含「方法」标题后的段落）
            for b in blocks:
                if (SEC_METHOD_RE_EN if en else SEC_METHOD_RE).search(b["text"]):
                    idx = blocks.index(b)
                    method_block = "\n".join(bl["text"] for bl in blocks[idx:idx + 6])
                    break
        if method_block and re.search(r"(访谈|个案|质性|定性|参与式观察|文本分析)", method_block) \
                and re.search(r"(回归(分析|模型)?|问卷(量)?(为|共)|量表|SPSS|Stata|OLS|logit|probit)", body) \
                and not re.search(r"(回归|问卷(量)?(为|共)|量表|SPSS|Stata)", method_block):
            findings.append({"sid": "DOC", "rule": "Q-method-mismatch", "layer": "Q",
                             "label": "【方法③】方法与研究设计可能不匹配（正文称量化却无量化方法）",
                             "hit": "正文出现 回归/问卷/量表 但方法章节未见对应说明",
                             "weight": 1.5,
                             "action": "统一方法表述：若用回归/问卷/量表，方法章节须对应说明抽样、测量与检验策略"})

    # ---- v1.9.0 论证偏食：只找支持自己的证据，无对立观点处理（反例—回应缺失）
    if len(re.sub(r"\s", "", body)) >= 1200 and \
            not ((COUNTER_RE_EN if en else ZH_COUNTER_RE).search(body)):
        findings.append({"sid": "DOC", "rule": "Q-rigor-echo", "layer": "Q",
                         "label": "【严谨性·论证偏食】全文未处理任何对立观点/反例",
                         "hit": "只检索支持自己的证据，无让步—回应结构",
                         "weight": 2.5,
                         "action": "主动引入1-2项立场相悖的研究：构建反例→回应反例→强化论点（先转述对方最强版本，再说明其局限或适用条件，论点收窄反而更精确，见 references/17 §一）"})

    return findings


def guess_field(text):
    """按学科信号词计数，返回前2个 (学科, 命中数)。命中数差距大时只信第一名。"""
    scores = {}
    for field, kws in FIELD_HINTS.items():
        n = sum(1 for kw in kws.split() if kw in text)
        if n >= 2:
            scores[field] = n
    top2 = sorted(scores.items(), key=lambda x: -x[1])[:2]
    return top2


def guess_genre(text, blocks):
    """v2.5 体裁自动判定：按标题与正文信号词，返回 journal/thesis/grant/report。"""
    title = ""
    for b in blocks:
        if b["type"] == "heading":
            title = b["text"]
            break
    blob = (title + "\n" + text)
    if re.search(r"(学位论文|毕业论文|硕士学位|博士学位|博士论文|硕士论文|毕业设计|答辩)", blob):
        return "thesis"
    if re.search(r"(课题?申报书|项目申请书|申报书|立项|开题报告?|研究?设计?论证|结项|中期检查)", blob):
        return "grant"
    if re.search(r"(调研报告|咨询报告|研究报告|评估报告|决策咨询|对策报告|情况报告)", blob):
        return "report"
    return "journal"


# ---------------------------------------------------------------- 评分
def score(findings, chars, genre=None):
    per_k = max(chars, 1) / 1000.0
    layer_hits, layer_w = {}, {}
    for f in findings:
        layer_hits[f["layer"]] = layer_hits.get(f["layer"], 0) + 1
        layer_w[f["layer"]] = layer_w.get(f["layer"], 0.0) + f["weight"]
    scores = {}
    for L in LAYER_NAMES:
        d = layer_w.get(L, 0.0) / per_k
        scores[L] = round(100 * (1 - math.exp(-d / LAYER_SCALE[L])), 1)
    # v2.5 体裁权重调整（仅影响 index 合成；各层得分不变）
    adj = GENRE_PROFILES.get(genre, {})
    w_index = dict(LAYER_WEIGHT)
    for L, m in adj.items():
        if L in w_index:
            w_index[L] = round(w_index[L] * m, 4)
    # AI 味指数只算写作痕迹层（L0–L6），投稿合规（S0）单独报，不污染指数
    total = round(sum(scores[L] * w_index[L] for L in WRITING_LAYERS), 1)
    grade = ("轻微" if total <= 20 else "中等" if total <= 40 else
             "偏重" if total <= 60 else "严重")
    s0 = scores.get("S0", 0.0)
    s0_grade = ("良好" if s0 <= 15 else "需注意" if s0 <= 40 else "硬伤较多")
    # 学术质量体检（Q）同样独立计分，不计入 AI 味指数：越高=问题越多
    q = scores.get("Q", 0.0)
    q_grade = ("扎实" if q <= 15 else "有瑕疵" if q <= 40 else "问题较多")
    # v2.5 AI 特征密度：写作痕迹层命中句总数 / 千字（与检测阈值可直接对照，可对外宣称）
    ai_density = round(sum(layer_hits.get(L, 0) for L in WRITING_LAYERS) / per_k, 2)
    return {"index": total, "grade": grade, "layers": scores, "s0": s0, "s0_grade": s0_grade,
            "q": q, "q_grade": q_grade,
            "hits": layer_hits, "weighted": {k: round(v, 1) for k, v in layer_w.items()},
            "density": {L: round(layer_w.get(L, 0) / per_k, 2) for L in LAYER_NAMES},
            "ai_density": ai_density, "genre": genre or "journal",
            "genre_label": GENRE_LABEL.get(genre or "journal", "期刊论文")}


# ---------------------------------------------------------------- 报告
def merge_by_sid(findings):
    """同一句的多条命中合并为一个工单条目（省 token 的关键）。"""
    per_sid = {}
    for f in findings:
        e = per_sid.get(f["sid"])
        if e is None:
            e = per_sid[f["sid"]] = {"sid": f["sid"], "w": 0.0, "items": [], "hits": []}
        e["w"] = round(e["w"] + f["weight"], 2)
        if f["hit"] not in e["hits"]:
            e["hits"].append(f["hit"])
        if (f["layer"], f["label"]) not in [(a, b) for a, b, _ in e["items"]]:
            e["items"].append((f["layer"], f["label"], f["action"]))
    return sorted(per_sid.values(), key=lambda e: (-e["w"], e["sid"]))


def build_report(path, text, blocks, findings, sc, stats, top, is_review=False, lang="zh", genre="journal"):
    chars = len(re.sub(r"\s", "", text))
    sent_index = {}
    for b in blocks:
        sent_index[b["id"]] = b["text"]
        for s in b["sents"]:
            sent_index[s["id"]] = s["text"]

    entries = merge_by_sid(findings)
    order = ["L0", "L4", "L6", "L5", "L3", "L1", "L2"]

    L = []
    A = L.append
    A("# 社科论文 AI 痕迹诊断报告")
    A("")
    A("文件：`%s`" % os.path.basename(path))
    A("规模：%d 字 / %d 段 / %d 句（均句长 %s 字，离散度 CV=%s）" % (
        chars, sum(1 for b in blocks if b["type"] == "para"), stats.get("n", 0),
        stats.get("mean", "-"), stats.get("cv", "-")))
    if lang == "en":
        A("语言模式：**英文稿（v2.2）**｜中文学科信号初判不适用于英文稿，请向作者确认研究领域；"
          "`references/00-field-map.md` 的学科话语条目仍可参照使用")
        A("")
        A("> ⚠ **指数口径**：AI 味指数按中文语料校准，英文稿请只看「改写前后的相对下降幅度」，"
          "不要套用中文的 ≤20/≤40/≤60 分级阈值。详见 `references/20-english-papers.md`。")
    fg = [] if lang == "en" else guess_field(text)
    if fg:
        A("学科初判：%s → 加载 references/00 对应学科节；与实际不符时以用户告知为准" %
          "、".join("%s（信号%d）" % (f, n) for f, n in fg))
    A("")
    A("> 【学术诚信提示 · 本工具定位】本工具是**语言编辑辅助**，目标是提升学术语言质量、降低 AI 写作特征；"
      "它**不免除你披露 AI 协助的义务**，也不替代你本人对文献、数据与论点的核实。最终查重与 AIGC 检测以目标刊物政策为准，建议投稿时据实声明 AI 使用情况。")
    if genre != "journal":
        A("")
        A("> 当前体裁模式：**%s**（不同体裁对痕迹层权重有差异，已自动重标定指数）。" % GENRE_LABEL.get(genre, genre))
    A("")
    A("## 一、AI味指数")
    A("")
    A("**%s / 100 → %s**" % (sc["index"], sc["grade"]))
    A("")
    A("**AI 特征密度：%s 处 / 千字**（写作痕迹层命中句总数 ÷ 篇幅；数值越低越干净，可直接与 AIGC 检测阈值对照）。" % sc["ai_density"])
    A("")
    A("| 层 | 命中 | 加权密度/千字 | 得分 |")
    A("|---|---|---|---|")
    for Lk in ["L0", "L1", "L2", "L3", "L4", "L5", "L6"]:
        A("| %s %s | %d | %s | %s |" % (Lk, LAYER_NAMES[Lk], sc["hits"].get(Lk, 0),
                                        sc["density"][Lk], sc["layers"][Lk]))
    A("")
    A("**投稿合规层 S0（不计入 AI 味指数）：%s → %s**" % (sc["s0"], sc["s0_grade"]))
    A("")
    A("> S0 检测参考文献对应/重复/体例/卷期页码、摘要与关键词、图表题注、英文摘要、匿名盲审等投稿格式规范。它衡量「投稿前合规」，与写作痕迹无直接关系，单独清理即可。")
    A("")
    # ---- 学术质量体检（系统性 / 严谨性 + 三大问题）----
    q_items = [f for f in findings if f.get("layer") == "Q"]
    A("**学术质量体检 Q（系统性/严谨性+三大问题，不计入 AI 味指数）：%s → %s**" % (sc["q"], sc["q_grade"]))
    A("")
    A("> 系统性 = 结构是否完整（综述/理论框架/方法/分析/结论五块是否齐备）；严谨性 = 论证与方法的支撑力。另查三大常见硬伤：①研究问题不聚焦 ②理论贡献/创新点不鲜明（未挑战假设/未填空白）③论证方法设计缺陷。详见 `references/16-quality-check.md`。")
    A("")
    if q_items:
        A("### 体检明细")
        A("")
        for f in q_items:
            A("- **%s**：%s" % (f["label"], f["action"]))
        A("")
    else:
        A("- 未检出系统性与严谨性硬伤：结构完整、问题聚焦、贡献鲜明、方法清晰。保持即可。")
        A("")
    if is_review:
        rev_items = [f for f in findings if str(f.get("rule", "")).startswith("REV-")]
        A("## ⚑ 综述专项诊断（本文判定为纯综述稿件）")
        A("")
        A("> 三大病灶检查（①罗列式：无分歧/无演进/无盲区 ②只综不述 ③与研究问题脱节），改写按四步法：**画地形 → 标路线 → 指出空白 → 立旗帜**，详见 `references/14-review-paper-guide.md`。")
        A("")
        if rev_items:
            for f in rev_items:
                A("- **%s**：%s" % (f["label"], f["action"]))
        else:
            A("- 未检出三大病灶：综述已具备分歧、演进、空白与问题关联的要素，保持即可。")
        A("")
        A("> 铁律：综述里每一句话都要与研究问题实际关联；不能论证研究缺口的文献建议删除；**少一点人名，多一点判断；少一点复述，多一点分析**。")
        A("")
    if stats.get("cv", 1) < 0.38 and stats.get("n", 0) >= 20:
        A("> 句长节奏单调（CV=%s < 0.38）：AI 文本的典型特征。改写时刻意长短交错。" % stats["cv"])
        A("")
    if stats.get("mean", 0) >= 46:
        if lang == "en":
            A("> 均句长 %s（约 %d 词）偏长：英文学术写作建议均句长 15-24 词，并与短句（8-12 词）交错——句长波动（burstiness）低本身就是 AI 指纹。"
              % (stats["mean"], round(stats["mean"] / 2.2)))
        else:
            A("> 均句长 %s 字偏长：中文社科可读性建议均句长 28-42 字。" % stats["mean"])
        A("")

    A("## 二、优先处理工单（按句合并，前 %d 句）" % min(top, len(entries)))
    A("")
    for e in entries[:top]:
        src = sent_index.get(e["sid"], "")
        tags = "；".join("%s·%s" % (lk, lb) for lk, lb, _ in e["items"])
        A("- `%s` 权重%.1f｜%s" % (e["sid"], e["w"], tags))
        if src:
            A("  - 原文：%s" % (src[:140] + ("…" if len(src) > 140 else "")))
        elif e["sid"] == "DOC":
            A("  - 原文：（全文级，无需回填，需与作者确认）")
        for lk, lb, act in e["items"]:
            A("  - [%s] %s" % (lk, act))
    A("")
    if len(entries) > top:
        A("> 另有 %d 个命中句未列出（提高 --top 可查看）。" % (len(entries) - top))
        A("")

    counts = {}
    for f in findings:
        if f["layer"] in ("L1", "L6"):
            counts[f["hit"]] = counts.get(f["hit"], 0) + 1
    hot = sorted(counts.items(), key=lambda x: -x[1])[:20]
    if hot:
        A("## 三、高频空转词")
        A("")
        A("  ".join("%s×%d" % (k, v) for k, v in hot if v >= 2) or "（无重复项）")
        A("")

    doc_level = [f for f in findings if f["sid"] == "DOC" and f["layer"] != "S0"]
    s0_level = [f for f in findings if f["sid"] == "DOC" and f["layer"] == "S0"]
    if doc_level or s0_level:
        A("## 四、全文级问题（必须先处理）")
        A("")
        if doc_level:
            A("### 写作结构与痕迹")
            A("")
            for f in doc_level:
                A("- **%s**：%s" % (f["label"], f["action"]))
            A("")
        if s0_level:
            A("### 投稿合规（S0）")
            A("")
            for f in s0_level:
                A("- **%s**：%s" % (f["label"], f["action"]))
            A("")

    A("## 五、下一步")
    A("")
    A("1. 全文级问题（第四节）决定要不要重构，先跟作者确认，别自作主张改骨架。")
    A("2. 逐条改写工单里的句子，写成 `edits.json`：`{\"P12S3\": \"改后句子\", ...}`。")
    A("3. `python patch.py --index index.json --edits edits.json --out revised.md` 精准回填。")
    A("4. `python verify.py --original 原文 --revised revised.md` 过保真闸门。")
    return "\n".join(L)


def build_flagged(blocks, findings):
    ids, per = [], {}
    for f in findings:
        if f["sid"] == "DOC":
            continue
        per.setdefault(f["sid"], []).append(f)
        if f["sid"] not in ids:
            ids.append(f["sid"])
    idx = {}
    for b in blocks:
        idx[b["id"]] = b["text"]
        for s in b["sents"]:
            idx[s["id"]] = s["text"]
    out = ["# 命中句原文（仅这些需要改写，其余原文零改动）", ""]
    for sid in ids:
        if sid not in idx:
            continue
        tags = "、".join(sorted({f["label"] for f in per[sid]}))
        out.append("## %s ｜ %s" % (sid, tags))
        out.append(idx[sid])
        out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------- 网页报告
def hesc(t):
    return (str(t).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _bar_color(v):
    return "#16a34a" if v <= 20 else "#d97706" if v <= 40 else "#ea580c" if v <= 60 else "#dc2626"


def build_report_html(path, text, blocks, findings, sc, stats, top=40, is_review=False, lang="zh", genre="journal"):
    chars = len(re.sub(r"\s", "", text))
    sent_index = {}
    for b in blocks:
        sent_index[b["id"]] = b["text"]
        for s in b["sents"]:
            sent_index[s["id"]] = s["text"]
    entries = merge_by_sid(findings)
    fg = guess_field(text)
    idx_col = _bar_color(sc["index"])

    layers = []
    for Lk in ["L0", "L1", "L2", "L3", "L4", "L5", "L6"]:
        v = sc["layers"].get(Lk, 0)
        layers.append(
            '<div class="lrow"><span class="lname">%s %s</span>'
            '<div class="lbar"><i style="width:%d%%;background:%s"></i></div>'
            '<span class="lval">%s</span></div>'
            % (Lk, hesc(LAYER_NAMES[Lk]), min(int(v), 100), _bar_color(v), v))
    s0_v = sc.get("s0", 0)
    layers.append(
        '<div class="lrow"><span class="lname">S0 投稿合规层（不计入指数）</span>'
        '<div class="lbar"><i style="width:%d%%;background:%s"></i></div>'
        '<span class="lval">%s</span></div>'
        % (min(int(s0_v), 100), _bar_color(s0_v), sc.get("s0_grade", "-")))

    cards = []
    for e in entries[:top]:
        src = sent_index.get(e["sid"], "")
        tags = "".join('<span class="tag">%s</span>' % hesc(lk + "·" + lb)
                       for lk, lb, _ in e["items"])
        acts = "".join('<div class="act">▸ %s</div>' % hesc(act)
                       for _, _, act in e["items"])
        src_html = (hesc(src[:160]) + ("…" if len(src) > 160 else "")) if src \
            else "<i>（全文级问题，需与作者确认）</i>"
        cards.append(
            '<div class="card"><div class="chead"><b class="sid">%s</b>'
            '<span class="wt">权重 %s</span></div>'
            '<div class="tags">%s</div><div class="src">%s</div><div class="acts">%s</div></div>'
            % (hesc(e["sid"]), e["w"], tags, src_html, acts))

    doc_items = "".join('<li><b>%s</b>：%s</li>' % (hesc(f["label"]), hesc(f["action"]))
                        for f in findings if f["sid"] == "DOC")

    if is_review:
        rev_items = [f for f in findings if str(f.get("rule", "")).startswith("REV-")]
        rev_lis = "".join('<li><b>%s</b>：%s</li>' % (hesc(f["label"]), hesc(f["action"]))
                          for f in rev_items) or "<li>未检出三大病灶：综述已具备分歧、演进、空白与问题关联的要素，保持即可。</li>"
        rev_panel = ('<div class="panel"><h2>⚑ 综述专项诊断（纯综述稿件）</h2>'
                     '<div class="note">三大病灶检查：①罗列式综述（无分歧/无演进/无盲区）②只综不述 ③与研究问题脱节。'
                     '改写按四步法：<b>画地形→标路线→指出空白→立旗帜</b>，详见 references/14-review-paper-guide.md。</div>'
                     '<ul>%s</ul>'
                     '<div class="note">铁律：每一句话都要与研究问题关联；不能论证缺口的文献建议删除——'
                     '少一点人名，多一点判断；少一点复述，多一点分析。</div></div>' % rev_lis)
    else:
        rev_panel = ""

    q_items = [f for f in findings if f.get("layer") == "Q"]
    q_lis = "".join('<li><b>%s</b>：%s</li>' % (hesc(f["label"]), hesc(f["action"]))
                    for f in q_items) or "<li>未检出系统性与严谨性硬伤：结构完整、问题聚焦、贡献鲜明、方法清晰。保持即可。</li>"
    q_panel = ('<div class="panel"><h2>⚑ 学术质量体检 Q（系统性 / 严谨性 + 三大问题）</h2>'
               '<div class="gdesc">得分 <b>%s</b> → %s（不计入 AI 味指数；越高=问题越多）</div>'
               '<div class="note">系统性=结构是否齐备（综述/理论框架/方法/分析/结论）；严谨性=论证与方法支撑力。'
               '另查三大硬伤：①研究问题不聚焦 ②理论贡献/创新点不鲜明（未挑战假设/未填空白）③论证方法设计缺陷。'
               '详见 references/16-quality-check.md。</div><ul>%s</ul></div>'
               % (sc.get("q", 0), sc.get("q_grade", "-"), q_lis))

    fg_meta = (("｜学科初判：" + "、".join("%s(%d)" % f for f in fg)) if fg else "") + \
              (("｜体裁模式：%s（已自动重标定指数）" % GENRE_LABEL.get(genre, genre)) if genre != "journal" else "")
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>社科论文 AI 痕迹诊断报告</title><style>
body{font-family:"Microsoft YaHei","PingFang SC",sans-serif;max-width:960px;margin:0 auto;padding:24px 16px;color:#1f2937;background:#f8fafc}
h1{font-size:22px;margin:0 0 4px} .meta{color:#6b7280;font-size:13px;margin-bottom:16px}
.gauge{display:flex;align-items:center;gap:16px;background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:16px 20px;margin-bottom:16px}
.score{font-size:44px;font-weight:700;color:%s}.grade{font-size:16px;padding:2px 12px;border-radius:99px;color:#fff;background:%s}
.gdesc{color:#6b7280;font-size:13px}
.panel{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:16px 20px;margin-bottom:16px}
h2{font-size:16px;margin:0 0 12px}
.lrow{display:flex;align-items:center;gap:10px;margin:6px 0}
.lname{width:210px;font-size:13px;color:#374151;flex-shrink:0}
.lbar{flex:1;height:10px;background:#f1f5f9;border-radius:6px;overflow:hidden}
.lbar i{display:block;height:100%%}.lval{width:40px;text-align:right;font-size:13px;font-weight:600}
.card{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:12px 16px;margin-bottom:10px}
.chead{display:flex;justify-content:space-between;align-items:center}
.sid{font-family:Consolas,monospace;color:#7c3aed;font-size:14px}
.wt{font-size:12px;color:#9ca3af}
.tags{margin:6px 0}.tag{display:inline-block;background:#eef2ff;color:#4338ca;border-radius:5px;padding:1px 7px;font-size:12px;margin:0 6px 4px 0}
.src{color:#4b5563;font-size:14px;background:#f9fafb;border-left:3px solid #e5e7eb;padding:6px 10px;margin:6px 0}
.acts{font-size:13px;color:#b45309}.act{margin:2px 0}
.note{color:#6b7280;font-size:13px;line-height:1.7}
.disc{background:#fff7ed;border:1px solid #fed7aa;color:#9a3412;font-size:13px;line-height:1.7}
ol,ul{padding-left:20px;font-size:14px;line-height:1.8}
</style></head><body>
<h1>社科论文 AI 痕迹诊断报告</h1>
<div class="meta">文件：%s ｜ %d 字 · %d 段 · %d 句 ｜ 均句长 %s 字（CV=%s）%s ｜ AI特征密度 %s 处/千字</div>

<div class="gauge"><div class="score">%s</div>
<div><span class="grade">%s</span><div class="gdesc">AI味指数 0–100，越低越好。≤20 轻微 / ≤40 中等 / ≤60 偏重 / &gt;60 严重</div></div></div>

<div class="panel disc">【学术诚信提示】本工具是语言编辑辅助，目标是提升学术语言质量、降低 AI 写作特征；它不免除你披露 AI 协助的义务，也不替代你本人对文献、数据与论点的核实。最终查重与 AIGC 检测以目标刊物政策为准。</div>

<div class="panel"><h2>七层痕迹得分（AI 味指数来源）</h2>%s</div>

<div class="panel"><h2>投稿合规层 S0（不计入 AI 味指数）</h2><div class="gdesc">得分 <b>%s</b> → %s</div><div class="note">检测参考文献对应/重复/体例/卷期页码、摘要与关键词、图表题注、英文摘要、匿名盲审等投稿格式规范。属投稿前合规清理，与写作痕迹无直接关系，单独处理。</div></div>

%s

%s

<div class="panel"><h2>优先处理工单（按句合并，前 %d 句）</h2>%s</div>

%s

<div class="panel"><h2>这份报告怎么用</h2>
<ol><li>把本报告发给 AI 助手，说「按这份诊断报告改写论文」。</li>
<li>全文级问题（若有）先与作者确认是否调整结构。</li>
<li>改写完成后会另生成《修订对照表 revisions.html》，逐句展示改了什么、为什么改。</li></ol>
<div class="note">本报告由规则引擎自动生成（零人工、零联网）；引注与数据的最终核实仍需联网核查或作者确认。</div></div>
</body></html>""" % (
        idx_col, idx_col, hesc(os.path.basename(path)), chars,
        sum(1 for b in blocks if b["type"] == "para"), stats.get("n", 0),
        stats.get("mean", "-"), stats.get("cv", "-"),
        fg_meta, sc["ai_density"],
        sc["index"], sc["grade"], "".join(layers), sc["s0"], sc["s0_grade"], rev_panel, q_panel,
        min(top, len(entries)),
        "".join(cards) or "<div class='note'>无命中工单</div>",
        ('<div class="panel"><h2>全文级结构问题（必须先处理）</h2><ul>%s</ul></div>' % doc_items) if doc_items else "",
    )


# ---------------------------------------------------------------- main
def main():
    ap = CnParser(description="社科论文 AI 痕迹扫描器")
    ap.add_argument("input")
    ap.add_argument("-o", "--outdir", default=None, help="产出目录，默认 <输入目录>/.deai")
    ap.add_argument("--workspace", default=None,
                    help="可写工作目录（云端/扣子沙箱用）；亦可用环境变量 DEAI_WORKSPACE，状态目录落在 <workspace>/.deai")
    ap.add_argument("--format", choices=["md", "json", "both"], default="both")
    ap.add_argument("--top", type=int, default=45, help="工单句子数上限（控 token）")
    ap.add_argument("--focus", default=None,
                    help="只报告指定层，如 --focus L0,L4,L6（评分仍按全层计算；DOC 级问题始终保留）")
    ap.add_argument("--protect", default=None, help="保护词表（每行一个术语，命中不判罚）")
    ap.add_argument("--review", choices=["auto", "yes", "no"], default="auto",
                    help="纯综述专项：auto 自动判定 / yes 强制启用 / no 关闭（普通论文不启用）")
    ap.add_argument("--flagged", action="store_true", help="额外产出 flagged.md")
    ap.add_argument("--lang", choices=["auto", "zh", "en"], default="auto",
                    help="稿件语言：auto 自动判定（默认）/ zh 中文 / en 英文（v1.12 起支持，v2.2 六大破绽专项强化）")
    ap.add_argument("--genre", choices=["auto", "journal", "thesis", "grant", "report"], default="auto",
                    help="体裁模式（v2.5）：auto 按标题/结构自动猜 / journal 期刊 / thesis 学位 / grant 课题申报书 / report 咨询报告；影响 AI 味指数权重重标定")
    ap.add_argument("--quiet", action="store_true", help="不打印报告到 stdout")
    a = ap.parse_args()

    check_input(a.input, exts=(".md", ".txt", ".docx"), what="论文文件")
    try:
        text = load_text(a.input)
    except Exception as e:
        die("读取文件失败：%s" % e,
            ("docx 可能是「改名的假 Word 文件」——把 txt 直接改后缀成 .docx 并不会变成真 Word 文档",
             "docx 设置了打开密码 / 限制编辑",
             "文件不完整（下载或传输中断造成损坏）"),
            ("在 Word / WPS 里打开确认能正常阅读，再「另存为 .docx」后重试",
             "或把正文复制到记事本，另存为 .txt / .md（UTF-8）"))
    if not text.strip():
        die("文件是空的：一个字都没读到",
            ("文件本身没有文字，或正文全是图片（扫描件 / 截图）",
             "docx 加密导致正文抽取为空"),
            ("扫描件请先用 OCR（如 WPS 图片转文字）转成可编辑文字再试",))

    terms = []
    if a.protect and os.path.isfile(a.protect):
        terms = [l.strip() for l in load_text(a.protect).splitlines() if l.strip()]

    lang = detect_lang(text) if a.lang == "auto" else a.lang
    blocks = segment(text)
    findings = scan(text, blocks, terms, lang=lang)
    # v2.5 体裁模式：auto 自动判定，否则用用户指定
    genre = guess_genre(text, blocks) if a.genre == "auto" else a.genre
    # 纯综述专项：判定为纯综述才叠加三大病灶检查（普通论文不启用）
    is_review, rev_reason = detect_review(text, blocks, lang=lang)
    if a.review == "yes":
        is_review = True
        rev_reason = rev_reason or "--review yes 强制启用"
    elif a.review == "no":
        is_review = False
    if is_review:
        findings.extend(scan_review(text, blocks))
    # 学术质量体检（系统性 / 严谨性 + 三大问题），普通论文默认启用；综述稿跳过方法类检查
    try:
        findings.extend(scan_quality(text, blocks, is_review=is_review, lang=lang))
    except Exception:
        pass
    chars = len(re.sub(r"\s", "", text))
    sc = score(findings, chars, genre=genre)
    stats = sentence_stats(blocks)

    outdir = a.outdir or runtime.state_dir(a.input, explicit=a.workspace)
    try:
        os.makedirs(outdir, exist_ok=True)
    except OSError as e:
        die("无法创建输出目录：%s（%s）" % (outdir, e),
            ("目标位置在只读盘 / U盘写保护，或没有写入权限",
             "路径指到了系统保护目录（如 C:\\Program Files）"),
            ("用 -o 参数换一个可写目录，例如用户桌面下的文件夹",))
    # 写权限自检（best-effort：临时文件清理失败不应中断整个扫描）
    probe = os.path.join(outdir, "probe.tmp")
    try:
        with open(probe, "w") as _pf:
            _pf.write("")
        try:
            os.remove(probe)
        except OSError:
            pass
    except OSError as e:
        die("输出目录无法写入文件：%s（%s）" % (outdir, e),
            ("目标位置在只读盘 / U盘写保护，或没有写入权限"),
            ("用 -o 参数换一个可写目录，例如用户桌面下的文件夹",))

    index = {
        "source": os.path.abspath(a.input),
        "chars": chars,
        "raw_len": len(text),
        "text_sha_len": len(text),
        "protected": protected_spans(text),
        "citations": [[m.start(), m.end(), m.group(0)] for m in CITE_RE.finditer(text)],
        "blocks": [{k: v for k, v in b.items()} for b in blocks],
        "score": sc, "stats": stats,
        "is_review": is_review,
        "review_reason": rev_reason if is_review else "",
        "lang": lang,
        "findings": findings,
    }
    with open(os.path.join(outdir, "index.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=1)
    # patch.py 需要原文快照，避免源文件被改动后偏移错位
    with open(os.path.join(outdir, "source.txt"), "w", encoding="utf-8", newline="") as f:
        f.write(text)

    report_findings = findings
    if a.focus:
        keep = {x.strip().upper() for x in a.focus.split(",") if x.strip()}
        report_findings = [f for f in findings if f["sid"] == "DOC" or f["layer"] in keep]
    report = build_report(a.input, text, blocks, report_findings, sc, stats, a.top,
                          is_review=is_review, lang=lang, genre=genre)
    if a.focus:
        report = report.replace("# 社科论文 AI 痕迹诊断报告",
                                 "# 社科论文 AI 痕迹诊断报告（focus 模式：仅显示 %s 层工单，评分为全层）" % a.focus.upper(), 1)
    if a.format in ("md", "both"):
        with open(os.path.join(outdir, "report.md"), "w", encoding="utf-8") as f:
            f.write(report)
    # 网页版报告（作者浏览器直接打开，零 token 成本）
    try:
        with open(os.path.join(outdir, "report.html"), "w", encoding="utf-8") as f:
            f.write(build_report_html(a.input, text, blocks, report_findings, sc, stats, is_review=is_review, lang=lang, genre=genre))
    except Exception:
        pass
    if a.flagged:
        with open(os.path.join(outdir, "flagged.md"), "w", encoding="utf-8") as f:
            f.write(build_flagged(blocks, findings))

    if not a.quiet:
        print(report)
    print("\n---\n产出目录：%s" % outdir)
    print("AI味指数 %s（%s）｜AI特征密度 %s 处/千字｜体裁 %s｜学术质量体检 Q %s（%s）｜命中 %d 项" % (
        sc["index"], sc["grade"], sc["ai_density"], sc["genre_label"], sc["q"], sc["q_grade"], len(findings)))
    if lang == "en":
        print("语言：英文稿模式｜指数按中文语料校准，请只看「改写前后的相对下降」，不要套用中文的 20/40/60 分级阈值")
    if is_review:
        print("纯综述专项：已启用（%s）｜三大病灶+四步改写法见报告「综述专项诊断」节" % rev_reason)
    print("学术质量体检：系统性/严谨性+三大问题见报告「学术质量体检 Q」节（不计入 AI 味指数）")


if __name__ == "__main__":
    main()
