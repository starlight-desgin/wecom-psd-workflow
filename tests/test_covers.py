import pytest
from app.covers import display_title, signed_cover_items
from app.cover_renderer import validate_cover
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


def test_shared_cover_matches_same_name_by_campus_and_rejects_cross_campus(templates):
    saved = Mapping.model_validate_json(templates[1]['mapping_json']).model_dump()
    options = saved['video_cover']
    options['aliases'] += ['南宁', '南宁心智高']
    options['doctors'] = [
        {'name':'王海浪', 'campus':'南昌', 'layer_id':5},
        {'name':'王海浪', 'campus':'南宁', 'layer_id':6},
        {'name':'惠小艳', 'campus':'南宁', 'layer_id':7},
    ]
    mapping = Mapping.model_validate(saved)
    catalog = dict.fromkeys(('南昌', '南宁'), mapping.video_cover)
    title = '怎么判断孩子有没有多动症'
    for campus, doctor, layer in [('南宁', '惠小艳', 7), ('南宁', '王海浪', 6), ('南昌', '王海浪', 5)]:
        [item] = signed_cover_items(f'{campus}科普视频封面：{title}\n{campus}心智高 {doctor}', catalog)
        assert item['template'] == campus
        assert validate_cover(mapping, item, item['emphasis'])[0].layer_id == layer
    assert signed_cover_items(f'{title}\n南昌心智高 惠小艳', catalog) is None
    assert signed_cover_items(f'南昌科普封面：{title}\n南宁心智高 惠小艳', catalog) is None
    assert signed_cover_items(f'{title}\n心智高 王海浪', catalog) is None
    wrong = dict(template='南昌', title=title, doctor='惠小艳')
    with pytest.raises(ValueError, match='核对姓名和院区'):
        validate_cover(mapping, wrong, ['多动症'])


def test_section_breaks_and_repeated_signatures_keep_exact_cover_order(templates):
    catalog = {key: Mapping.model_validate_json(row['mapping_json']).video_cover
               for key,row in zip(('武侯','南昌'),templates)}
    first = '孩子出现分泌性中耳炎后怎么照顾'
    second = '怎么识别孩子频繁眨眼的信号'
    sign = '西南儿童医院 刘海波'
    for message in [f'{first}\n\n{second}\n{sign}', f'{first} {sign}\r\n \r\n{second} {sign}',
                    f'武侯科普封面：\n1.{first}\n{sign}\n2.{second} {sign}',
                    f'武侯科普封面：1.{first}\n2.{second}\n{sign}']:
        items = signed_cover_items(message,catalog)
        assert [i['title'] for i in items] == [first,second]
        assert [i['emphasis'] for i in items] == [['分泌性中耳炎'],['频繁眨眼']]
        assert all(i['doctor']=='刘海波' and i['template']=='武侯' for i in items)
    for message in [f'{first}\n{second}\n{sign}', f'{first}\n续接的标题\n\n{second}\n{sign}',
                    f'南昌科普封面：\n1.{first}\n{sign}',
                    f'1.{first}\n{sign}\n2.{second}\n西南儿童医院 王强',
                    f'1.{first}\n3.{second}\n{sign}', f'{first}\n\n{second} 换行居中\n{sign}']:
        assert signed_cover_items(message,catalog) is None


def test_additional_cover_topics_obey_the_yellow_budget_and_20_item_cap(templates):
    catalog = {'南昌': Mapping.model_validate_json(templates[1]['mapping_json']).video_cover}
    signature = '南昌心智高 马春伟'
    for topic in ('食物不耐受','特应性皮炎','生长落后','声音嘶哑','清嗓子','气血','A娃','拖拉','忌口','用药'):
        title = '家长想知道孩子'+topic+'时该怎么做'
        assert signed_cover_items(f'{title}\n{signature}',catalog)[0]['emphasis'] == [topic]
    # "特应性皮炎" is too long here and no smaller approved topic is in the text.
    assert signed_cover_items('特应性皮炎怎么办\n'+signature,catalog) is None
    title = '这些孩子反复起荨麻疹应该怎么办'
    assert len(signed_cover_items('\n\n'.join([title]*20)+'\n'+signature,catalog)) == 20
    assert signed_cover_items('\n\n'.join([title]*21)+'\n'+signature,catalog) is None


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
