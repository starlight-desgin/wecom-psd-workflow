"""Display copy and conservative parsing for fixed video-cover templates."""
import re
import unicodedata


# Numerical notation is part of the supplied copy, including decimals, dates,
# ranges and percentages. Only prose punctuation follows the headline rule.
NUMBER_TOKEN = re.compile(
    r'[-+−－＋]?[.．·]?\d+(?:[.．·点,/:：／–—~～－-]\d+)*[%％]?'
    r'(?:[ \t]*(?:[A-Za-zµμ]+|厘米|毫米|千克|公斤|毫克|毫升|岁|次|片|滴|克|米)'
    r'(?:[/／](?:[A-Za-zµμ]+|千克|小时|天|周|月|年))*)?'
)


def display_title(text: str) -> str:
    parts = []
    start = 0
    for number in NUMBER_TOKEN.finditer(text):
        parts.append(''.join(c for c in text[start:number.start()] if not unicodedata.category(c).startswith('P')))
        parts.append(number.group())
        start = number.end()
    parts.append(''.join(c for c in text[start:] if not unicodedata.category(c).startswith('P')))
    return ''.join(parts).strip()


# Only highlight a complete topic present verbatim in the supplied headline.
# Copy without a known topic goes through the existing editorial review route.
COVER_TOPICS = sorted(('性早熟信号', '过敏性鼻炎', '生长发育', '身高管理', '生长空间', '长高黄金期',
                       '青春期', '性早熟', '骨龄', '孤独症', '多动症', '注意力', '专注力', '学习困难',
                       '抽动症', '幼儿急疹', '马拉色菌', '快乐教育', '中药调理', '睡眠', '尿床',
                       '脾胃', '运动', '长高'), key=len, reverse=True)


def signed_cover_items(text, templates):
    """Return an exact template plan, or None when the message needs interpretation."""
    text = text.replace('@素材处理', '')
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not 2 <= len(lines) <= 21:
        return None
    signature = lines.pop()
    matches = []
    for campus, options in templates.items():
        aliases = sorted({options.hospital, *options.aliases}, key=len, reverse=True)
        hospitals = '|'.join(map(re.escape, aliases))
        doctor_names = '|'.join(re.escape(d.name) for d in options.doctors)
        sign = re.fullmatch(rf'((?:{hospitals})(?:名誉副院长|副院长|院长)?)\s*({doctor_names})', signature)
        if sign and (campus != '南昌' or '南昌' in sign[1]):
            matches.append((campus, sign[1], sign[2]))
    if len(matches) != 1:
        return None
    template, affiliation, doctor = matches[0]
    items = []
    for index, line in enumerate(lines, 1):
        numbered = re.fullmatch(r'(\d{1,2})[、．)）]\s*(.+)|(\d{1,2})\.\s+(.+)', line)
        if numbered:
            if int(numbered[1] or numbered[3]) != index:
                return None
            line = numbered[2] or numbered[4]
        elif len(lines) > 1:
            return None  # Multiple unnumbered lines may be a single split title.
        line = re.sub(r'^标题\s*[:：]\s*', '', line).strip()
        if (not line or len(line) > 80 or
                re.search(r'@|[{}\[\]<>]|https?://|制作|生成|封面|标[黄红蓝绿黑白]|替换|改成|改为|换成|加粗|字号|字体|排版|署名|上一|沿用|不要用|加上|去掉|保持原|^(?:请帮|帮我|麻烦|把标题|将标题)', line)):
            return None
        title = display_title(line)
        budget = int(len(''.join(title.split())) * .45)
        emphasis = next((word for word in COVER_TOPICS if word in title and len(word) <= budget), None)
        if not emphasis:
            return None
        items.append(dict(template=template, title=line, doctor=doctor, affiliation=affiliation, emphasis=[emphasis]))
    return items
