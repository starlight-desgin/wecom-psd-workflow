import pytest
from app.covers import display_title, signed_cover_items
from app.layout import LayoutError, compact, wrap_cover_title, validate_mapping, emphasis_ranges
from app.models import Mapping


def template(identifier, hospital, aliases, names):
    fields = [dict(key=k,label=k,layer_id=i+1,rect=dict(x=0,y=0,width=100,height=100))
              for i,k in enumerate(['title','doctor','affiliation'])]
    m=Mapping.model_validate(dict(texts=fields,video_cover=dict(hospital=hospital,aliases=aliases,
        doctor_group_id=4,doctors=[dict(name=n,layer_id=5+i) for i,n in enumerate(names)])))
    return dict(id=identifier,name=hospital,mapping_json=m.model_dump_json()),m


@pytest.fixture
def templates():
    w,_=template('a'*32,'西南儿童医院',['西南儿童医院','西南儿童','武侯'],['刘海波','王强','文静'])
    n,_=template('b'*32,'心智高儿童专科',['心智高','南昌','南昌心智高'],['马春伟','王海浪','陈聪'])
    return [w,n]


def test_cover_comma_removal_preserves_copy_coverage_and_keyword_ranges(templates):
    m=Mapping.model_validate_json(templates[1]['mapping_json'])
    original='性早熟不是提前长高，是提前停止长高\n生长发育科门诊医生 马春伟'
    title=display_title('性早熟不是提前长高，\n是提前停止长高')
    assert '，' not in title and ',' not in title
    ranges=emphasis_ranges(title,['停止长高'])
    assert title[slice(*ranges[0])]=='停止长高'
    with pytest.raises(LayoutError,match='45%'): emphasis_ranges(title,[display_title(original.splitlines()[0])])
    with pytest.raises(LayoutError,match='来自当前标题'): emphasis_ranges(title,['提前治疗'])


def test_headlines_remove_all_punctuation_and_preserve_numeric_meaning():
    source = '孩子长高，需关注：饮食、运动（每天）？真的！内部.句号,保留。'
    assert display_title(source) == '孩子长高需关注饮食运动每天真的内部句号保留'
    assert display_title('“3–5岁”增长6.5cm！') == '3–5岁增长6.5cm'
    assert display_title('2025/3/9：-1.5％') == '2025/3/9-1.5％'
    assert display_title('上午8:30，比例1:10') == '上午8:30比例1:10'
    assert display_title('1,000.5％，长高.5cm/年') == '1,000.5％长高.5cm/年'
    assert display_title('标题，\n保留换行？') == '标题\n保留换行'
    assert display_title('。？！') == ''
    assert display_title('注意3/4这个数字') == '注意3/4这个数字'


@pytest.mark.parametrize('source', ['3.30cm', '3．30cm', '3点30cm', '3·30cm'])
def test_template_decimal_is_preserved_through_headline_wrapping_and_emphasis(source):
    title = display_title('注意这点·长高' + source + '以后的变化！')
    assert title == '注意这点长高' + source + '以后的变化'
    wrapped = wrap_cover_title(title)
    assert source in wrapped
    assert display_title(wrapped) == wrapped
    start, end = emphasis_ranges(wrapped, [source])[0]
    assert wrapped[start:end] == source
    assert display_title('早上8点30分，注意这一点') == '早上8点30分注意这一点'


def test_signed_covers_require_exact_signature_and_unambiguous_copy(templates):
    catalog = {key: Mapping.model_validate_json(row['mapping_json']).video_cover
               for key, row in zip(('武侯', '南昌'), templates)}
    def parse(text):
        return signed_cover_items(text, catalog)
    one = parse('标题：骨龄和实际年龄有什么关系？\n西南儿童医院\u00a0文静 @素材处理')
    assert one == [dict(template='武侯', title='骨龄和实际年龄有什么关系？', doctor='文静',
                        affiliation='西南儿童医院', emphasis=['骨龄'])]
    two = parse('1、孩子长高有哪些信号\n2、家长怎么判断孩子性早熟\n南昌心智高 马春伟')
    assert len(two) == 2 and two[1]['template'] == '南昌'
    for request in ('孩子的骨龄怎么看\n西南儿童医院 高文静', '孩子的骨龄怎么看\n南宁心智高 马春伟',
                    '孩子的骨龄怎么看\n心智高 马春伟', '两个问题\n孩子的骨龄怎么看\n西南儿童医院 文静',
                    '帮我把上一张改成骨龄\n西南儿童医院 文静', '孩子的骨龄怎么看\n西南儿童医院 王强 文静'):
        assert parse(request) is None


@pytest.mark.parametrize('title',[
    '不要把孩子养得太干净了','真正的快乐教育不是不给压力，也不是不看重成绩',
    '性早熟不是提前长高，是提前停止长高','男孩性早熟信号，关注孩子发育情况'])
def test_cover_wrapping_preserves_all_characters_and_punctuation(title):
    assert compact(wrap_cover_title(title))==compact(title)
    assert 2<=len(wrap_cover_title(title).splitlines())<=3


def test_doctor_layers_must_belong_to_the_configured_group(templates):
    m=Mapping.model_validate_json(templates[0]['mapping_json'])
    doc={'width':100,'height':100,'layers':[{'id':i,'kind':'Type'} for i in (1,2,3)]+[{'id':4,'kind':'Group','children':[]}]+[{'id':i,'kind':'Pixel'} for i in (5,6,7)]}
    with pytest.raises(ValueError,match='不在配置'): validate_mapping(m,doc)
