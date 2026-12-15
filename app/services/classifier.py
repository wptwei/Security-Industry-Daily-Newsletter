"""事件领域分类：规则关键词打分。"""
from __future__ import annotations

import re
from typing import Dict

from app.models.event import CATEGORIES, SecurityEvent
from app.services.sector import is_industry_source

# 每个领域一组关键词（英文 + 中文，均转小写匹配）
CATEGORY_KEYWORDS: Dict[str, tuple] = {
    "cyber": (
        "cyber", "malware", "ransomware", "breach", "vulnerability", "cve",
        "hack", "phishing", "ddos", "botnet", "zero-day", "漏洞", "勒索软件",
        "数据泄露", "黑客", "网络攻击", "钓鱼",
    ),
    "disaster": (
        "earthquake", "flood", "typhoon", "hurricane", "landslide", "tsunami",
        "wildfire", "volcano", "drought", "cyclone", "地震", "洪水", "台风",
        "飓风", "山体滑坡", "海啸", "野火", "火山", "干旱",
    ),
    "health": (
        "epidemic", "outbreak", "pandemic", "virus", "mpox", "cholera",
        "dengue", "measles", "marburg", "疫情", "病毒", "爆发", "霍乱",
        "登革热", "麻疹", "公共卫生",
    ),
    "terror": (
        "terror", "bombing", "extremist", "suicide bomb", "jihad", "militant attack",
        "恐袭", "恐怖袭击", "爆炸案", "自杀式", "极端分子",
    ),
    "unrest": (
        "protest", "riot", "coup", "unrest", "demonstration",
        "civil disobedience", "骚乱", "罢工", "政变", "抗议", "示威", "暴乱",
    ),
    "personnel": (
        "kidnap", "abduction", "hostage", "robbery", "assault", "evacuation",
        "travel advisory", "consular", "expatriate", "绑架", "劫持", "人质",
        "抢劫", "撤离", "领事提醒", "安全提醒", "海外",
    ),
    "compliance": (
        "sanction", "export control", "tariff", "regulation", "compliance",
        "embargo", "trade restriction", "entity list", "制裁", "出口管制",
        "关税", "监管", "合规", "贸易限制", "实体清单",
    ),
    "geopolitical": (
        "war", "conflict", "missile", "military", "invasion", "border clash",
        "ceasefire", "airstrike", "troops", "artillery", "战争", "冲突",
        "导弹", "军事", "入侵", "边境", "停火", "空袭", "军队", "炮击",
    ),
}

# 匹配优先级：得分相同时靠前优先（越具体越靠前）
PRIORITY = ["cyber", "disaster", "health", "terror", "unrest", "personnel", "compliance", "geopolitical"]

# 来源已明确指定领域，分类时不再覆盖
AUTHORITATIVE_SOURCES = {"usgs", "cisa", "nvd", "mfa"}

# 行业日报聚焦：只保留安防行业/人身资产安全类情报。
# 排除：
#   cyber（网络安全）、compliance（合规监管）、health（公共卫生）；
#   disaster（自然灾害：地震/洪水/台风等）；
#   terror（恐怖袭击/爆炸/枪击等暴力事件——管理层不需要事件通报，只要行业动态）；
#   geopolitical（地缘冲突）、unrest（骚乱/抗议）。
PHYSICAL_SECURITY_CATEGORIES = {
    "personnel",
}

# 暴力事件关键词：袭击/枪击/爆炸/绑架/伤亡等一律不进入行业日报
# 英文按词边界匹配（避免 deadbolt / deadline 这类产品词误伤）
VIOLENCE_TERMS_EN = (
    "attack", "assault", "bomb", "bombing", "explosion", "shooting", "gunfire",
    "gunmen", "stabbed", "stabbing", "kidnap", "abduction", "hostage", "massacre",
    "killed", "dead", "deaths", "injured", "wounded", "casualties", "terror",
    "terrorist",
)
VIOLENCE_TERMS_CN = (
    "袭击", "爆炸", "枪击", "绑架", "劫持", "人质", "遇难", "死亡", "受伤",
    "恐袭", "恐怖袭击", "伤亡", "交火", "空袭",
)
_VIOLENCE_RE = re.compile(
    r"(?<![a-z])(" + "|".join(re.escape(t) for t in VIOLENCE_TERMS_EN) + r")(?:s|es|ed|ing)?(?![a-z])"
)


# 自然灾害关键词：灾害通报/预警不进行业日报（行业媒体的灾害主题文章同样排除）
DISASTER_TERMS_EN = (
    "earthquake", "flood", "typhoon", "hurricane", "landslide", "tsunami",
    "wildfire", "volcano", "drought", "cyclone",
)
DISASTER_TERMS_CN = (
    "地震", "洪水", "台风", "飓风", "山体滑坡", "泥石流", "海啸", "野火",
    "火山", "干旱", "自然灾害", "寒潮", "暴雨", "汛期", "凌汛", "火险等级",
)
_DISASTER_RE = re.compile(
    r"(?<![a-z])(" + "|".join(re.escape(t) for t in DISASTER_TERMS_EN) + r")(?:s|es)?(?![a-z])"
)


def _has_disaster(text: str) -> bool:
    if any(term in text for term in DISASTER_TERMS_CN):
        return True
    return bool(_DISASTER_RE.search(text))


def _has_violence(text: str) -> bool:
    if any(term in text for term in VIOLENCE_TERMS_CN):
        return True
    return bool(_VIOLENCE_RE.search(text))


# 规则只读取采集时的标题和导语，不让生成后的摘要反过来证明相关性。
def _terms(*terms: str) -> re.Pattern:
    """英文短语按词界匹配，兼容复数、常见动词变化与连字符。"""
    patterns = []
    for term in terms:
        term = term.strip()
        if not term:
            continue
        pattern = re.escape(term).replace(r"\ ", r"[\s-]+")
        if term.isascii():
            pattern = rf"(?<![a-z0-9]){pattern}(?:s|es|ed|ing)?(?![a-z0-9])"
        patterns.append(pattern)
    return re.compile("|".join(patterns) or r"(?!)", re.I)


# 单独出现的 camera、video、monitoring、报警、监控等不能说明报道主体。
_SUBJECT = _terms(
    "physical security", "electronic security", "security system", "security integrator",
    "video surveillance", "video management", "video analytics", "video security", "ai surveillance",
    "security camera", "surveillance camera", "surveillance system", "ip camera", "body camera", "body worn camera",
    "cctv", "vms", "nvr", "anpr", "license plate recognition", "facial recognition",
    "access control", "door controller", "door station", "intercom", "smart lock", "biometric access",
    "door lock", "magnetic lock", "turnstile", "visitor management", "mobile credential",
    "alarm system", "alarm monitoring", "intrusion detection", "fire detection", "fire alarm",
    "perimeter security", "perimeter protection", "hostile vehicle mitigation",
    "security screening", "security robot", "security drone", "security guard", "loss prevention",
    "patrol robot", "patrol drone", "alarm signalling", "retail crime intelligence platform",
    "安防", "安保服务", "实体防护", "物防技防", "视频监控", "监控摄像", "视频分析",
    "视频管理系统", "人脸识别", "车牌识别", "门禁", "智能锁", "智能门锁", "楼宇对讲",
    "访客管理", "周界", "入侵探测", "入侵检测", "报警系统", "防盗报警", "消防报警",
    "安检设备", "巡逻机器人", "安保机器人", "巡逻无人机", "監視器", "監控系統", "門禁", "電子鎖",
    "人臉辨識", "人臉識別", "視頻監控", "報警系統", "câmeras de monitoramento", "cftv",
)
# 企业名只搭配明确的经营动作使用，避免把股价、持仓和同名企业当作行业新闻。
_VENDOR = _terms(
    "hikvision", "dahua", "uniview", "axis communications", "hanwha vision",
    "genetec", "milestone systems", "avigilon", "assa abloy", "dormakaba",
    "allegion", "motorola solutions", "海康威视", "大华股份", "宇视科技", "天地伟业",
    "熵基科技", "捷顺科技", "海康威視", "大華股份",
)
_BUSINESS = _terms(
    "acquire", "acquired", "acquisition", "merger", "funding", "investment",
    "revenue", "earnings", "partnership", "distribution agreement", "joint venture",
    "收购", "并购", "融资", "分拆", "财报", "业绩", "营收", "合资", "战略合作", "營收", "併購",
)
_VENDOR_PRODUCT = _terms("camera", "recorder", "doorbell", "摄像机", "摄像头", "录像机", "可视门铃")
_ACTION = _terms(
    "launch", "release", "released", "unveil", "introduce", "introduced", "debut",
    "deploy", "deployment", "install", "installation", "upgrade", "upgraded", "rollout",
    "roll out", "rolled out", "expand", "expansion", "contract", "tender", "procurement",
    "integrate", "integrated", "integration", "unifies", "partner", "collaboration", "selected",
    "standard", "regulation", "policy", "mandate", "certification", "ban",
    "market", "forecast", "prediction", "survey", "report", "adoption", "spending",
    "发布", "推出", "首发", "新品", "亮相", "落地", "部署", "安装", "升级", "扩容", "改造",
    "采购", "中标", "招标", "签约", "投用", "上线", "集成", "接入", "合作", "携手", "方案",
    "标准", "政策", "新规", "认证", "市场", "调研", "报告", "趋势", "复盘", "增长",
    "發表", "升級", "採購", "標準", "認證", "市場", "趨勢", "成長",
    "conectada", "lança", "implantação", "instalação",
)
_EXPO = _terms(
    "isc west", "isc east", "gsx", "ifsec", "intersec", "cpse", "security expo",
    "安博会", "安防展", "安防峰会", "安防大会", "安防展覽",
)
_ANALYSIS = _terms(
    "trend", "planning", "strategy", "readiness", "blueprint", "outlook", "case study",
    "summit", "conference", "exhibition", "展会", "峰会", "研讨会", "研討會", "案例", "展望",
)
# 泛词须有明确的行业上下文，尤其不能让默认 FILTER_POSITIVE 中的泛词单独放行。
_BROAD = {"surveillance", "perimeter", "critical infrastructure", "camera", "video", "监控", "报警"}
_VERTICAL_SUBJECT = _terms("screening", "surveillance", "biometric", "intrusion", "安检", "生物识别")
_DIGITAL = _terms(
    "claude", "openai", "chatgpt", "llm应用", "评估门禁", "质量门禁", "门禁框架", "代码发布",
    "上线门禁", "软件发布", "发布流水线", "发布门禁策略", "发布门禁检查", "发布门禁机制",
    "ci/cd", "kubernetes", "国家风险指数", "全球风险指数", "network security",
    "ai agent", "agent identity", "runtime access control", "role based access control",
    "network access control", "database access", "access control list", "cloud access control",
    "api key", "phishing", "data breach", "cyber", "cybersecurity", "网络安全", "数据泄露",
)
_OFFTOPIC = _terms(
    "資安防", "食安防", "道路安防", "公路安防", "安防手套", "劳保用品", "安防概念",
    "恒辉安防", "恒輝安防", "安防用品产业带", "安防用品產業帶", "hidden camera",
    "股市必读", "主力资金", "股东人数", "股東總人數", "涨停", "重仓股", "担保", "投诉公示",
    "采购参考", "厂家推荐", "选购", "值得买", "怎么选", "避坑", "测评", "超话",
    "discount", "sale price", "black friday", "coupon", "buying guide", "review",
    "降价", "折扣", "优惠", "促销", "大减价", "监控拍到", "摄像头拍到", "监控曝光",
    "监控画面显示", "burglary", "charged with", "caught on camera", "captured on camera",
    "caught on security camera", "captured by security camera", "seen on cctv", "camera caught",
    "footage shows", "surveillance video shows", "camera captures", "camera catches",
    "police report", "police seek", "police ask", "stolen", "security camera deal",
    # 纯信贷/再融资类公司财务新闻，不属于安防行业动态
    "refinancing", "credit facility", "credit line", "信贷", "再融资", "再融資", "发债", "債券融資",
)
_NEGATIVE = (
    "cyber security", "cybersecurity", "vulnerability", "exploit", "malware",
    "ransomware", "cve", "zero-day", "phishing", "漏洞", "病毒", "渗透",
    "网络攻击", "勒索软件", "黑客", "網路安全", "駭客", "網路攻擊", "勒索軟體",
    "資料外洩", "網路釣魚", "惡意程式",
)


def is_editorial_noise(event: SecurityEvent) -> bool:
    title = event.original_title
    return ("csdn" in f"{event.source} {event.origin}".lower()
            or bool(_DIGITAL.search(title) or _OFFTOPIC.search(title) or re.search(r"%\s*off\b", title, re.I)))


def has_industry_action(text: str) -> bool:
    return bool(_ACTION.search(text) or _BUSINESS.search(text))


def industry_lead(event: SecurityEvent) -> str:
    """聚合摘要常为「重复标题 + 媒体名」，媒体名不能充当正文证据。"""
    if not is_industry_source(event):
        return ""
    body = event.raw.removeprefix(event.original_title).lstrip(". 。")
    if event.origin:
        body = body.removesuffix(event.origin).rstrip()
    return body.removeprefix(event.original_title)[:650]


class Classifier:
    def __init__(self, extra_positive: tuple = (), extra_negative: tuple = ()) -> None:
        self.extra_subject = _terms(*(kw for kw in extra_positive if kw.strip().lower() not in _BROAD))
        self.negative_keywords = _NEGATIVE + tuple(kw.lower() for kw in extra_negative if kw)

    def _industry_topic(self, event: SecurityEvent) -> bool:
        title = event.original_title.lower()
        if (is_editorial_noise(event) or _has_disaster(title) or _has_violence(title)
                or any(kw in title for kw in self.negative_keywords)):
            return False

        vertical = is_industry_source(event)
        if not vertical:
            text = event.raw.lower()
            if _has_violence(text) or any(kw in text for kw in self.negative_keywords):
                return False

        vendor = _VENDOR.search(title)
        if _EXPO.search(title) or (vendor and _BUSINESS.search(title)):
            return True
        subject = _SUBJECT.search(title) or self.extra_subject.search(title)
        if vendor:
            subject = subject or _VENDOR_PRODUCT.search(title)
        if subject and (has_industry_action(title) or _ANALYSIS.search(title)):
            return True
        if not vertical:
            return False
        if _VERTICAL_SUBJECT.search(title) and has_industry_action(title):
            return True

        # 垂直媒体的案例标题可能只写客户名。只看开头，避免文末厂商简介误命中。
        lead = industry_lead(event).lower()
        # 案例正文可描述被盗等业务背景，只有标题按社会新闻排除。
        if not lead or _DIGITAL.search(lead) or any(kw in lead for kw in self.negative_keywords):
            return False
        return bool((subject or _SUBJECT.search(lead) or self.extra_subject.search(lead))
                    and (has_industry_action(title) or has_industry_action(lead) or _ANALYSIS.search(lead)))

    def classify(self, event: SecurityEvent) -> str:
        if event.source in AUTHORITATIVE_SOURCES and event.category in CATEGORIES:
            return event.category
        # 标题明确的项目、标准、并购等不因背景词或 RSS 默认分类而丢失。
        if event.category in ("personnel", "geopolitical") and self._industry_topic(event):
            return "personnel"
        text = f"{event.title} {event.raw} {event.summary}".lower()
        scores: Dict[str, int] = {}
        for cat, keywords in CATEGORY_KEYWORDS.items():
            hit = sum(1 for kw in keywords if kw in text)
            if hit:
                scores[cat] = hit
        if not scores:
            return event.category if event.category in CATEGORIES else "geopolitical"
        return max(scores.items(), key=lambda kv: (kv[1], -PRIORITY.index(kv[0])))[0]

    def is_physical_security(self, event: SecurityEvent) -> bool:
        """领域标签仅用于粗分，入选还需要可辨认的物理安防行业主题。"""
        return event.category in PHYSICAL_SECURITY_CATEGORIES and self._industry_topic(event)
