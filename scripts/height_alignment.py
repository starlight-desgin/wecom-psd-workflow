"""Rigid photo rotation, shared height scale, child centring and frame coverage.

All pixel edits stay in PhotoCraft. These calculations produce a single affine
transform per original photo, used by the image, crown label and privacy mask.
"""
from __future__ import annotations

import math

from app.layout import LayoutError, comparison_transforms


def point(matrix, xy):
    a, b, c, d, tx, ty = matrix
    x, y = xy
    return [a*x+c*y+tx, b*x+d*y+ty]


def corners(box):
    l, t, r, b = box
    return [(l,t), (r,t), (r,b), (l,b)]


def transformed_bounds(matrix, box):
    pts = [point(matrix, p) for p in corners(box)]
    return [min(p[0] for p in pts), min(p[1] for p in pts),
            max(p[0] for p in pts), max(p[1] for p in pts)]


def prepare_geometry(photo, width, height):
    feet_x = photo.get('feetX', photo['head'][0])
    if isinstance(feet_x, bool) or not isinstance(feet_x, (int,float)) or not math.isfinite(feet_x) or not photo['people'][0] <= feet_x <= photo['people'][2]:
        raise LayoutError('feetX 须是原图中孩子双脚的中心横坐标。')
    angle = 0.0
    if 'upright' in photo:
        line = photo['upright']
        if not isinstance(line, list) or len(line) != 2 or any(not isinstance(p,list) or len(p)!=2 for p in line):
            raise LayoutError('upright 须为原图同一条竖直参照线的上、下两点。')
        for x,y in line:
            if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in (x,y)) or not (0<=x<=width and 0<=y<=height):
                raise LayoutError('upright 参照点必须在原图内。')
        (x0,y0),(x1,y1) = line
        if y1-y0 < height*.15:
            raise LayoutError('旋转参照线过短，请选择较长的墙缝或可靠竖直标尺。')
        angle = math.atan2(x1-x0,y1-y0)
        if abs(math.degrees(angle)) > 12:
            raise LayoutError('旋转校正超过12度，请复核参照线，不要按孩子的自然侧倾强行扭正。')
    co, si = math.cos(angle), math.sin(angle)
    rotation = [co,si,-si,co,0,0]
    full = transformed_bounds(rotation,[0,0,width,height])
    rotation[4],rotation[5] = -full[0],-full[1]
    head = point(rotation,photo['head'])
    feet = point(rotation,[feet_x,photo['feet']])
    return {'rotation_matrix':rotation, 'rotation_degrees':math.degrees(angle),
            'bottom_margin':0 if photo['people'][3] >= height-2 else 12,
            'source_quad':[point(rotation,p) for p in corners([0,0,width,height])],
            'width':full[2]-full[0], 'height':full[3]-full[1],
            'head_x':head[0], 'head_y':head[1], 'feet_x':feet[0], 'feet_y':feet[1],
            'center_x':(head[0]+feet[0])/2,
            'protected_bounds':transformed_bounds(rotation,photo['people'])}


def reference_subject_ratio(heights):
    """Interpolate the visual occupancies in the user's three manual examples."""
    h = max(heights)
    anchors = [(103.3,.74),(134.8,.84),(146.7,.86)]
    if h <= anchors[0][0]:
        return .74
    for (h0,r0),(h1,r1) in zip(anchors,anchors[1:]):
        if h<=h1:
            return r0+(r1-r0)*(h-h0)/(h1-h0)
    return .86


def clip_polygon(poly, a, b, c):
    """Clip a convex polygon to a*x+b*y+c >= 0."""
    result = []
    if not poly:
        return result
    previous = poly[-1]
    pv = a*previous[0]+b*previous[1]+c
    for current in poly:
        cv = a*current[0]+b*current[1]+c
        if (cv >= 0) != (pv >= 0):
            ratio = pv/(pv-cv)
            result.append([previous[0]+ratio*(current[0]-previous[0]),
                           previous[1]+ratio*(current[1]-previous[1])])
        if cv >= 0:
            result.append(current)
        previous, pv = current, cv
    return result


def covered_positions(items, result):
    """Feasible (horizontal translation, shared baseline) without empty corners."""
    polygons = []
    for item,placed in zip(items,result['photos']):
        scale=placed['matrix'][0]
        rect=item['rect']; left,top,right,bottom=item['protected_bounds']
        ann=item['annotation_margins']; hx,hy,fy=item['head_x'],item['head_y'],item['feet_y']
        x0=max(rect.x+12-left*scale,rect.x+ann['left']-hx*scale)
        x1=min(rect.x+rect.width-12-right*scale,rect.x+rect.width-ann['right']-hx*scale)
        y0=max(rect.y+12+(fy-top)*scale,rect.y+ann['top']+(fy-hy)*scale)
        y1=rect.y+rect.height-item.get('bottom_margin',12)-(bottom-fy)*scale
        if x1<x0 or y1<y0:
            return None
        poly=corners([x0,y0,x1,y1])
        quad=item['source_quad']
        for q0,q1 in zip(quad,quad[1:]+quad[:1]):
            ex,ey=q1[0]-q0[0],q1[1]-q0[1]
            for cx,cy in corners([rect.x,rect.y,rect.x+rect.width,rect.y+rect.height]):
                # cross(edge, frame_corner - transformed_source_edge) >= 0
                poly=clip_polygon(poly,ey,-ex,
                                  ex*(cy+(fy-q0[1])*scale)-ey*(cx-q0[0]*scale))
        if not poly:
            return None
        polygons.append(poly)
    low=max(min(p[1] for p in poly) for poly in polygons)
    high=min(max(p[1] for p in poly) for poly in polygons)
    if low>high+1e-6:
        return None
    def x_interval(poly, baseline):
        xs=[]
        for p,q in zip(poly,poly[1:]+poly[:1]):
            if abs(p[1]-baseline)<1e-6:
                xs.append(p[0])
            if min(p[1],q[1])<baseline<max(p[1],q[1]):
                xs.append(p[0]+(q[0]-p[0])*(baseline-p[1])/(q[1]-p[1]))
        return (min(xs),max(xs)) if xs else None

    desired_x=[item['rect'].x+item['rect'].width/2-item['center_x']*placed['matrix'][0]
               for item,placed in zip(items,result['photos'])]
    # A baseline near the preferred bottom can otherwise force the child to
    # one side to hide a rotated corner. Prioritise centring both children and
    # move their common baseline within the feasible band instead.
    candidates=[low,high,max(low,min(result['baseline_y'],high))]
    for desired,poly in zip(desired_x,polygons):
        candidates.extend(p[1] for p in poly)
        for p,q in zip(poly,poly[1:]+poly[:1]):
            if min(p[0],q[0])<desired<max(p[0],q[0]):
                candidates.append(p[1]+(q[1]-p[1])*(desired-p[0])/(q[0]-p[0]))
    best=None
    for baseline in candidates:
        if baseline<low-1e-6 or baseline>high+1e-6:
            continue
        baseline=max(low,min(baseline,high))
        intervals=[x_interval(poly,baseline) for poly in polygons]
        if any(interval is None for interval in intervals):
            continue
        xs=[max(interval[0],min(desired,interval[1])) for interval,desired in zip(intervals,desired_x)]
        score=(round(sum(abs(x-desired) for x,desired in zip(xs,desired_x)),6),
               abs(baseline-result['baseline_y']))
        if best is None or score<best[0]:
            best=(score,baseline,xs)
    if best is None:
        return None
    _,baseline,xs=best
    return baseline,[(x,baseline-item['feet_y']*placed['matrix'][0])
                     for x,item,placed in zip(xs,items,result['photos'])]


def aligned_comparison(items, baseline_inset, subject_ratio):
    if isinstance(subject_ratio,bool) or not isinstance(subject_ratio,(int,float)) or not math.isfinite(subject_ratio) or not .5<=subject_ratio<=.9:
        raise LayoutError('subjectHeightRatio 须介于0.5和0.9。')
    targets=[subject_ratio]+[min(.9,subject_ratio+n*.01) for n in range(1,41) if subject_ratio+(n-1)*.01<.9]
    coverage=None
    # Bottom padding is decorative, unlike complete visible people, coverage
    # and the shared scale/baseline. A short floor in either source can require
    # less padding on BOTH sides. Preserve the usual layout first, then relax
    # only this padding, never the protected bounds or source coverage checks.
    for padding_cap in range(12,-1,-1):
        attempt=[dict(item,bottom_margin=min(item.get('bottom_margin',12),padding_cap)) for item in items]
        last_scale=None
        for target in targets:
            result=comparison_transforms(attempt,baseline_inset,target)
            if last_scale is not None and abs(last_scale-result['pixels_per_cm'])<1e-9:
                break
            last_scale=result['pixels_per_cm']
            coverage=covered_positions(attempt,result)
            if coverage:
                break
        if coverage:
            break
    if not coverage:
        raise LayoutError('原照片边缘不足以同时保留完整人物、旋转校正并铺满照片框，请复核原图和定位；不要拉伸人物或拼接地板。')
    baseline,positions=coverage
    result.update(baseline_y=baseline,requested_subject_height_ratio=subject_ratio,
                  bottom_padding_relaxed=any(a['bottom_margin']<i.get('bottom_margin',12) for a,i in zip(attempt,items)),
                  bottom_margins=[i['bottom_margin'] for i in attempt])
    for item,placed,(tx,ty) in zip(items,result['photos'],positions):
        scale=placed['matrix'][0]
        a,b,c,d,e,f=item['rotation_matrix']
        matrix=[scale*a,scale*b,scale*c,scale*d,tx+scale*e,ty+scale*f]
        placed.update(matrix=matrix,head_x=scale*item['head_x']+tx,
                      head_y=scale*item['head_y']+ty,feet_y=baseline,
                      center_x=scale*item['center_x']+tx,
                      rotation_degrees=item['rotation_degrees'],frame_covered=True,
                      protected_bounds_canvas=transformed_bounds([scale,0,0,scale,tx,ty],item['protected_bounds']))
    return result
