from __future__ import annotations

import math
import re
from .models import Mapping, TextField, Rect
from .photocraft import PhotoCraft, flatten
from .covers import NUMBER_TOKEN, display_title


class LayoutError(ValueError):
    def __init__(self, message, *, diagnostics=None):
        super().__init__(message)
        self.diagnostics = diagnostics




def compact(text: str) -> str:
    return re.sub(r"\s+", "", text)






def validate_mapping(mapping: Mapping, document: dict):
    layers = {item["id"]: item for item in flatten(document["layers"])}
    width, height = document["width"], document["height"]
    for field in mapping.texts + mapping.photos:
        rect = field.rect
        if rect.x + rect.width > width + 1 or rect.y + rect.height > height + 1:
            raise ValueError(f"{field.label} 的区域超出画布。")
    for field in mapping.texts + mapping.fixed_texts:
        layer = layers.get(field.layer_id)
        if not layer or layer["kind"] != "Type":
            raise ValueError(f"图层 {field.layer_id} 不是可编辑文字图层。")
    hidden = set(mapping.hide_layer_ids)
    for photo in mapping.photos:
        anchor = layers.get(photo.anchor_layer_id)
        if not anchor or anchor["kind"] not in ("Shape", "Pixel", "Smart Object", "Fill"):
            raise ValueError(f"{photo.label} 需要可见的照片区域锚点图层。")
        if not anchor.get("visible", True):
            raise ValueError(f"{photo.label} 的锚点图层不可见。")
        hidden.update(photo.hide_layer_ids)
        ids = set(photo.annotation_layer_ids)
        if photo.annotation_line_id:
            ids.add(photo.annotation_line_id)
        if any(i not in layers for i in ids):
            raise ValueError("标注图层不存在。")
    if any(i not in layers for i in hidden):
        raise ValueError("待隐藏图层不存在。")
    protected = {f.layer_id for f in mapping.texts + mapping.fixed_texts} | {p.anchor_layer_id for p in mapping.photos}
    if hidden & protected:
        raise ValueError("不能隐藏文字字段或照片区域锚点。")
    if mapping.height_comparison and any(i not in layers for i in mapping.height_comparison.review_hide_layer_ids):
        raise ValueError("身高核验的临时遮挡图层不存在")
    if mapping.video_cover:
        cover = mapping.video_cover
        group = layers.get(cover.doctor_group_id)
        if not group or group['kind'] != 'Group':
            raise ValueError('科普封面的医生分组不存在。')
        descendants = {l['id']: l for l in flatten(group.get('children', []))}
        for doctor in cover.doctors:
            layer = descendants.get(doctor.layer_id)
            if not layer or layer['kind'] not in ('Pixel', 'Smart Object'):
                raise ValueError(f'{doctor.name} 的照片不在配置的医生分组中。')
            if doctor.campus and layer.get('name') != doctor.layer_name:
                raise ValueError(f'{doctor.layer_name} 的照片图层与模板映射不符。')
        if ({cover.doctor_group_id} | {d.layer_id for d in cover.doctors}) & hidden:
            raise ValueError('医生图层不能同时配置为永久隐藏。')
    return layers


def comparison_transforms(items, baseline_inset=24, subject_height_ratio=.8):
    """Enlarge as far as complete child/doctor bounds and annotations permit."""
    if len(items) != 2:
        raise LayoutError("身高对比需要两张照片。")
    if not .5 <= subject_height_ratio <= .9:
        raise LayoutError("人物占比须介于照片区域高度的50%～90%。")
    margin = 12
    prepared, lower_baselines, upper_baselines = [], [], []
    limits = []
    for side, item in enumerate(items):
        span = item['feet_y'] - item['head_y']
        if not 0 <= item['head_y'] < item['feet_y'] <= item['height'] or span < item['height']*.15:
            gap = max(item['height']*.15-span, -item['head_y'], item['feet_y']-item['height'])
            raise LayoutError('无法可靠定位完整孩子的头顶和脚底，请检查照片裁切',
                              diagnostics=dict(code='PERSON_ANCHORS',side=side,gap_px=round(gap,1)))
        if not 20 <= item['height_cm'] <= 250:
            raise LayoutError('身高数字不在有效范围', diagnostics=dict(code='HEIGHT_VALUE',side=side))
        ratio = item['height_cm'] / span
        rect = item['rect']
        left,top,right,bottom = item.get('protected_bounds', [0,0,item['width'],item['height']])
        if not 0 <= left < right <= item['width'] or not 0 <= top < bottom <= item['height']:
            raise LayoutError('医生和孩子的完整人物范围无效', diagnostics=dict(code='PEOPLE_BOUNDS',side=side))
        left,top = min(left,item['head_x']), min(top,item['head_y'])
        right,bottom = max(right,item['head_x']), max(bottom,item['feet_y'])
        annotation = item.get('annotation_margins', {'left':0,'right':0,'top':80})
        # Include both people and the child's label in the permitted X interval.
        lower_x = [(rect.x+margin,left),(rect.x+annotation['left'],item['head_x'])]
        upper_x = [(rect.x+rect.width-margin,right),(rect.x+rect.width-annotation['right'],item['head_x'])]
        for lower,left_point in lower_x:
            for upper,right_point in upper_x:
                if upper < lower:
                    raise LayoutError('照片区域无法容纳完整人物与头顶标注',
                                      diagnostics=dict(code='HORIZONTAL_PROTECTION',side=side,gap_px=round(lower-upper,1)))
                if right_point > left_point:
                    limits.append((upper-lower)/(right_point-left_point)/ratio)
        lower_baselines.extend([(rect.y+margin, (item['feet_y']-top)*ratio, side),
                                (rect.y+annotation['top'], span*ratio, side)])
        upper_baselines.append((rect.y+rect.height-item.get('bottom_margin',margin), (bottom-item['feet_y'])*ratio, side))
        prepared.append((item,ratio,[left,top,right,bottom],lower_x,upper_x))
    # One baseline must leave room for every doctor's head and feet on both sides.
    for top,head_distance,head_side in lower_baselines:
        for bottom,foot_distance,foot_side in upper_baselines:
            if bottom <= top:
                raise LayoutError('头部标注与共同鞋底基线的纵向空间不足', diagnostics=dict(
                    code='VERTICAL_PROTECTION',side=head_side,other_side=foot_side,gap_px=round(top-bottom,1)))
            if head_distance+foot_distance > 0:
                limits.append((bottom-top)/(head_distance+foot_distance))
    desired = min(i['rect'].height*subject_height_ratio/i['height_cm'] for i in items)
    pixels_per_cm = min(desired, *limits)
    if pixels_per_cm <= 0:
        raise LayoutError('照片区域无法完整保留人物。')
    baseline_min = max(top+distance*pixels_per_cm for top,distance,_ in lower_baselines)
    baseline_max = min(bottom-distance*pixels_per_cm for bottom,distance,_ in upper_baselines)
    preferred_baseline = min(i['rect'].y+i['rect'].height for i in items)-baseline_inset
    baseline = max(baseline_min,min(preferred_baseline,baseline_max))
    transforms = []
    for item,ratio,bounds,lower_x,upper_x in prepared:
        scale = pixels_per_cm*ratio
        rect = item['rect']
        old_head_x = item['matrix'][0]*item['head_x'] + item['matrix'][4]
        x = (rect.x+rect.width/2-item['center_x']*scale if 'center_x' in item
             else old_head_x-item['head_x']*scale)
        x = max(max(edge-point*scale for edge,point in lower_x),
                min(x,min(edge-point*scale for edge,point in upper_x)))
        y = baseline-item['feet_y']*scale
        transforms.append({'matrix':[scale,0,0,scale,x,y],
                           'head_x':item['head_x']*scale+x,'head_y':baseline-pixels_per_cm*item['height_cm'],
                           'feet_y':baseline,'height_cm':item['height_cm'],
                           'protected_bounds_canvas':[bounds[0]*scale+x,bounds[1]*scale+y,bounds[2]*scale+x,bounds[3]*scale+y],
                           'subject_height_ratio':pixels_per_cm*item['height_cm']/rect.height})
    return {'pixels_per_cm':pixels_per_cm,'baseline_y':baseline,'target_subject_height_ratio':subject_height_ratio,'photos':transforms}


def fits(info: dict, rect: Rect, max_lines: int, *, positioned=True) -> bool:
    bounds = info.get("bounds")
    if not bounds or len(bounds) != 4:
        return False
    x0, y0, x1, y1 = bounds
    if not all(math.isfinite(v) for v in bounds):
        return False
    lines = info.get("lines", [])
    # Layout engines can return only the visible lines of a paragraph: check that
    # the last laid-out character covers the complete text as well as geometry.
    laid_out = max((line.get("end", 0) for line in lines), default=0)
    complete = laid_out >= len(info.get("text", "").rstrip("\n\r"))
    if not complete or len(lines) > max_lines:
        return False
    if not positioned:
        return x1-x0 <= rect.width + 2 and y1-y0 <= rect.height + 2
    return x0 >= rect.x - 2 and y0 >= rect.y - 2 and x1 <= rect.x + rect.width + 2 and y1 <= rect.y + rect.height + 2


def fit_text(engine: PhotoCraft, field: TextField, text: str, *, edited=None, positioned=True) -> dict:
    if edited is None:
        original = engine.command("type.info", layer=field.layer_id)
        if field.align:
            engine.command('type.setStyle', layer=field.layer_id, align=field.align)
        engine.command("type.edit", layer=field.layer_id, text=text)
        if field.font:
            engine.command("type.setStyle", layer=field.layer_id, font=field.font)
        info = engine.command("type.info", layer=field.layer_id)
    else:
        original = info = edited
    original_size = max((run["style"]["size_pt"] for run in original.get("runs", [])), default=field.max_size)
    size = min(field.max_size, max(field.min_size, original_size)) if edited is None else original_size
    runs = info.get("runs", [])
    # Scale every run proportionately, preserving mixed-size text, colors, and weights.
    relative = [(run["start"], run["end"], run["style"]["size_pt"] / max(original_size, .1)) for run in runs]
    def apply_size(new_size):
        for start, end, factor in relative:
            engine.command("type.setStyle", layer=field.layer_id, range=[start, end], size=max(.1, new_size * factor))
        return engine.command("type.info", layer=field.layer_id)
    if abs(size - original_size) > .001:
        info = apply_size(size)
    for _ in range(18):
        if fits(info, field.rect, field.max_lines, positioned=positioned):
            return {"field": field.key, "text": text, "size": round(size, 3), "bounds": info["bounds"], "fits": True}
        if size <= field.min_size + .001:
            break
        bounds = info.get("bounds") or [0, 0, 1, 1]
        ratio = min(field.rect.width / max(bounds[2] - bounds[0], 1), field.rect.height / max(bounds[3] - bounds[1], 1), .9)
        size = max(field.min_size, size * max(.3, ratio * .97))
        info = apply_size(size)
    raise LayoutError(f"「{field.label}」完整文案在最小字号 {field.min_size:g} 下仍放不下。请调整模板区域或明确修改文案；系统没有删减内容。")




def wrap_cover_title(text: str) -> str:
    """Preserve every character; prefer punctuation and clause boundaries."""
    if '\n' in text.strip():
        return text.strip()
    if len(text) <= 10:
        return text
    cuts = [m.end() for m in re.finditer(r'[，,；;。！？!?]', text) if m.end() < len(text)]
    cuts += [m.start() for m in re.finditer(r'也不是|不是|是提前|关注|养得', text) if 4 <= m.start() < len(text)-3]
    numbers = [match.span() for match in NUMBER_TOKEN.finditer(text)]
    cuts = sorted({cut for cut in cuts if not any(left < cut < right for left, right in numbers)})
    if cuts:
        parts, start = [], 0
        for cut in cuts:
            if cut-start >= 4:
                parts.append(text[start:cut])
                start = cut
        parts.append(text[start:])
        if 2 <= len(parts) <= 3 and min(map(len, parts)) >= 3:
            return '\n'.join(parts)
    midpoint = len(text) // 2
    for left, right in numbers:
        if left < midpoint < right:
            boundaries = [i for i in (left, right) if 0 < i < len(text)]
            if not boundaries:
                return text
            midpoint = min(boundaries, key=lambda i: abs(midpoint - i))
            break
    return text[:midpoint] + '\n' + text[midpoint:]


def emphasis_ranges(text: str, emphasis: list[str]) -> list[list[int]]:
    indices=[i for i,c in enumerate(text) if not c.isspace()]
    plain=''.join(text[i] for i in indices)
    ranges=[]
    for phrase in emphasis:
        phrase=compact(display_title(phrase))
        start=plain.find(phrase) if phrase else -1
        if start < 0:
            raise LayoutError('黄色强调词必须来自当前标题。')
        ranges.append([indices[start],indices[start+len(phrase)-1]+1])
    yellow={i for start,end in ranges for i in range(start,end) if not text[i].isspace()}
    if not yellow or len(yellow)>max(1,int(len(plain)*.45)):
        raise LayoutError('黄色仅用于短语强调，不能超过标题文字的 45%。')
    return ranges


def normalize_cover_emphasis(text: str, emphasis: list[str]) -> list[str]:
    """Keep complete source phrases within the yellow budget; otherwise use white."""
    plain=compact(display_title(text))
    limit=max(1,int(len(plain)*.45))
    selected, yellow=[],set()
    for phrase in emphasis:
        phrase=compact(display_title(phrase))
        start=plain.find(phrase) if phrase else -1
        if start < 0:
            raise LayoutError('黄色强调词必须来自当前标题。')
        span=set(range(start,start+len(phrase)))
        if phrase not in selected and len(yellow | span)<=limit:
            selected.append(phrase)
            yellow.update(span)
    return selected


def fit_cover_title(engine: PhotoCraft, field: TextField, text: str, emphasis: list[str]) -> dict:
    # Choose clause boundaries before removing display punctuation.
    text = wrap_cover_title(text)
    text = display_title(text)
    ranges=emphasis_ranges(text,emphasis) if emphasis else []
    # Automatic leading follows shrunk text, avoiding gaps left by old fixed leading.
    engine.command('type.setStyle', layer=field.layer_id, leading='auto', autoLeading=125, align='center')
    result = fit_text(engine, field, text)
    # Whole-text replacement in PhotoCraft resets run colors; restore them last.
    engine.command('type.setStyle', layer=field.layer_id, color='#ffffff')
    for span in ranges:
        engine.command('type.setStyle', layer=field.layer_id, range=span, color='#ffe87b')
    return {**result, 'text': text, 'emphasis':emphasis}
