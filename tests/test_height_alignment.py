import math

import pytest

from app.layout import LayoutError
from app.models import Rect
from scripts.height_alignment import (prepare_geometry, point, transformed_bounds,
                                     aligned_comparison, reference_subject_ratio, corners)


def photo(upright=None):
    result={'head':[590,650],'feet':1600,'feetX':610,
            'people':[420,650,800,1605],'eyes':[540,705,640,745]}
    if upright is not None:
        result['upright']=upright
    return result


def item(x,cm,line=None,width=1200,height=1900):
    p=photo(line)
    geo=prepare_geometry(p,width,height)
    return dict(**geo,rect=Rect(x=x,y=100,width=500,height=900),height_cm=cm,
                matrix=[1,0,0,1,0,0],annotation_margins={'left':110,'right':110,'top':70})


def test_rotation_uses_observed_vertical_line_and_keeps_foot_position():
    p=photo([[900,200],[850,1600]])
    g=prepare_geometry(p,1200,1900)
    top,bottom=[point(g['rotation_matrix'],xy) for xy in p['upright']]
    assert top[0]==pytest.approx(bottom[0])
    assert g['rotation_degrees']<0
    assert point(g['rotation_matrix'],[610,1600])==pytest.approx([g['feet_x'],g['feet_y']])


@pytest.mark.parametrize('line', [[[0,0],[1000,1000]],[[200,400],[200,300]],[[100,100],[float('nan'),1800]],[[1,2]]])
def test_bad_rotation_references_are_rejected(line):
    with pytest.raises(LayoutError):
        prepare_geometry(photo(line),1200,1900)


def test_rotated_pair_shares_scale_baseline_and_center_with_no_empty_corners():
    items=[item(0,139.8,[[900,200],[850,1600]]),item(600,146.7,[[900,200],[940,1600]])]
    result=aligned_comparison(items,24,.84)
    assert not result['bottom_padding_relaxed']
    for original,placed in zip(items,result['photos']):
        a,b,c,d,tx,ty=placed['matrix']; scale=math.hypot(a,b)
        assert a==pytest.approx(d) and b==pytest.approx(-c)
        assert a*c+b*d==pytest.approx(0)
        assert placed['feet_y']==result['baseline_y']
        assert placed['center_x']==pytest.approx(original['rect'].x+250)
        assert (placed['feet_y']-placed['head_y'])/placed['height_cm']==pytest.approx(result['pixels_per_cm'])
        rect=original['rect']
        for x,y in corners([rect.x,rect.y,rect.x+rect.width,rect.y+rect.height]):
            sx=(d*(x-tx)-c*(y-ty))/(scale*scale)
            sy=(-b*(x-tx)+a*(y-ty))/(scale*scale)
            assert -1e-5<=sx<=1200+1e-5 and -1e-5<=sy<=1900+1e-5
        eye_box=transformed_bounds(placed['matrix'],photo()['eyes'])
        for eye_corner in corners(photo()['eyes']):
            x,y=point(placed['matrix'],eye_corner)
            assert eye_box[0]<=x<=eye_box[2] and eye_box[1]<=y<=eye_box[3]


def test_insufficient_photo_edges_do_not_allow_fabricated_floor():
    # At the common ground both photos end exactly at the shoes, but the frame
    # needs margin under them. Enlarging cannot repair missing source pixels.
    p={'head':[200,50],'feet':900,'feetX':200,'people':[100,50,300,900],'eyes':[170,90,230,120]}
    items=[]
    for x,cm in [(0,130),(600,140)]:
        g=prepare_geometry(p,400,900)
        items.append(dict(**g,rect=Rect(x=x,y=100,width=500,height=900),height_cm=cm,
                          matrix=[1,0,0,1,0,0],annotation_margins={'left':110,'right':110,'top':70}))
    with pytest.raises(LayoutError,match='原照片边缘不足'):
        aligned_comparison(items,24,.8)


def test_small_bottom_margin_moves_shared_baseline_instead_of_child_to_edge():
    photos=[{'head':[642,648],'feet':1601,'feetX':635,'people':[495,647,792,1604],
             'upright':[[922,300],[904,1390]]},
            {'head':[444,475],'feet':1257,'feetX':446,'people':[340,474,551,1260],
             'upright':[[646,230],[635,1100]]}]
    items=[]
    for p,width,height,x,cm in zip(photos,[1279,958],[1706,1280],[85,643],[139.8,146.7]):
        g=prepare_geometry(p,width,height)
        items.append(dict(**g,rect=Rect(x=x,y=530,width=514,height=949),height_cm=cm,
                          matrix=[1,0,0,1,0,0],annotation_margins={'left':110,'right':110,'top':70}))
    result=aligned_comparison(items,24,.86)
    for original,placed in zip(items,result['photos']):
        assert placed['center_x']==pytest.approx(original['rect'].x+257)
    assert result['photos'][0]['feet_y']==result['photos'][1]['feet_y']


def test_reference_occupancy_follows_manual_examples_without_equalizing_height():
    assert reference_subject_ratio([100.5,103.3])==pytest.approx(.74)
    assert reference_subject_ratio([130,134.8])==pytest.approx(.84)
    assert reference_subject_ratio([139.8,146.7])==pytest.approx(.86)


@pytest.mark.parametrize('before_bottom', [1065,1071])
def test_short_floor_relaxes_padding_on_both_photos_without_cropping(before_bottom):
    # Real failure: the first photo has just eight source pixels below the
    # shoes; the other side's 12px decorative padding made a common floor fail.
    photos=[{'head':[370,439],'feet':1064,'feetX':376,'people':[274,439,466,before_bottom]},
            {'head':[406,382],'feet':1047,'feetX':420,'people':[312,382,516,1048]}]
    items=[]
    for p,w,h,x,rw,cm in zip(photos,[804,805],[1072,1073],[85,643],[514,515],[129,136]):
        g=prepare_geometry(p,w,h)
        items.append(dict(**g,rect=Rect(x=x,y=530,width=rw,height=949),height_cm=cm,
                          matrix=[1,0,0,1,0,0],annotation_margins={'left':130,'right':130,'top':85}))
    margins=[i['bottom_margin'] for i in items]
    result=aligned_comparison(items,24,reference_subject_ratio([129,136]))
    assert result['bottom_padding_relaxed']
    assert result['bottom_margins'][1]<12
    assert [i['bottom_margin'] for i in items]==margins
    for original,placed,w,h in zip(items,result['photos'],[804,805],[1072,1073]):
        a,b,c,d,tx,ty=placed['matrix']
        assert a==pytest.approx(d) and b==c==0
        assert placed['feet_y']==pytest.approx(result['baseline_y'])
        assert (placed['feet_y']-placed['head_y'])/placed['height_cm']==pytest.approx(result['pixels_per_cm'])
        rect=original['rect']
        for x,y in corners([rect.x,rect.y,rect.x+rect.width,rect.y+rect.height]):
            assert -1e-6<=(x-tx)/a<=w+1e-6
            assert -1e-6<=(y-ty)/a<=h+1e-6
        left,top,right,bottom=placed['protected_bounds_canvas']
        assert rect.x<=left<right<=rect.x+rect.width
        assert rect.y<=top<bottom<=rect.y+rect.height+1e-6


def test_visible_person_cut_at_original_bottom_can_touch_frame_edge():
    # The doctor reaches the source bottom. Do not demand missing floor below it.
    photos=[{'head':[729,494],'feet':1528,'feetX':731,'people':[530,494,951,1528]},
            {'head':[563,747],'feet':1684,'feetX':550,'people':[407,467,978,1706]}]
    items=[]
    for p,w,h,x,cm in zip(photos,[1280,1279],[1707,1706],[85,643],[137.4,143.6]):
        g=prepare_geometry(p,w,h)
        items.append(dict(**g,rect=Rect(x=x,y=530,width=514,height=949),height_cm=cm,
                          matrix=[1,0,0,1,0,0],annotation_margins={'left':110,'right':110,'top':70}))
    assert items[0]['bottom_margin']==12
    assert items[1]['bottom_margin']==0
    result=aligned_comparison(items,24,.65)
    assert result['photos'][0]['feet_y']==pytest.approx(result['photos'][1]['feet_y'])
    for original,placed in zip(items,result['photos']):
        assert (placed['feet_y']-placed['head_y'])/placed['height_cm']==pytest.approx(result['pixels_per_cm'])
        assert placed['frame_covered']
    assert result['photos'][1]['protected_bounds_canvas'][3]==pytest.approx(1479)


def floor_conflict(*, torso=None, right_floor=0, upright=None):
    first = {'head':[600,550], 'feet':1300, 'feetX':600, 'people':[425,300,850,1480]}
    if torso is not None:
        first['protectedTorsoBottom'] = torso
    if upright is not None:
        first['upright'] = upright
    second = {'head':[600,650], 'feet':1500-right_floor, 'feetX':600, 'people':[480,650,720,1500-right_floor]}
    return [dict(prepare_geometry(p,1200,1500), rect=Rect(x=x,y=100,width=500,height=900),
                 height_cm=140, matrix=[1,0,0,1,0,0], annotation_margins={'left':110,'right':110,'top':70})
            for p,x in zip((first,second),(0,600))]


@pytest.mark.parametrize('rotate', [False, True])
def test_only_other_side_floor_conflict_can_relax_doctor_shoes(rotate):
    items = floor_conflict(upright=[[900,200],[934,1300]] if rotate else None, right_floor=22 if rotate else 0)
    result = aligned_comparison(items,24,.84)
    assert result['doctor_bottom_relaxed']
    assert result['photos'][0]['bottom_below_feet_clipped_px'] > 20
    assert result['photos'][1]['bottom_below_feet_clipped_px'] == 0
    for original, placed in zip(items,result['photos']):
        a,b,c,d,tx,ty = placed['matrix']
        scale = math.hypot(a,b)
        assert a == pytest.approx(d) and b == pytest.approx(-c)
        assert placed['feet_y'] == result['baseline_y']
        assert (placed['feet_y']-placed['head_y'])/140 == pytest.approx(result['pixels_per_cm'])
        rect = original['rect']
        assert placed['feet_y'] + (original['safe_bottom_y']-original['feet_y'])*scale <= rect.y+rect.height+1e-5
        assert placed['protected_bounds_canvas'][1] >= rect.y
        for x,y in corners([rect.x,rect.y,rect.x+rect.width,rect.y+rect.height]):
            sx, sy = (d*(x-tx)-c*(y-ty))/scale**2, (-b*(x-tx)+a*(y-ty))/scale**2
            assert -1e-5 <= sx <= 1200+1e-5 and -1e-5 <= sy <= 1500+1e-5


def test_torso_guard_preserves_lower_torso_and_reports_the_baseline_gap():
    with pytest.raises(LayoutError,match=r'左图人物鞋底低于孩子 180px.*右图脚下余量 0px') as error:
        aligned_comparison(floor_conflict(torso=1370), 24, .84)
    conflict = error.value.diagnostics['conflicts'][0]
    assert (conflict['code'],conflict['side'],conflict['other_side']) == ('BASELINE_CONFLICT',1,0)
    assert conflict['gap_px'] > 20


def test_horizontal_failure_has_pixel_diagnostics_even_with_lower_doctor_shoes():
    items = floor_conflict()
    narrow = prepare_geometry({'head':[200,550], 'feet':1300, 'feetX':200, 'people':[25,300,400,1480]},435,1500)
    items[0].update(narrow)
    with pytest.raises(LayoutError,match=r'左图照片[左右]边铺满所需像素不足约 \d') as error:
        aligned_comparison(items,24,.84)
    assert any(c['code']=='SOURCE_COVERAGE' and c['side']==0 and c['gap_px']>0
               for c in error.value.diagnostics['conflicts'])


def test_static_annotation_limit_reports_which_frame_is_too_narrow():
    items = floor_conflict()
    items[1]['annotation_margins'] = {'left':300,'right':300,'top':70}
    with pytest.raises(LayoutError,match='右图照片区域.*100px') as error:
        aligned_comparison(items,24,.84)
    assert error.value.diagnostics['conflicts'][0]['gap_px']==100
