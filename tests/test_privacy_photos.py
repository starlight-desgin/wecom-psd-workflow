import unittest, tempfile, json, shutil
import pytest
from pathlib import Path
from unittest.mock import patch
from PIL import Image, ImageDraw, ImageChops
from scripts.privacy_photos import fit_subject, mask_for, polygon, exposure, verify_report, digest, sticker_layout, render


def test_campus_avatar_uses_configured_directory_or_existing_default(tmp_path, monkeypatch):
    from app.config import write_json
    from scripts import privacy_photos

    root = tmp_path/'data'
    monkeypatch.setenv('PSD_STUDIO_DATA',str(root))
    fallback = tmp_path/'original'
    custom = root/'configured'
    monkeypatch.setattr(privacy_photos,'ASSETS',fallback)
    for folder in (fallback,custom):
        folder.mkdir(parents=True)
        icon = Image.new('RGBA',(12,12))
        icon.putpixel((5,6),(0,0,0,255))
        icon.save(folder/'郑州.png')
    assert privacy_photos.asset_for('郑州')==fallback/'郑州.png'
    write_json(root/'settings.json',{'privacy_assets_dir':'configured'})
    assert privacy_photos.asset_for('郑州')==custom/'郑州.png'


def test_report_review_replacement_failure_preserves_complete_existing_json(tmp_path, monkeypatch):
    from app import config
    from scripts import privacy_photos

    source = tmp_path/'source.jpg'
    Image.new('RGB',(32,48)).save(source)
    output = tmp_path/'output'; output.mkdir()
    product = output/'review.jpg'
    shutil.copyfile(source,product)
    monkeypatch.setattr(privacy_photos,'asset_for',lambda _:source)
    report = output/'privacy-report.json'
    sha = digest(source)
    payload = {'kind':'photo_privacy','version':1,'campus':'郑州','avatarSha256':sha,'photos':[{
        'input':str(source),'inputSha256':sha,'output':str(product),'outputSha256':sha,
        'size':[32,48],'visualReview':'pending','alphaCoverageChecked':True}]}
    config.write_json(report,payload)
    def busy(*args):
        raise PermissionError('fixture')
    monkeypatch.setattr(config.os,'replace',busy)
    with pytest.raises(PermissionError):
        verify_report(report,[source],reviewed=True)
    assert json.loads(report.read_text(encoding='utf-8'))==payload
    assert set(output.iterdir())=={report,product}

class PrivacyGeometryTests(unittest.TestCase):
    def setUp(self):
        self.alpha=Image.new('L',(180,120),0)
        ImageDraw.Draw(self.alpha).ellipse((0,0,179,119),fill=255)
    def subject(self,face,**extra):
        return {'id':'person','face':face,**extra}
    def test_alpha_not_just_rectangle_covers_face(self):
        f=fit_subject(self.subject([80,80,110,120]),(240,240),self.alpha)
        face=mask_for(polygon([80,80,110,120],(240,240)),(240,240),2)
        uncovered=ImageChops.multiply(face,f['alpha'].point(lambda a:255 if a<250 else 0))
        self.assertIsNone(uncovered.getbbox())
        self.assertAlmostEqual(f['width']/f['height'],1.5)
    def test_distant_face_gets_smaller_avatar(self):
        near=fit_subject(self.subject([70,80,120,140]),(240,240),self.alpha)
        far=fit_subject(self.subject([70,80,80,92]),(240,240),self.alpha)
        self.assertGreater(near['width'],far['width']*3)
    def test_foreground_cannot_reveal_face(self):
        with self.assertRaisesRegex(ValueError,'露出受保护'):
            fit_subject(self.subject([80,80,110,120],foreground=[[[90,80],[120,80],[125,90],[120,120],[90,120]]]),(240,240),self.alpha)
    def test_rectangular_hole_rejected(self):
        with self.assertRaisesRegex(ValueError,'矩形'):
            fit_subject(self.subject([80,80,110,120],foreground=[[[1,1],[10,1],[10,10],[1,10]]]),(240,240),self.alpha)
    def test_precise_front_contour_is_removed(self):
        f=fit_subject(self.subject([80,80,110,120],foreground=[[[35,90],[60,80],[65,90],[64,130],[35,130]]]),(240,240),self.alpha)
        self.assertEqual(f['alpha'].getpixel((60,100)),0)
    def test_bad_locations_rejected(self):
        for value in [[1,1,0,2],[-1,0,5,5],[0,0,float('nan'),5]]:
            with self.assertRaises(ValueError):polygon(value,(240,240))

class PrivacyReportTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.source=self.root/'source.jpg'; Image.new('RGB',(32,48),'white').save(self.source)
        self.avatar=self.root/'avatar.png'; Image.new('RGBA',(20,20),(1,2,3,255)).save(self.avatar)
        self.out=self.root/'output'; self.out.mkdir()
        self.image=self.out/'one.jpg'; shutil.copy2(self.source,self.image)
        self.report=self.out/'privacy-report.json'
        self.data={'version':1,'kind':'photo_privacy','campus':'郑州','avatarSha256':digest(self.avatar),
            'photos':[{'input':str(self.source),'inputSha256':digest(self.source),
                       'output':str(self.image),'outputSha256':digest(self.image),
                       'size':[32,48],'visualReview':'passed','reviewNote':'fixture','alphaCoverageChecked':True}]}
        self.patcher=patch('scripts.privacy_photos.asset_for',return_value=self.avatar)
        self.patcher.start(); self.addCleanup(self.patcher.stop)
    def check(self):
        self.report.write_text(json.dumps(self.data),encoding='utf8')
        return verify_report(self.report,[self.source])
    def test_valid_report_requires_actual_files(self):
        self.assertTrue(self.check()['verified'])
    def test_pending_review_rejected(self):
        self.data['photos'][0]['visualReview']='pending'
        with self.assertRaisesRegex(ValueError,'视觉复查'):self.check()
    def test_explicit_review_is_saved_only_after_all_checks_pass(self):
        row=self.data['photos'][0]
        row.update(visualReview='pending',reviewNote='')
        original=json.dumps(self.data,ensure_ascii=False)
        self.report.write_text(original,encoding='utf8')
        other=self.root/'other.jpg'
        Image.new('RGB',(32,48),'red').save(other)
        with self.assertRaisesRegex(ValueError,'漏处理'):
            verify_report(self.report,[other],reviewed=True)
        self.assertEqual(self.report.read_text(encoding='utf8'),original)
        self.assertTrue(verify_report(self.report,[self.source],reviewed=True)['verified'])
        self.assertTrue(verify_report(self.report,[self.source])['verified'])
    def test_modified_output_rejected(self):
        Image.new('RGB',(32,48),'black').save(self.image)
        with self.assertRaisesRegex(ValueError,'哈希或尺寸'):self.check()
    def test_missing_batch_input_rejected(self):
        other=self.root/'second.jpg'; Image.new('RGB',(32,48),'red').save(other)
        self.check()
        with self.assertRaisesRegex(ValueError,'漏处理'):verify_report(self.report,[self.source,other])

def test_nearby_heads_require_complete_opaque_coverage():
    alpha=Image.new('L',(100,100),252)
    size=(280,220)
    near={'id':'near','face':[90,60,150,120]}
    inside={'id':'inside','face':[72,72,80,84]}
    partial={'id':'partial','face':[62,70,72,84]}
    def by_id(subjects):
        return {entry['id']:entry['coveredBy'] for entry in sticker_layout(subjects,size,alpha)}
    assert by_id([near,inside])=={'inside':['near'],'near':[]}
    assert by_id([near,partial])=={'partial':[],'near':[]}
    cutout=[[68,68],[82,68],[85,77],[84,89],[69,90]]
    assert by_id([{**near,'foreground':[cutout]},inside])['inside']==[]
    # A transparent wing is not protection, even inside the sticker rectangle.
    for opacity in [249,0]:
        ImageDraw.Draw(alpha).rectangle((0,28,15,53),fill=opacity)
        assert by_id([near,inside])['inside']==[]

def test_scene_meter_preserves_bright_subject_and_limits_backlight_correction(tmp_path):
    bright=tmp_path/'bright.png'
    dark=tmp_path/'dark.png'
    for file,center,edge in [(bright,210,42),(dark,70,230)]:
        im=Image.new('RGB',(200,200),(edge,)*3)
        ImageDraw.Draw(im).rectangle((38,30,162,170),fill=(center,)*3)
        im.save(file)
    assert exposure(bright)==1
    gamma=exposure(dark)
    assert 1<gamma<=1.5
    assert 255*(230/255)**(1/gamma)<=237.1
    transparent=tmp_path/'transparent.png'
    im=Image.new('RGBA',(120,120),(0,0,0,0))
    ImageDraw.Draw(im).rectangle((50,50,70,70),fill=(190,190,190,255))
    im.save(transparent)
    assert exposure(transparent)==1
    assert exposure(dark,1.1)==1.1

def test_actual_photocraft_privacy_render_meters_each_original_and_protects_every_head(tmp_path,monkeypatch):
    import pytest
    from types import SimpleNamespace
    from app.config import DEFAULT_ENGINE, ROOT
    config=ROOT/'data/settings.json'
    engine=json.loads(config.read_text(encoding='utf8')).get('engine_path',str(DEFAULT_ENGINE)) if config.is_file() else str(DEFAULT_ENGINE)
    if not Path(engine).is_file():
        pytest.skip('本机未安装 PhotoCraft')
    monkeypatch.setattr('scripts.privacy_photos.Settings',lambda:SimpleNamespace(values={'engine_path':engine}))
    sticker=tmp_path/'sticker.png'
    logo=Image.new('RGBA',(120,100),(0,0,0,0))
    ImageDraw.Draw(logo).ellipse((0,0,119,99),fill=(32,125,240,255))
    logo.save(sticker)
    monkeypatch.setattr('scripts.privacy_photos.asset_for',lambda campus:sticker)
    size=(320,240)
    heads=[[80,45,155,130],[108,72,118,82],[118,76,130,88],[129,75,142,88],[240,60,255,79]]
    photos=[]
    originals=[]
    for index,gray in enumerate((60,195,62)):
        file=tmp_path/('scene'+str(index)+'.png')
        Image.new('RGB',size,(gray,)*3).save(file)
        photos.append({'path':str(file),'heads':heads})
        originals.append(digest(file))
    photos[2]['autoBrighten']=False
    out,work=tmp_path/'out',tmp_path/'work'
    result=render({'version':1,'campus':'通用','photos':photos},out,work)
    report=json.loads(Path(result['report']).read_text(encoding='utf8'))
    field_levels=[]
    for index,row in enumerate(report['photos']):
        assert row['stickerCount']==2 and len(row['subjects'])==5
        assert len([s for s in row['subjects'] if s['coveredBy']])==3
        assert digest(photos[index]['path'])==originals[index]
        with Image.open(row['output']) as im:
            assert im.size==size
            field_levels.append(im.getpixel((10,210))[0])
            red,_,blue=im.convert('RGB').split()
            missing=ImageChops.subtract(blue,red).point(lambda d:255 if d<100 else 0)
            for entry in row['subjects']:
                area=mask_for([tuple(p) for p in entry['points']],size,entry['margin'])
                assert ImageChops.multiply(area,missing).getbbox() is None,entry['id']
    assert field_levels[0]>=80 and abs(field_levels[1]-195)<=1 and abs(field_levels[2]-62)<=1
    assert len(result['crowdReview'])==3
    for region in result['crowdReview']:
        for role in ('source','result'):
            file=Path(region[role])
            assert file.is_relative_to(work) and str(file) not in result['images']
            with Image.open(file) as im:
                assert list(im.size)==region['rect'][2:]
    assert sorted(p.suffix for p in out.iterdir())==['.jpg','.jpg','.jpg','.json']

if __name__=='__main__':unittest.main()
