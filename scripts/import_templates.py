"""Import local PSDs and validate their text and photo bindings."""
import argparse
import hashlib
import json
import re
import shutil
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import Settings, write_json
from app.layout import validate_mapping
from app.models import HEIGHT_SUBJECT_NOTE, Mapping
from app.photocraft import PhotoCraft, flatten
from app.psd_metadata import attach_native_ids
from app.templates import SOURCE_TEMPLATE_IDS, inspect_template
from app.previews import template_previews

PLUGIN_CONFIG = Path.home() / 'AppData/Roaming/Adobe/UXP/PluginsStorage/PHSP/27/External/com.local.heightcasefiller.v2/PluginData/height-case-templates.json'
QINGYANG_STEM = '青羊-身高对比'
HEIGHTS = {
    '身高武侯模板': ('wuhou-height-case','武侯 · 身高对比',17,32,[18],[33],20,36,[21,25,37,41],[]),
    '身高高新模板': ('gaoxin-height-case','高新 · 身高对比',15,36,list(range(16,27)),list(range(37,46)),27,47,[28,29,48,49],[80]),
    '西安身高模板': ('xian-height-comparison','西安 · 身高对比',10,24,list(range(11,17)),list(range(25,31)),38,40,[17,18,31,32],[73]),
    '郑州身高案例模板': ('zhengzhou-height-comparison','郑州 · 身高对比',9,22,list(range(10,15)),list(range(23,28)),35,36,[15,16,28,29],[71,66]),
}
COVERS = {
    # Saved Photoshop layer IDs remain stable when doctors are added/reordered.
    '武侯-科普封面': ('武侯 · 科普视频封面','西南儿童医院',['西南儿童医院','西南儿童','武侯','武侯医院'],37292,37313,37318,37317),
    '南昌科普视频封面': ('南昌 / 南宁 · 科普视频封面','心智高儿童专科',[
        '心智高儿童专科','心智高','南昌','南昌心智高','心智高南昌','南昌 心智高','心智高 南昌',
        '南宁','南宁心智高','心智高南宁','南宁 心智高','心智高 南宁',
    ],36,44,52,50),
}


def box(x,y,w,h):
    return dict(x=x,y=y,width=w,height=h)


def field(key,label,description,layer,info,rect,format_template=None,max_lines=1):
    size = max(r['style']['size_pt'] for r in info['runs'])
    align=None
    if info.get('orientation')=='Horizontal' and info.get('shape')=='Point':
        x0,_,x1,_=info['bounds']
        anchor=info['transform'][4]
        align=min([('left',x0),('center',(x0+x1)/2),('right',x1)],key=lambda p:abs(p[1]-anchor))[0]
    return dict(key=key,label=label,description=description,layer_id=layer['id'],rect=rect,
                min_size=max(.1,size*.6),max_size=size,max_lines=max_lines,
                format_template=format_template,align=align,required=True)


def height_mapping(stem,document,types,plugin):
    config = HEIGHTS[stem]
    preset_id,name,before,after,before_hide,after_hide,before_line,after_line,review_hide,hidden = config
    preset = next(t for t in plugin['templates'] if t['id'] == preset_id)
    layers = {l['id']: l for l in flatten(document['layers'])}
    native = {l['native_id']: l for l in layers.values()}
    texts, audit = [], []
    for binding in preset['bindings']:
        layer = native.get(binding['layerId'])
        if not layer or layer['kind'] != 'Type':
            raise ValueError(f"{name} 的原插件绑定不存在：{binding['layerId']} {binding['layerName']}")
        fmt, info = binding['formatTemplate'], types[str(layer['id'])]
        x0,y0,x1,y1 = info['bounds']
        rect = box(max(0,x0-12),max(0,y0-12),min(document['width']-max(0,x0-12),x1-x0+90),y1-y0+35)
        if '{mainTitle}' in fmt:
            key,label='headline','主标题'
            rect=box(70,130,document['width']-140,180 if document['width']==1448 else 150)
        elif '{resultTitle}' in fmt:
            key,label='growth','生长变化'
            rect=box(330,340,870,135) if document['width']==1448 else box(320,285,730,110)
        elif '{name}' in fmt:
            key,label=('patient','姓名与年龄') if '{ageValue}' in fmt else ('name','姓名')
            if key=='patient': rect=box(450,518,750,85)
            elif fmt=='{name}':
                rect=box(x0-10,y0-12,220,y1-y0+40)
            else: rect=box(275,429,310,70)
        elif '{ageValue}' in fmt:
            key,label='age','年龄'
            rect=box(x0-10,y0-12,min(1230-x0,420),y1-y0+40) if document['width']==1448 else box(x0-10,y0-12,1130-x0,y1-y0+40)
        elif 'HeightValue}' in fmt:
            prefix='before' if '{beforeHeightValue}' in fmt else 'after'
            marker=y0 < document['height']*.6
            key,label=prefix+('_marker' if marker else '_height'),('管理前' if prefix=='before' else '管理后')+('头顶身高' if marker else '底部身高')
            if not marker:
                if document['width']==1448:
                    rect=box(345 if prefix=='before' else 1000,1880,310,98)
                else:
                    rect=box(120 if prefix=='before' else 680,1572,460,95)
        elif 'DateRaw}' in fmt:
            prefix='before' if '{beforeDateRaw}' in fmt else 'after'
            key,label=prefix+'_date',('管理前' if prefix=='before' else '管理后')+'日期'
            rect=box(140 if prefix=='before' else 800,1807,500,88) if document['width']==1448 else box(130 if prefix=='before' else 686,1506,440,75)
        else:
            raise ValueError('不支持的插件格式：'+fmt)
        description='沿用已保存的 PS 插件格式 '+fmt+'。变量取自原文，保留完整日期、精确数字和标签。'
        texts.append(field(key,label,description,layer,info,rect,fmt,binding.get('maxLines',1)))
        audit.append(dict(photoshop_layer_id=binding['layerId'],engine_layer_id=layer['id'],
                          saved_path=binding['layerPath'],current_name=layer['name'],format_template=fmt))
    photos=[]
    for prefix,anchor,old,line in [('before',before,before_hide,before_line),('after',after,after_hide,after_line)]:
        rect=box(*layers[anchor]['bounds'])
        marker=next(t['layer_id'] for t in texts if t['key']==prefix+'_marker')
        photos.append(dict(key=prefix,label='管理前' if prefix=='before' else '管理后',
            description='较早日期，放在左侧' if prefix=='before' else '较晚日期，放在右侧',
            anchor_layer_id=anchor,hide_layer_ids=old,rect=rect,fit='cover',clip_to_anchor=True,
            annotation_layer_ids=[marker,line],annotation_line_id=line,required=True))
    static_labels=[l.get('text',{}).get('text','') for l in layers.values() if l['kind']=='Type' and l['id'] not in {t['layer_id'] for t in texts} and l.get('text',{}).get('text','') and not l.get('text',{}).get('text','').startswith('*')]
    labels=[stem,stem.replace('身高','').replace('模板','').replace('案例',''),*static_labels,'姓名','初诊年龄','复诊年龄','年龄','测量身高']
    mapping=Mapping.model_validate(dict(version=5,texts=texts,photos=photos,hide_layer_ids=hidden,
        copy_labels=labels,notes=name+'。文字图层和格式精确沿用儿童身高案例填充 V2 保存的 Photoshop 图层 ID。保留医院标识、背景和底部说明。照片按共同鞋底基准、同一像素/厘米等比例缩放；横线贴合孩子真实头顶。 '+HEIGHT_SUBJECT_NOTE,
        height_comparison=dict(before_photo='before',after_photo='after',before_height_field='before_height',after_height_field='after_height',baseline_inset=24,review_hide_layer_ids=review_hide)))
    return name,mapping,dict(plugin_template_id=preset_id,bindings=audit)


def qingyang_growth_rect(document):
    mascot = next((l for l in flatten(document['layers']) if l.get('native_id') == 1733), None)
    right = mascot['bounds'][0] if mascot and mascot.get('bounds') else 0
    if not 171 < right <= document['width']:
        raise ValueError('青羊 IP 人物位置无法用于确定增长文案区域。')
    return box(171, 425, right - 171, 129)


def qingyang_mapping(document, types):
    name = '青羊 · 身高对比'
    native = {l['native_id']: l for l in flatten(document['layers'])}
    bindings = [
        ('headline', '主标题', 1603, '{mainTitle}', box(65, 185, 1318, 185)),
        ('growth', '生长变化', 1606, '{resultTitle}', qingyang_growth_rect(document)),
        ('patient', '姓名与年龄', 1712, '姓名：{name}     {ageLabel}：{ageValue}', box(422, 590, 775, 93)),
        ('before_date', '管理前日期', 1651, '{beforeDateRaw}', box(100, 1885, 590, 80)),
        ('after_date', '管理后日期', 1699, '{afterDateRaw}', box(758, 1885, 590, 80)),
        ('before_height', '管理前底部身高', 1653, '{beforeHeightValue}cm', box(378, 1960, 245, 80)),
        ('after_height', '管理后底部身高', 1701, '{afterHeightValue}cm', box(989, 1960, 280, 80)),
        ('before_marker', '管理前头顶身高', 1646, '{beforeHeightValue}cm', box(100, 730, 245, 80)),
        ('after_marker', '管理后头顶身高', 1694, '{afterHeightValue}cm', box(758, 730, 245, 80)),
    ]
    texts = []
    for key, label, layer_id, fmt, rect in bindings:
        layer = native[layer_id]
        binding = field(key, label, '取自原文，保留完整标签、日期及身高数值。',
                        layer, types[str(layer['id'])], rect, fmt)
        if key == 'before_height':
            binding['align'] = 'left'
        texts.append(binding)
    photos = []
    for key, label, anchor, marker, line, old in [
        ('before', '管理前', 1615, 1646, 1648, (1645, 1647)),
        ('after', '管理后', 1663, 1694, 1696, (1692, 1693)),
    ]:
        photos.append(dict(key=key, label=label, description=label + '原始照片',
                           anchor_layer_id=native[anchor]['id'], rect=box(*native[anchor]['bounds']),
                           hide_layer_ids=[native[i]['id'] for i in old], fit='cover', clip_to_anchor=True,
                           annotation_layer_ids=[native[marker]['id'], native[line]['id']],
                           annotation_line_id=native[line]['id'], required=True))
    mapping = Mapping.model_validate(dict(
        version=5, texts=texts, photos=photos,
        copy_labels=['青羊', QINGYANG_STEM, '姓名', '初诊年龄', '复诊年龄', '年龄'],
        notes=name + '。保留原版图层与标签，照片共用脚底基线和身高比例。' + HEIGHT_SUBJECT_NOTE,
        height_comparison=dict(before_photo='before', after_photo='after', before_height_field='before_height',
                               after_height_field='after_height', baseline_inset=78,
                               review_hide_layer_ids=[native[i]['id'] for i in (1650, 1654, 1698, 1702)])))
    audit = [dict(photoshop_layer_id=layer_id, engine_layer_id=native[layer_id]['id'], format_template=fmt)
             for _, _, layer_id, fmt, _ in bindings]
    return name, mapping, dict(bindings=audit)


def cover_mapping(stem,document,types):
    name,hospital,aliases,group,title,doctor,affiliation=COVERS[stem]
    layers={l['id']:l for l in flatten(document['layers'])}
    native={l['native_id']:l for l in layers.values()}
    try:
        group,title,doctor,affiliation=[native[i]['id'] for i in (group,title,doctor,affiliation)]
    except KeyError as error:
        raise ValueError(f'{name} 的原始绑定图层不存在：{error.args[0]}') from error
    texts=[field('title','封面标题','数值与小数点按原文照排，标题去除其他标点，按语义分为 2～3 行。白字为主，黄色只强调 1～2 个关键短语。',layers[title],types[str(title)],box(90,1490,900,285),max_lines=3),
           field('doctor','医生姓名','署名中的完整姓名，精确匹配内置照片。',layers[doctor],types[str(doctor)],box(210,704,106,270)),
           field('affiliation','医院或科室署名','完整医院或科室名称，保留原文，例如生长发育科门诊医生。',layers[affiliation],types[str(affiliation)],box(144,704,65,450))]
    doctors = []
    for layer in flatten(layers[group]['children']):
        if layer['kind'] not in ('Pixel', 'Smart Object'):
            continue
        match = re.fullmatch(r'(?:(南昌|南宁)｜)?([\u4e00-\u9fff]{2,5})', layer['name'])
        if match:
            doctors.append(dict(campus=match[1], name=match[2], layer_id=layer['id']))
    if stem == '南昌科普视频封面' and {d['campus'] for d in doctors} != {'南昌', '南宁'}:
        raise ValueError('心智高封面的医生照片图层需按「南昌｜姓名」或「南宁｜姓名」命名，并包含两个院区。')
    mapping=Mapping.model_validate(dict(version=5,texts=texts,photos=[],notes='根据完整署名选择已有医生图层，仅显示指定医生。每条标题单独生成封面，共用末尾署名时使用同一医生；保留模板医院标识、栏目图案和原有版式。封面标题保留原文数值符号，以白字为主，黄色仅用于关键词强调。',
        video_cover=dict(hospital=hospital,aliases=aliases,doctor_group_id=group,doctors=doctors)))
    return name,mapping,{}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--plugin-config',type=Path,default=PLUGIN_CONFIG)
    parser.add_argument('--covers-only',action='store_true')
    parser.add_argument('--template',choices=[*HEIGHTS,QINGYANG_STEM,*COVERS])
    args=parser.parse_args()
    needs_plugin = not args.covers_only and (not args.template or args.template in HEIGHTS)
    plugin = json.loads(args.plugin_config.read_text(encoding='utf-8')) if needs_plugin else None
    settings=Settings()
    plugin_hash=hashlib.sha256(args.plugin_config.read_bytes()).hexdigest() if needs_plugin else None
    for source in sorted((ROOT/'模板文件').glob('*.psd')):
        if source.stem not in HEIGHTS and source.stem not in COVERS and source.stem != QINGYANG_STEM: continue
        if args.template and source.stem != args.template: continue
        if args.covers_only and source.stem not in COVERS: continue
        inspected=ROOT/'output/template-onboarding'/source.stem
        source_hash=hashlib.sha256(source.read_bytes()).hexdigest()
        # Reuse only inspections of exactly the same PSD bytes.
        if not (inspected/'inspection.json').is_file() or not (inspected/'template.psd').is_file() or hashlib.sha256((inspected/'template.psd').read_bytes()).hexdigest()!=source_hash:
            inspected.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source,inspected/'template.psd')
            inspect_template(settings,inspected)
        document=json.loads((inspected/'inspection.json').read_text(encoding='utf-8'))
        attach_native_ids(source,document['layers'])
        with PhotoCraft(settings.values['engine_path'],inspected) as engine:
            opened=engine.call('doc_open',{'path':str(inspected/'template.psd')})
            types={str(l['id']):engine.command('type.info',layer=l['id']) for l in flatten(document['layers']) if l['kind']=='Type'}
        if source.stem == QINGYANG_STEM:
            name,mapping,audit=qingyang_mapping(document,types)
        elif source.stem in HEIGHTS:
            name,mapping,audit=height_mapping(source.stem,document,types,plugin)
        else:
            name,mapping,audit=cover_mapping(source.stem,document,types)
        validate_mapping(mapping,document)
        identifier=SOURCE_TEMPLATE_IDS[source.stem]
        folder=settings.root/'templates'/identifier
        existing=(folder/'mapping.json').is_file()
        if existing and mapping.height_comparison:
            previous_mapping=Mapping.model_validate_json((folder/'mapping.json').read_text(encoding='utf-8'))
            for photo in mapping.photos:
                previous=next((p for p in previous_mapping.photos if p.key==photo.key and p.rect==photo.rect),None)
                if previous: photo.verified_anchors=previous.verified_anchors
        folder.mkdir(exist_ok=True)
        if existing and Mapping.model_validate_json((folder/'mapping.json').read_text(encoding='utf-8'))==mapping and (folder/'source.json').is_file() and json.loads((folder/'source.json').read_text(encoding='utf-8')).get('sha256')==source_hash:
            print(json.dumps(dict(id=identifier,name=name,reused=True),ensure_ascii=False),flush=True)
            continue
        if existing:
            backup=folder/('previous-'+uuid.uuid4().hex[:8])
            backup.mkdir()
            for file in folder.iterdir():
                if file.is_file(): shutil.copyfile(file,backup/file.name)
        shutil.copyfile(source,folder/'template.psd')
        write_json(folder/'inspection.json',document)
        write_json(folder/'mapping.json',mapping.model_dump())
        write_json(folder/'source.json',dict(path=str(source),sha256=source_hash,imported=time.time(),
            plugin_config=str(args.plugin_config) if source.stem in HEIGHTS else None,
            plugin_config_sha256=plugin_hash if source.stem in HEIGHTS else None,**audit))
        with PhotoCraft(settings.values['engine_path'],folder) as engine:
            engine.call('doc_open',{'path':str(folder/'template.psd')})
            for layer in mapping.hide_layer_ids:
                engine.command('layer.setProps',layer=layer,visible=False)
            engine.call('doc_save',{'path':str(folder/'preview.png')})
        template_previews(folder)
        write_json(folder/'metadata.json',dict(id=identifier,name=name,updated=time.time(),width=document['width'],height=document['height'],warnings=opened.get('warnings',[])))
        print(json.dumps(dict(id=identifier,name=name,texts=len(mapping.texts),doctors=len(mapping.video_cover.doctors) if mapping.video_cover else 0,plugin_bindings=len(audit.get('bindings',[]))),ensure_ascii=False),flush=True)


if __name__=='__main__': main()
