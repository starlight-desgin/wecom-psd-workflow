"""Original-photo privacy copies. Pixel edits are performed by PhotoCraft MCP.

Pillow is used only for metadata, exposure measurement and alpha-mask validation.
Face locations, role evidence and foreground contours must come from visual review.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import shutil
import sys
import tempfile
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageChops, ImageOps

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import Settings
from app.photocraft import PhotoCraft
from scripts.case_workspace import case_workspace
from scripts.photo_brightness import MAX_GAMMA

ASSETS = ROOT / '本地素材' / '打码'
# The campus PNGs include solid-looking printed areas at alpha 252–253.
# Use the same minimum opacity for fitting and for reusing a foreground cover.
MIN_COVER_ALPHA = 250
CAMPUS = {'郑州':'郑州.png','青羊':'青羊.png','西安':'西安.png',
          '武侯':'武侯+高新.png','高新':'武侯+高新.png','通用':'打码通用.png'}

def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def metadata(path):
    with Image.open(path) as im:
        orientation = im.getexif().get(274, 1)
        size = im.size[::-1] if orientation in (5,6,7,8) else im.size
        return {'size':list(size),'encodedSize':list(im.size),'orientation':orientation}

def asset_for(campus):
    if campus not in CAMPUS:
        raise ValueError('请明确院区；无对应素材时不能擅自换用通用头像。')
    target = ASSETS / CAMPUS[campus]
    if not target.is_file():
        # Search only the user's existing material tree, never unrelated accounts.
        candidates = [p for p in ASSETS.parent.rglob(CAMPUS[campus])
                      if not any('备份' in q or 'backup' in q.lower() for q in p.parts)]
        if len(candidates) != 1:
            raise FileNotFoundError('未找到唯一的院区头像，请管理员检查素材目录。')
        target = candidates[0]
    with Image.open(target) as im:
        if im.mode != 'RGBA' or im.getchannel('A').getextrema() != (0,255):
            raise ValueError('院区头像必须具有透明背景与不透明的面部覆盖区。')
    return target

def polygon(value, size):
    if len(value) == 4 and all(isinstance(x,(float,int)) for x in value):
        l,t,r,b = value
        if l >= r or t >= b: raise ValueError('面部矩形无效')
        value = [[l,t],[r,t],[r,b],[l,b]]
    if not 3 <= len(value) <= 150: raise ValueError('轮廓须包含 3–150 个点')
    points = []
    for point in value:
        if len(point) != 2 or any(isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(x) for x in point):
            raise ValueError('轮廓坐标无效')
        x,y=point
        if not (0 <= x <= size[0] and 0 <= y <= size[1]): raise ValueError('轮廓越界')
        points.append((float(x),float(y)))
    area = abs(sum(points[i][0]*points[(i+1)%len(points)][1]-points[(i+1)%len(points)][0]*points[i][1] for i in range(len(points))))/2
    if area < 2: raise ValueError('轮廓面积过小')
    return points

def mask_for(points, size, margin=0):
    result=Image.new('L',size,0)
    ImageDraw.Draw(result).polygon(points,fill=255)
    if margin: result=result.filter(ImageFilter.MaxFilter(2*margin+1))
    return result

def opaque_projection(alpha, size, scale, tx, ty):
    # Analysis only. The actual sticker is transformed by PhotoCraft, not Pillow.
    return alpha.transform(size, Image.Transform.AFFINE,
        (1/scale,0,-tx/scale,0,1/scale,-ty/scale),Image.Resampling.BILINEAR)

def bounds_of(points):
    xs,ys=zip(*points)
    return min(xs),min(ys),max(xs),max(ys)

def protected_region(points, size, margin):
    l,t,r,b=bounds_of(points)
    left,top=max(0,math.floor(l)-margin),max(0,math.floor(t)-margin)
    right,bottom=min(size[0],math.ceil(r)+margin+1),min(size[1],math.ceil(b)+margin+1)
    mask=mask_for([(x-left,y-top) for x,y in points],(right-left,bottom-top),margin)
    return (left,top,right,bottom),mask

def fit_subject(subject, size, alpha, *, include_alpha=True):
    points=polygon(subject['face'],size)
    xs,ys=zip(*points); fw,fh=max(xs)-min(xs),max(ys)-min(ys)
    margin=subject.get('margin',min(20,max(2,round(min(fw,fh)*.035))))
    if not isinstance(margin,int) or not 1 <= margin <= 20: raise ValueError('安全边缘须为 1–20 像素')
    # Dilation and fitting only need pixels within the marked head and its margin.
    (left,top,right,bottom),face_mask=protected_region(points,size,margin)
    local_size=face_mask.size
    cx,cy=subject.get('center',[(min(xs)+max(xs))/2,(min(ys)+max(ys))/2])
    if not all(isinstance(n,(int,float)) and math.isfinite(n) for n in (cx,cy)): raise ValueError('头像中心无效')
    aw,ah=alpha.size
    # Alpha silhouettes differ across campuses. Fit the real opaque shape.
    scale=max((fw+margin*2)/(aw*.60),(fh+margin*2)/(ah*.70))
    if 'width' in subject:
        scale=float(subject['width'])/aw
        if not math.isfinite(scale) or scale <= 0: raise ValueError('头像宽度无效')
    for _ in range(65):
        tx,ty=cx-aw*scale/2,cy-ah*scale*.51
        projected=opaque_projection(alpha,local_size,scale,tx-left,ty-top)
        uncovered=ImageChops.multiply(face_mask,projected.point(lambda a:255 if a<MIN_COVER_ALPHA else 0))
        if uncovered.getbbox() is None: break
        scale*=1.035
    else: raise ValueError('头像无法覆盖面部，请检查定位')
    if aw*scale > max(fw*3.7,fh*3.0):
        raise ValueError('头像过大：请细化实际可见面部轮廓，不能用巨大头像遮挡局部小脸')
    projected=opaque_projection(alpha,size,scale,tx,ty) if include_alpha else None
    exclusions=[]
    for item in subject.get('foreground',[]):
        pts=polygon(item,size)
        if len(pts) < 5: raise ValueError('前景遮挡须沿真实轮廓，不能使用矩形挖空')
        excluded=mask_for(pts,size)
        if ImageChops.multiply(face_mask,excluded.crop((left,top,right,bottom))).getbbox():
            raise ValueError('恢复前景会露出受保护面部，请细化前景轮廓和可见面部定位')
        if projected is not None:
            projected=ImageChops.subtract(projected,excluded)
        exclusions.append(pts)
    return {'id':str(subject['id']),'points':points,'margin':margin,
        'matrix':[scale,0,0,scale,tx,ty], 'alpha':projected,
        'foreground':exclusions,'width':aw*scale,'height':ah*scale}

def sticker_patch(entry, alpha, box):
    """Effective opacity in a canvas rectangle, including the sticker's cutouts."""
    left,top,right,bottom=box
    scale,_,_,_,x,y=entry['matrix']
    patch=opaque_projection(alpha,(right-left,bottom-top),scale,x-left,y-top)
    if entry['foreground']:
        draw=ImageDraw.Draw(patch)
        for points in entry['foreground']:
            draw.polygon([(px-left,py-top) for px,py in points],fill=0)
    return patch

def sticker_layout(subjects, size, alpha):
    """Keep all marked targets. Omit a sticker only when opaque nearer stickers cover its target."""
    fitted=[]
    explicit_depth=any('depth' in subject for subject in subjects)
    for subject in subjects:
        entry=fit_subject(subject,size,alpha,include_alpha=False)
        entry.pop('alpha')
        l,t,r,b=bounds_of(entry['points'])
        order=subject.get('depth',0) if explicit_depth else (r-l)*(b-t)
        fitted.append((order,entry))
    ordered=[entry for _,entry in sorted(fitted,key=lambda pair:pair[0])]
    nearer=[]
    for entry in reversed(ordered):
        box,remaining=protected_region(entry['points'],size,entry['margin'])
        left,top,right,bottom=box
        covering=[]
        for front in nearer:
            x,y=front['matrix'][4:]
            if x>=right or y>=bottom or x+front['width']<=left or y+front['height']<=top:
                continue
            solid=sticker_patch(front,alpha,box).point(lambda opacity:255 if opacity>=MIN_COVER_ALPHA else 0)
            if ImageChops.multiply(remaining,solid).getbbox() is None:
                continue
            remaining=ImageChops.subtract(remaining,solid)
            covering.append(front['id'])
            if remaining.getbbox() is None:
                break
        if remaining.getbbox() is None:
            entry['coveredBy']=covering
        else:
            entry['coveredBy']=[]
            nearer.append(entry)
    return ordered

def crowd_review_regions(entries, size):
    """Flag close groups for inspection. Proximity and head size never remove a cover."""
    candidates=[]
    for entry in entries:
        l,t,r,b=bounds_of(entry['points'])
        if max(r-l,b-t)>min(size)*.09:
            continue
        x,y=entry['matrix'][4:]
        candidates.append((entry['id'],(l,t,r,b),(x,y,x+entry['width'],y+entry['height'])))
    regions=[]
    while candidates:
        group=[candidates.pop()]
        for _,_,(l,t,r,b) in group:
            for i in range(len(candidates)-1,-1,-1):
                x0,y0,x1,y1=candidates[i][2]
                if l<x1 and r>x0 and t<y1 and b>y0:
                    group.append(candidates.pop(i))
        if len(group)<3:
            continue
        boxes=[item[1] for item in group]
        pad=math.ceil(max(max(r-l,b-t) for l,t,r,b in boxes))
        left=max(0,math.floor(min(box[0] for box in boxes))-pad)
        top=max(0,math.floor(min(box[1] for box in boxes))-pad)
        right=min(size[0],math.ceil(max(box[2] for box in boxes))+pad)
        bottom=min(size[1],math.ceil(max(box[3] for box in boxes))+2*pad)
        regions.append({'subjects':[item[0] for item in group],'rect':[left,top,right-left,bottom-top]})
    return regions

def _quantile(hist, fraction):
    count=sum(hist)
    if not count:
        return None
    threshold=math.ceil(count*fraction)
    seen=0
    for level,frequency in enumerate(hist):
        seen+=frequency
        if seen>=threshold:
            return level

def exposure(source, gamma=None):
    if gamma is not None:
        if isinstance(gamma,bool) or not isinstance(gamma,(int,float)) or not math.isfinite(gamma) or not .85 <= gamma <= 1.3:
            raise ValueError('gamma 须为 0.85–1.30；避免过度提亮')
        return float(gamma)
    with Image.open(source) as im:
        im.thumbnail((512,512),Image.Resampling.BOX)
        preview=ImageOps.exif_transpose(im).convert('RGBA')
    visible=preview.getchannel('A').point(lambda a:255 if a>=128 else 0)
    gray=preview.convert('L')
    hist=gray.histogram(visible)
    scene=_quantile(hist,.5)
    if scene is None:
        return 1.0
    w,h=gray.size
    center=(w//5,h//6,w-w//5,h-h//6)
    mid=_quantile(gray.crop(center).histogram(visible.crop(center)),.5)
    # A bright wall at the edge should not hide a dark central subject.
    metered=.25*scene+.75*(scene if mid is None else mid)
    target=146
    if metered>=target:
        return 1.0
    lift=min(MAX_GAMMA,math.log(max(metered,1)/255)/math.log(target/255))
    highlight=_quantile(hist,.90)
    if 210<=highlight<248:
        lift=min(lift,math.log(highlight/255)/math.log((highlight+7)/255))
    return round(lift,3)

def inspection_crop(engine, source, target, rect):
    doc=engine.call('doc_open',{'path':str(source)})['index']
    try:
        x,y,w,h=rect
        engine.command('image.crop',x=x,y=y,width=w,height=h)
        engine.call('doc_export',{'path':str(target)})
    finally:
        engine.call('doc_close',{'index':doc})

def render(spec, output, work_root):
    if spec.get('version') != 1 or not 1 <= len(spec.get('photos',[])) <= 8:
        raise ValueError('一次需要 1–8 张照片，计划 version 为 1')
    avatar=asset_for(spec['campus'])
    with Image.open(avatar) as im: alpha=im.getchannel('A').copy()
    output=Path(output).resolve(); output.mkdir(parents=True,exist_ok=True)
    report={'version':1,'kind':'photo_privacy','campus':spec['campus'],
            'avatar':str(avatar),'avatarSha256':digest(avatar),'photos':[]}
    auto_brighten=spec.get('autoBrighten',True)
    if not isinstance(auto_brighten,bool): raise ValueError('autoBrighten 必须为 true 或 false')
    review_details=[]
    source_hashes=set()
    with case_workspace(output,'.privacy-',work_root) as work:
        shutil.copy2(avatar,work/'avatar.png')
        with PhotoCraft(Settings().values['engine_path'],work) as engine:
            avatar_doc=engine.call('doc_open',{'path':str(work/'avatar.png')})['index']
            avatar_layer=engine.call('doc_inspect')['activeLayer']
            for n,photo in enumerate(spec['photos'],1):
                source=Path(photo['path']).resolve(strict=True)
                if source.suffix.lower() not in ('.jpg','.jpeg','.png'): raise ValueError('原图须为 JPG/PNG')
                original_hash=digest(source)
                if original_hash in source_hashes: raise ValueError('批次中存在重复原图')
                source_hashes.add(original_hash)
                meta=metadata(source); size=tuple(meta['size'])
                if 'size' in photo and photo['size'] != list(size): raise ValueError('标注尺寸与原图不符')
                if 'heads' in photo:
                    if 'subjects' in photo or not isinstance(photo['heads'],list):
                        raise ValueError('heads 须为头部框列表，不能与 subjects 并用')
                    subjects=[{'id':f'head-{i:02d}','face':box} for i,box in enumerate(photo['heads'],1)]
                else:
                    if 'subjects' not in photo and not photo.get('inspection'):
                        raise ValueError('请提供 heads 列表；确认没有遮挡对象时传空列表')
                    subjects=photo.get('subjects',[])
                if len(subjects)>60 or len({p['id'] for p in subjects})!=len(subjects): raise ValueError('人物编号重复或过多')
                staged=work/f'source-{n}{source.suffix.lower()}'
                shutil.copy2(source,staged)
                fitted=sticker_layout(subjects,size,alpha)
                medical=[keep for keep in photo.get('preserve',[]) if keep.get('kind')=='medical' and keep.get('face')]
                drawn=[entry for entry in fitted if not entry['coveredBy']]
                if medical:
                    total_alpha=Image.new('L',size,0)
                    for entry in drawn:
                        total_alpha=ImageChops.lighter(total_alpha,sticker_patch(entry,alpha,(0,0,*size)))
                    opaque=total_alpha.point(lambda a:255 if a>=MIN_COVER_ALPHA else 0)
                    for keep in medical:
                        protected=mask_for(polygon(keep['face'],size),size)
                        if ImageChops.subtract(protected,opaque).getbbox() is None:
                            raise ValueError('医护面部被完全盖住，请确认贴图对准需要保护的人员并调整位置。')
                opened=engine.call('doc_open',{'path':str(staged)})
                doc=opened['index']; state=engine.call('doc_inspect'); base=state['activeLayer']
                if (opened['width'],opened['height']) != size: raise ValueError('引擎读取尺寸与标注不符')
                enabled=photo.get('autoBrighten',auto_brighten)
                if not isinstance(enabled,bool): raise ValueError('autoBrighten 必须为 true 或 false')
                gamma=exposure(staged,photo.get('gamma')) if enabled else 1.0
                if gamma != 1:
                    engine.command('image.adjustments.levels',inBlack=0,gamma=gamma,inWhite=255,outBlack=0,outWhite=255)
                balance=photo.get('colorBalance')
                if balance:
                    if len(balance)!=3 or any(not isinstance(x,(int,float)) or not -8<=x<=8 for x in balance): raise ValueError('中间调校色限每通道 ±8')
                    engine.command('image.adjustments.colorBalance',midtones=balance,preserveLuminosity=True)
                previous=base
                for entry in drawn:
                    copied=engine.command('layer.copyToDocument',document=doc,source=avatar_doc,layers=[avatar_layer],center=False)
                    lid=copied['layers'][0]
                    engine.command('edit.transform',layer=lid,matrix=entry['matrix'])
                    engine.command('layer.moveTo',layer=lid,target=previous,position='above')
                    if entry['foreground']:
                        subpaths=[{'closed':True,'op':'combine','knots':[[0,0],[size[0],0],list(size),[0,size[1]]]}]
                        subpaths.extend({'closed':True,'op':'subtract','knots':pts} for pts in entry['foreground'])
                        engine.command('layer.vectorMask.add',layer=lid,path={'subpaths':subpaths,'fillRule':'nonzero'})
                    engine.command('layer.setProps',layer=lid,name='隐私_'+entry['id'])
                    previous=lid
                name=f'{spec["campus"]}_隐私处理_{n:02d}.jpg'
                final=output/name
                if final.exists(): raise FileExistsError('输出目录已有同名图片，请使用新的批次/修订目录')
                engine.call('doc_export',{'path':str(work/f'final-{n}.jpg'),'quality':96})
                engine.call('doc_close',{'index':doc})
                exported=work/f'final-{n}.jpg'
                regions=crowd_review_regions(fitted,size)
                for i,region in enumerate(regions,1):
                    pair={'photo':n,'rect':region['rect']}
                    if work_root is not None:
                        for label,image in [('source',staged),('result',exported)]:
                            crop=work/f'crowd-{n}-{i}-{label}.png'
                            inspection_crop(engine,image,crop,region['rect'])
                            pair[label]=str(crop)
                    review_details.append(pair)
                if metadata(exported)['size']!=list(size): raise ValueError('导出尺寸发生变化')
                if digest(source)!=original_hash: raise ValueError('原始文件发生变化')
                shutil.copy2(exported,final)
                report['photos'].append({'input':str(source),'inputSha256':original_hash,**meta,
                    'output':str(final),'outputSha256':digest(final),'gamma':gamma,'colorBalance':balance,
                    'brightnessMode':'original' if not enabled else 'manual' if photo.get('gamma') is not None else 'auto',
                    'subjects':fitted,'stickerCount':len(drawn),'crowdReviewRegions':regions,
                    'preserve':photo.get('preserve',[]),'inspection':photo.get('inspection',''),
                    'alphaCoverageChecked':True,'visualReview':'pending'})
    report_path=output/'privacy-report.json'
    report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return {'images':[p['output'] for p in report['photos']],'report':str(report_path),'crowdReview':review_details}

def detail(source, output, rect, work_root):
    """Lossless visual inspection crop through PhotoCraft; never edits the input."""
    source=Path(source).resolve(strict=True); output=Path(output).resolve()
    output.parent.mkdir(parents=True,exist_ok=True)
    if output.exists() or output==source: raise FileExistsError('检查图必须使用新文件名')
    with case_workspace(output.parent,'.privacy-detail-',work_root) as work:
        staged=work/('source'+source.suffix); shutil.copy2(source,staged)
        with PhotoCraft(Settings().values['engine_path'],work) as engine:
            inspection_crop(engine,staged,work/'detail.png',rect)
        shutil.copy2(work/'detail.png',output)
    return {'detail':str(output)}

def verify_report(report_file, expected, *, reviewed=False):
    file=Path(report_file).resolve(strict=True)
    data=json.loads(file.read_text(encoding='utf-8-sig'))
    if data.get('kind')!='photo_privacy' or data.get('version')!=1: raise ValueError('隐私报告无效')
    avatar=asset_for(data['campus'])
    if digest(avatar)!=data['avatarSha256']: raise ValueError('院区头像已变化，须重新验收')
    rows=data.get('photos',[])
    if not 1<=len(rows)<=8: raise ValueError('隐私报告图片数量无效')
    seen=set()
    changed=False
    for row in rows:
        out=Path(row['output']).resolve(strict=True)
        if out.parent!=file.parent or out.suffix.lower()!='.jpg' or out in seen: raise ValueError('隐私输出路径无效')
        seen.add(out)
        if digest(out)!=row['outputSha256'] or metadata(out)['size']!=row['size']: raise ValueError('成品哈希或尺寸不符')
        original=Path(row['input']).resolve(strict=True)
        if digest(original)!=row['inputSha256'] or metadata(original)['size']!=row['size']: raise ValueError('原图已变化')
        if reviewed and row.get('visualReview')=='pending' and row.get('alphaCoverageChecked'):
            row.update(visualReview='passed',reviewNote='操作者已逐张目视确认遮挡结果')
            changed=True
        if row.get('visualReview')!='passed' or not row.get('reviewNote') or not row.get('alphaCoverageChecked'):
            raise ValueError('尚未完成逐张视觉复查')
    hashes=[r['inputSha256'] for r in rows]
    if len(hashes)!=len(set(hashes)): raise ValueError('报告存在重复原图')
    if expected and not set(map(digest,expected)).issubset(hashes): raise ValueError('本次原图有漏处理')
    if changed:
        with tempfile.NamedTemporaryFile(dir=file.parent,delete=False) as tmp:
            staged=Path(tmp.name)
        try:
            staged.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
            staged.replace(file)
        finally:
            staged.unlink(missing_ok=True)
    return {'verified':True,'count':len(rows),'images':[r['output'] for r in rows]}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    p=commands.add_parser('render'); p.add_argument('plan'); p.add_argument('--output-dir',required=True); p.add_argument('--work-root',required=True)
    p=commands.add_parser('detail'); p.add_argument('source'); p.add_argument('output'); p.add_argument('--rect',nargs=4,type=int,required=True); p.add_argument('--work-root',required=True)
    p=commands.add_parser('asset'); p.add_argument('campus')
    p=commands.add_parser('verify-report'); p.add_argument('report'); p.add_argument('--expected',nargs='*',default=[])
    p.add_argument('--reviewed',action='store_true',help='仅在操作者已逐张查看成品后使用，校验成功后记录整批视觉复核')
    args=parser.parse_args()
    if args.command=='render': result=render(json.loads(Path(args.plan).read_text(encoding='utf-8-sig')),args.output_dir,args.work_root)
    elif args.command=='detail': result=detail(args.source,args.output,args.rect,args.work_root)
    elif args.command=='verify-report': result=verify_report(args.report,args.expected,reviewed=args.reviewed)
    else:
        file=asset_for(args.campus); result={'path':str(file),'sha256':digest(file),**metadata(file)}
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
