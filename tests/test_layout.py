import pytest
from app.layout import LayoutError, fit_text, comparison_transforms
from app.models import Rect, TextField


class TextEngine:
    def __init__(self):
        self.text, self.size = '原文', 20
    def command(self, name, **kwargs):
        if name == 'type.edit':
            self.text = kwargs['text']
        if name == 'type.setStyle' and 'size' in kwargs:
            self.size = kwargs['size']
        return {'text': self.text, 'bounds': [0,0,len(self.text)*self.size,self.size],
                'runs': [{'start':0,'end':len(self.text),'style':{'size_pt':self.size}}],
                'lines': [{'end':len(self.text)}]}


def test_text_shrinks_without_deleting_and_rejects_overflow():
    field = TextField(key='title',label='标题',layer_id=1,rect=Rect(x=0,y=0,width=100,height=30),min_size=10,max_size=20)
    engine = TextEngine()
    result = fit_text(engine,field,'完整文字六个字')
    assert result['size'] < 20 and engine.text == '完整文字六个字'
    long_text = '重要内容不可静默删除' * 20
    with pytest.raises(LayoutError, match='没有删减内容'):
        fit_text(engine,field,long_text)
    assert engine.text == long_text


def test_already_edited_height_text_resizes_each_run_and_preserves_unaligned_origin():
    field = TextField(key='age',label='年龄',layer_id=8,rect=Rect(x=0,y=0,width=95,height=40),min_size=10,max_size=40)
    text = '初诊年龄9岁'

    class MixedText:
        sizes = {(0,4):12, (4,len(text)):32}

        def command(self, name, **kwargs):
            assert name in ('type.setStyle','type.info') and kwargs['layer']==field.layer_id
            if name=='type.setStyle':
                assert set(kwargs)=={'layer','range','size'}
                self.sizes[tuple(kwargs['range'])] = kwargs['size']
            return {'text':text, 'bounds':[200,0,200+sum((b-a)*s for (a,b),s in self.sizes.items()),max(self.sizes.values())],
                    'runs':[{'start':a,'end':b,'style':{'size_pt':s}} for (a,b),s in self.sizes.items()],
                    'lines':[{'end':len(text)}]}

    engine = MixedText()
    info = engine.command('type.info',layer=8)
    result = fit_text(engine,field,text,edited=info,positioned=False)
    assert result['text']==text and result['bounds'][0]==200
    assert result['bounds'][2]-result['bounds'][0] <= field.rect.width+2
    assert engine.sizes[(0,4)]/engine.sizes[(4,len(text))] == pytest.approx(12/32)
    assert engine.sizes[(4,len(text))] < 32


def test_comparison_scales_whole_photos_to_one_ground_and_cm_ratio():
    items = [dict(rect=Rect(x=88,y=651,width=615,height=1092),width=642,height=825,
                  matrix=[1.3236,0,0,1.3236,-29.3,651],head_x=415,head_y=375,feet_y=788,height_cm=101.9),
             dict(rect=Rect(x=746,y=651,width=615,height=1092),width=2160,height=2880,
                  matrix=[.37916,0,0,.37916,644,651],head_x=1320,head_y=1325,feet_y=2796,height_cm=107.4)]
    result = comparison_transforms(items)
    before,after = result['photos']
    assert before['feet_y'] == after['feet_y'] == result['baseline_y']
    assert after['head_y'] < before['head_y']
    assert before['head_y']-after['head_y'] == pytest.approx(5.5*result['pixels_per_cm'])
    assert (after['feet_y']-after['head_y'])/(before['feet_y']-before['head_y']) == pytest.approx(107.4/101.9)
    for original,aligned in zip(items,result['photos']):
        a,b,c,d,x,y = aligned['matrix']
        rect = original['rect']
        assert a==d and b==c==0
        left,top,right,bottom = aligned['protected_bounds_canvas']
        assert left >= rect.x-1e-6 and top >= rect.y-1e-6
        assert right <= rect.x+rect.width+1e-6 and bottom <= rect.y+rect.height+1e-6


@pytest.mark.parametrize('slot_height', [949,1092])
def test_height_subject_fills_eighty_percent_without_equalizing_heights(slot_height):
    items = [dict(rect=Rect(x=x,y=100,width=515,height=slot_height),width=2400,height=3000,
                  matrix=[slot_height/3000,0,0,slot_height/3000,x,100],head_x=1200,head_y=2100,feet_y=2900,height_cm=cm,
                  protected_bounds=[1000,2100,1400,2900])
             for x,cm in ((0,128),(600,149.6))]
    result = comparison_transforms(items)
    before,after = result['photos']
    assert after['subject_height_ratio'] == pytest.approx(.8)
    assert before['subject_height_ratio'] == pytest.approx(.8*128/149.6)
    assert before['feet_y'] == after['feet_y']
    assert (before['feet_y']-before['head_y'])/(after['feet_y']-after['head_y']) == pytest.approx(128/149.6)
    assert after['matrix'][0] > items[1]['matrix'][0]*1.8
    for original,aligned in zip(items,result['photos']):
        assert aligned['head_y'] > original['rect'].y
        assert aligned['matrix'][0] == aligned['matrix'][3]
        original['matrix'] = aligned['matrix']
    repeated = comparison_transforms(items)
    assert repeated['pixels_per_cm'] == pytest.approx(result['pixels_per_cm'])
    for previous,current in zip(result['photos'],repeated['photos']):
        assert current['matrix'] == pytest.approx(previous['matrix'])


@pytest.mark.parametrize('protected', [[100,100,1050,1750], [0,0,1200,1800]])
def test_doctor_and_child_stay_complete_even_when_child_cannot_fill_eighty_percent(protected):
    items = [dict(rect=Rect(x=x,y=100,width=600,height=1000),width=1200,height=1800,
                  matrix=[.55,0,0,.55,x,100],head_x=900,head_y=900,feet_y=1700,height_cm=cm,
                  protected_bounds=protected,annotation_margins={'left':130,'right':130,'top':80})
             for x,cm in ((0,100),(650,110))]
    result = comparison_transforms(items)
    before,after = result['photos']
    assert before['feet_y'] == after['feet_y']
    assert after['subject_height_ratio'] < .8
    assert (before['feet_y']-before['head_y'])/(after['feet_y']-after['head_y']) == pytest.approx(100/110)
    for original,aligned in zip(items,result['photos']):
        rect=original['rect']
        left,top,right,bottom=aligned['protected_bounds_canvas']
        assert left >= rect.x+12-1e-6 and right <= rect.x+rect.width-12+1e-6
        assert top >= rect.y+12-1e-6 and bottom <= rect.y+rect.height-12+1e-6
        assert aligned['head_x']-130 >= rect.x-1e-6
        assert aligned['head_x']+130 <= rect.x+rect.width+1e-6
        assert aligned['head_y']-80 >= rect.y-1e-6
