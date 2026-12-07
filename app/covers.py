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
                       '脾胃', '运动', '长高', '特应性皮炎', '分泌性中耳炎', '外耳道炎', '食物不耐受',
                       '生长落后', '荨麻疹', '干性湿疹', '湿疹', '特皮', '中耳炎', '清嗓子', '声音嘶哑',
                       '频繁眨眼', '眨眼', '感冒', '气血', '走神', '拖拉', 'A娃', '身高', '过敏', '忌口',
                       '用药'), key=len, reverse=True)

NUMBERED_TITLE = re.compile(r'(\d{1,2})(?:[、．)）]|\.(?!\d))\s*(.+)')
COVER_PREFIX = re.compile(r'(武侯|南昌|南宁)科普(?:视频)?封面\s*[:：]\s*(.*)')
SPECIAL_REQUEST = re.compile(
    r'@|[{}\[\]<>]|https?://|制作|生成|封面|标[黄红蓝绿黑白]|替换|改成|改为|换成|加粗|字号|字体|'
    r'排版|换行|分行|居中|署名|上一|沿用|不要用|加上|去掉|保持原|顏色|颜色(?:改|换)|'
    r'^(?:请帮|帮我|麻烦|把标题|将标题)'
)


def signed_cover_items(text, templates):
    """Return an exact template plan, or None when the message needs interpretation."""
    lines = [line.strip() for line in text.replace('@素材处理', '').strip().splitlines()]
    if not lines:
        return None
    prefix = COVER_PREFIX.fullmatch(lines[0])
    if prefix:
        lines[0] = prefix[2]
    patterns = []
    for campus, options in templates.items():
        aliases = {options.hospital, *options.aliases}
        if campus in ('南昌', '南宁'):
            aliases = {alias for alias in aliases if campus in alias}
        doctors = options.doctors_for(campus)
        if not aliases or not doctors:
            continue
        hospitals = '|'.join(map(re.escape, sorted(aliases, key=len, reverse=True)))
        doctor_names = '|'.join(re.escape(d.name) for d in doctors)
        patterns.append((campus, re.compile(rf'((?:{hospitals})(?:名誉副院长|副院长|院长)?)\s*({doctor_names})$')))

    titles, positions, signatures = [], [], {}
    for i, line in enumerate(lines):
        if not line:
            continue
        matches = []
        for campus, pattern in patterns:
            sign = pattern.search(line)
            if sign and (sign.start() == 0 or line[sign.start()-1] in ' \t\u00a0　。！!？?；;，,'):
                matches.append((sign.start(), (campus, sign[1], sign[2])))
        if len(matches) > 1:
            return None
        if matches:
            start, signature = matches[0]
            line = line[:start].strip()
        if line:
            titles.append(line)
            positions.append(i)
        if matches:
            if not titles or len(titles)-1 in signatures:
                return None
            signatures[len(titles)-1] = signature

    if not 1 <= len(titles) <= 20 or set(signatures) not in ({len(titles)-1}, set(range(len(titles)))):
        return None
    if len(set(signatures.values())) != 1:
        return None
    template, affiliation, doctor = next(iter(signatures.values()))
    if prefix and prefix[1] != template:
        return None
    numbered = [NUMBERED_TITLE.fullmatch(line) for line in titles]
    if any(numbered):
        if not all(match and int(match[1]) == i for i, match in enumerate(numbered, 1)):
            return None
        titles = [match[2] for match in numbered]
    elif any(all(lines[left+1:right]) for left, right in zip(positions, positions[1:])):
        return None

    items = []
    for line in titles:
        line = re.sub(r'^标题\s*[:：]\s*', '', line).strip()
        if not line or len(line) > 80 or SPECIAL_REQUEST.search(line):
            return None
        title = display_title(line)
        budget = int(len(''.join(title.split())) * .45)
        emphasis = next((word for word in COVER_TOPICS if word in title and len(word) <= budget), None)
        if not emphasis:
            return None
        items.append(dict(template=template, title=line, doctor=doctor, affiliation=affiliation, emphasis=[emphasis]))
    return items
