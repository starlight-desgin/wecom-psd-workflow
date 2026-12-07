"""Rigid photo rotation, shared height scale, child centring and frame coverage.

All pixel edits stay in PhotoCraft. These calculations produce a single affine
transform per original photo, used by the image, crown label and privacy mask.
"""
from __future__ import annotations

import math

from app.layout import LayoutError, comparison_transforms

EPSILON = 1e-6
SIDES = ('左图', '右图')


class HeightLayoutError(LayoutError):
    def __init__(self, diagnostics):
        facts = []
        for photo in diagnostics['photos']:
            name = SIDES[photo['side']]
            if photo['people_below_feet_px'] > 0:
                facts.append(f"{name}人物鞋底低于孩子 {photo['people_below_feet_px']:g}px")
            facts.append(f"{name}脚下余量 {photo['floor_below_feet_px']:g}px")
        for conflict in diagnostics['conflicts']:
            facts.append(conflict['summary'])
        super().__init__('原照片边缘不足以同时保留完整人物、旋转校正并铺满照片框。' + ' / '.join(facts),
                         diagnostics=diagnostics)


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
    left, top, right, bottom = photo['people']
    torso = photo.get('protectedTorsoBottom', top)
    if isinstance(torso, bool) or not isinstance(torso, (int,float)) or not math.isfinite(torso) or not top <= torso <= bottom:
        raise LayoutError('protectedTorsoBottom 须为人物范围内需保留的头部或躯干最低纵坐标。')
    # After rotation the two ends of the child's original shoe row can be
    # lower than the transformed centre point. Keep the whole row of people.
    keep_y = max(torso, photo['feet'])
    keep_bottom = max(point(rotation, (x, keep_y))[1] for x in (left, right))
    return {'rotation_matrix':rotation, 'rotation_degrees':math.degrees(angle),
            'bottom_margin':0 if bottom >= height-2 else 12,
            'source_quad':[point(rotation,p) for p in corners([0,0,width,height])],
            'width':full[2]-full[0], 'height':full[3]-full[1],
            'head_x':head[0], 'head_y':head[1], 'feet_x':feet[0], 'feet_y':feet[1],
            'center_x':(head[0]+feet[0])/2,
            'people_below_feet_px':bottom-photo['feet'], 'floor_below_feet_px':height-photo['feet'],
            'safe_bottom_y':keep_bottom,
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


def placement_region(item, scale, side, *, coverage_floor=False):
    """Allowed x translation and baseline for one photo at the shared scale."""
    rect = item['rect']
    left, top, right, bottom = item['protected_bounds']
    ann = item['annotation_margins']
    hx, hy, fy = item['head_x'], item['head_y'], item['feet_y']
    edge = rect.y + rect.height
    x0 = max(rect.x+12-left*scale, rect.x+ann['left']-hx*scale)
    x1 = min(rect.x+rect.width-12-right*scale, rect.x+rect.width-ann['right']-hx*scale)
    y0 = (edge+(fy-item['height'])*scale if coverage_floor else
          max(rect.y+12+(fy-top)*scale, rect.y+ann['top']+(fy-hy)*scale))
    y1 = edge-item.get('bottom_margin',12)-(max(bottom, fy)-fy)*scale

    def blocked(code, detail, distance):
        gap = round(max(distance, 0), 1)
        return None, dict(code=code, side=side, gap_px=gap, summary=f'{SIDES[side]}{detail}约 {gap:g}px')

    if x1 < x0-EPSILON:
        return blocked('HORIZONTAL_PROTECTION', '人物与标注的横向空间不足', x0-x1)
    if y1 < y0-EPSILON:
        return blocked('VERTICAL_PROTECTION', '头部标注与鞋底保护的纵向空间不足', y0-y1)
    poly = corners([x0, y0, max(x0,x1), max(y0,y1)])
    quad = item['source_quad']
    for name, q0, q1 in zip(('上','右','下','左'), quad, quad[1:]+quad[:1]):
        ex, ey = q1[0]-q0[0], q1[1]-q0[1]
        for cx, cy in corners([rect.x,rect.y,rect.x+rect.width,edge]):
            # cross(edge, frame_corner - transformed_source_edge) >= 0
            c = ex*(cy+(fy-q0[1])*scale)-ey*(cx-q0[0]*scale)
            clipped = clip_polygon(poly, ey, -ex, c + EPSILON*math.hypot(ex,ey))
            if not clipped:
                deficit = -max(ey*x-ex*y+c for x,y in poly)/math.hypot(ex,ey)
                return blocked('SOURCE_COVERAGE', f'照片{name}边铺满所需像素不足', deficit)
            poly = clipped
    return poly, None


def covered_positions(items, result, conflicts=None):
    """Feasible (horizontal translation, shared baseline) without empty corners."""
    regions = [placement_region(item, placed['matrix'][0], side)
               for side, (item, placed) in enumerate(zip(items, result['photos']))]
    polygons = [poly for poly, _ in regions]
    if not all(polygons):
        if conflicts is not None:
            conflicts.extend(issue for _, issue in regions if issue)
        return None
    floors = [min(p[1] for p in poly) for poly in polygons]
    ceilings = [max(p[1] for p in poly) for poly in polygons]
    low, high = max(floors), min(ceilings)
    if low > high + EPSILON:
        if conflicts is not None:
            lower_side, upper_side = floors.index(low), ceilings.index(high)
            gap = round(low-high, 1)
            conflicts.append(dict(code='BASELINE_CONFLICT', side=lower_side, other_side=upper_side, gap_px=gap,
                summary=f'{SIDES[lower_side]}所需基线比{SIDES[upper_side]}允许的最低基线低约 {gap:g}px'))
        return None
    def x_interval(poly, baseline):
        xs=[]
        for p,q in zip(poly,poly[1:]+poly[:1]):
            if abs(p[1]-baseline)<EPSILON:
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
        if baseline<low-EPSILON or baseline>high+EPSILON:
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


def with_bottom(items, side, limit):
    left, top, right, _ = items[side]['protected_bounds']
    attempt = list(items)
    attempt[side] = dict(items[side], protected_bounds=[left, top, right, limit])
    return attempt


def relax_doctor_bottom(items, baseline_inset, targets):
    """Relax one person's lower extremity only when the other photo's floor forces it."""
    for side, item in enumerate(items):
        bottom = item['protected_bounds'][3]
        safe = max(item['feet_y'], item.get('safe_bottom_y', item['feet_y']))
        if item.get('people_below_feet_px', bottom-item['feet_y']) <= EPSILON or bottom-safe <= EPSILON:
            continue
        minimum = with_bottom(items, side, safe)
        rect = item['rect']
        other = 1-side
        for target in targets:
            result = comparison_transforms(minimum, baseline_inset, target)
            scale = result['photos'][side]['matrix'][0]
            full_limit = rect.y + rect.height - (bottom-item['feet_y'])*scale
            floor, _ = placement_region(items[other], result['photos'][other]['matrix'][0], other, coverage_floor=True)
            if not floor or min(p[1] for p in floor) <= full_limit + EPSILON:
                continue
            coverage = covered_positions(minimum, result)
            if not coverage:
                continue
            # At this scale, keep as much of the original bottom as possible.
            attempt = minimum
            low, high = safe, bottom
            while (high-low)*scale > .05:
                mid = (low+high)/2
                candidate = with_bottom(items, side, mid)
                placement = covered_positions(candidate, result)
                if placement:
                    low, attempt, coverage = mid, candidate, placement
                else:
                    high = mid
            return attempt, result, coverage
    return None


def aligned_comparison(items, baseline_inset, subject_ratio):
    if len(items) != 2:
        raise LayoutError('身高对比需要两张照片。')
    if isinstance(subject_ratio,bool) or not isinstance(subject_ratio,(int,float)) or not math.isfinite(subject_ratio) or not .5<=subject_ratio<=.9:
        raise LayoutError('subjectHeightRatio 须介于0.5和0.9。')
    targets=[subject_ratio]+[min(.9,subject_ratio+n*.01) for n in range(1,41) if subject_ratio+(n-1)*.01<.9]
    coverage=None
    conflicts=[]
    # Bottom padding is decorative, unlike complete visible people, coverage
    # and the shared scale/baseline. A short floor in either source can require
    # less padding on BOTH sides. Preserve the usual layout first, then relax
    # only this padding at first.
    for padding_cap in range(12,-1,-1):
        attempt=[dict(item,bottom_margin=min(item.get('bottom_margin',12),padding_cap)) for item in items]
        last_scale=None
        placement_blocked=False
        for target in targets:
            try:
                result=comparison_transforms(attempt,baseline_inset,target)
            except LayoutError as error:
                problem=error.diagnostics or {'code':'PLACEMENT_LIMIT'}
                side=problem.get('side')
                other=problem.get('other_side',side)
                prefix='' if side is None else SIDES[side] if side==other else f'{SIDES[side]}与{SIDES[other]}'
                gap=problem.get('gap_px')
                measurement='' if gap is None else f'，差约 {gap:g}px'
                conflicts=[dict(problem, summary=prefix+str(error)+measurement)]
                placement_blocked=True
                break
            if last_scale is not None and abs(last_scale-result['pixels_per_cm'])<1e-9:
                break
            last_scale=result['pixels_per_cm']
            issues=[] if padding_cap==0 else None
            coverage=covered_positions(attempt,result,issues)
            if issues:
                conflicts=issues
            if coverage:
                break
        if coverage:
            break
    if not coverage:
        relaxed = relax_doctor_bottom(attempt,baseline_inset,targets) if not placement_blocked else None
        if relaxed:
            attempt,result,coverage=relaxed
        else:
            photos = [dict(side=side, people_below_feet_px=round(item.get('people_below_feet_px',
                        max(0,item['protected_bounds'][3]-item['feet_y'])),1),
                        floor_below_feet_px=round(item.get('floor_below_feet_px',item['height']-item['feet_y']),1))
                      for side,item in enumerate(items)]
            raise HeightLayoutError({'photos':photos, 'conflicts':conflicts})
    baseline,positions=coverage
    result.update(baseline_y=baseline,requested_subject_height_ratio=subject_ratio,
                  bottom_padding_relaxed=any(a['bottom_margin']<i.get('bottom_margin',12) for a,i in zip(attempt,items)),
                  bottom_margins=[i['bottom_margin'] for i in attempt])
    for item,placed,(tx,ty) in zip(items,result['photos'],positions):
        scale=placed['matrix'][0]
        a,b,c,d,e,f=item['rotation_matrix']
        matrix=[scale*a,scale*b,scale*c,scale*d,tx+scale*e,ty+scale*f]
        protected = transformed_bounds([scale,0,0,scale,tx,ty],item['protected_bounds'])
        clipped = max(0,protected[3]-item['rect'].y-item['rect'].height)
        placed.update(matrix=matrix,head_x=scale*item['head_x']+tx,
                      head_y=scale*item['head_y']+ty,feet_y=baseline,
                      center_x=scale*item['center_x']+tx,
                      rotation_degrees=item['rotation_degrees'],frame_covered=True,
                      protected_bounds_canvas=protected,
                      bottom_below_feet_clipped_px=round(clipped,3))
    result['doctor_bottom_relaxed'] = any(p['bottom_below_feet_clipped_px']>0 for p in result['photos'])
    return result
