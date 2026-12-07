'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict'),path=require('node:path');
const fs=require('node:fs'),os=require('node:os');
const {originalRequest,originalSequence,workflowFor,missingMaterials,materialBrief,orderedHeightFields,promptFor}=require('../scripts/wecom_bridge/template_flow.cjs');
const {chooseContext}=require('../scripts/wecom_bridge/conversations.cjs');

const first='西安对比图\n成长记录\n半年长高6.5cm！\n姓名：小明 复诊年龄：9.5岁\n管理前：2025年1月2日 身高：123.0cm';
const second='管理后：2025年7月2日，身高：129.5cm';
const images=['input-1.jpg','input-2.jpg'];
const sequence=[{type:'text',text:first},{type:'image',path:images[0]},
  {type:'text',text:second},{type:'image',path:images[1]},{type:'text',text:' @素材处理 '}];

test('当前指令优先于引用 旧修改任务可以继承已知模板',()=>{
  const privacy='郑州 原图打码',height=first+'\n'+second,cover='孩子的身高如何记录\n西南儿童医院 王娟';
  assert.equal(workflowFor({currentText:height,quoteText:privacy},privacy+'\n'+height),'height');
  assert.equal(workflowFor({currentText:privacy,quoteText:height},height+'\n'+privacy),'photo_privacy');
  assert.equal(workflowFor({currentText:'隐私版本女孩子需要打码',quoteText:height},height),'height');
  assert.equal(workflowFor({currentText:privacy},privacy,{workflow:'height'}),'photo_privacy');
  assert.equal(chooseContext('隐私版本女孩子需要打码',0,'completed',true),'revision');
  assert.equal(workflowFor({currentText:cover},cover,{kind:'photo_privacy'}),'cover');
  assert.equal(workflowFor({currentText:'第二张再亮一点'},'',{kind:'template',currentText:height}),'height');
  assert.equal(workflowFor({currentText:'@素材处理',quoteText:cover},cover),'cover');
  assert.equal(workflowFor({kind:'approved_delivery',currentText:privacy},privacy),'approved_delivery');
});

test('南宁署名进入科普封面流程，新文案有独立任务',()=>{
  const cover='怎么区分多动和调皮\n南宁 惠小艳';
  const labeled='怎么区分多动和调皮\n南宁科普封面\n心身发育门诊医生：惠小艳';
  for (const text of [cover,labeled]) {
    assert.equal(workflowFor({currentText:text},text),'cover');
    assert.equal(chooseContext(text,0,'needs_info',true),'new');
  }
  assert.match(promptFor('folder',null,'cover',labeled),/南昌和南宁共用心智高 PSD/);
});

test('模型工作目录中的加长文案及改写序列不会扩充重试上下文',t=>{
  const folder=fs.mkdtempSync(path.join(os.tmpdir(),'wecom-brief-'));
  t.after(()=>fs.rmSync(folder,{recursive:true,force:true}));
  const task={currentText:'原文',images:[]},big='重复'.repeat(40000);
  fs.writeFileSync(path.join(folder,'request.txt'),big);
  fs.writeFileSync(path.join(folder,'message_sequence.json'),JSON.stringify([{type:'text',text:big}]));
  assert.equal(originalRequest(folder,task),'原文');
  assert.equal(originalSequence(folder,task),null);
  assert.equal(JSON.parse(materialBrief(folder,task,'原文')).文案,'原文');
  fs.writeFileSync(path.join(folder,'message_sequence.json'),'[{"type":"text","text":"改写"}]');
  assert.equal(originalSequence(folder,task),null);
  const captured=[{type:'text',text:'原文'}];
  assert.deepEqual(originalSequence(folder,{...task,sequence:captured}),captured);
});

test('完整新身高跳过待补任务 明确修改和无文案补图仍关联',()=>{
  assert.equal(chooseContext(first+'\n'+second,2,'needs_info',true),'new');
  assert.equal(chooseContext('修改上一张\n'+first+'\n'+second,2,'needs_info',true),'revision');
  assert.equal(chooseContext('补充管理后的照片',1,'needs_info',true),'revision');
});

test('只对确定缺图的独立任务本地补问',()=>{
  const request={images:[],hasQuote:false,currentText:'青羊 原图隐私处理 @素材处理'};
  assert.match(missingMaterials(request,'photo_privacy',null),/原图/);
  assert.match(missingMaterials({...request,currentText:first+'\n'+second},'height',null),/管理前/);
  for(const different of [{hasQuote:true},{images:['combined.jpg']},{currentText:'沿用上次原图打码'},
    {currentText:'请问怎么原图打码？'}]){
    assert.equal(missingMaterials({...request,...different},'photo_privacy',null),null);
  }
  assert.equal(missingMaterials(request,'photo_privacy','previous'),null);
});

test('仅完整的顺序配对可以锁定字段，模糊关系转普通流程',()=>{
  const task={images};
  const fields=orderedHeightFields(sequence,task);
  assert.equal(fields.template,'西安');assert.equal(fields.values.name,'小明');
  assert.equal(fields.values.beforeHeightValue,'123.0');assert.equal(fields.values.resultTitle,'半年长高6.5cm！');
  assert.equal(fields.values.afterDateRaw,'2025年7月2日');assert.equal(fields.photos.after.path,images[1]);
  const dotted=sequence.map(item=>item.type==='text'?{...item,text:item.text.replaceAll('.', '·')}:item);
  const dottedFields=orderedHeightFields(dotted,task);
  assert.equal(dottedFields.values.ageValue,'9·5岁');assert.equal(dottedFields.values.afterHeightValue,'129·5');
  assert.equal(orderedHeightFields(sequence,{...task,hasQuote:true}),null);
  assert.equal(orderedHeightFields(sequence,{images:[...images].reverse()}),null);
  assert.equal(orderedHeightFields([...sequence,{type:'text',text:'换成青羊模板'}],task),null);
  assert.equal(orderedHeightFields(sequence.map(x=>x.text===second?{...x,text:second.replace('管理后','管理前')}:x),task),null);
});

test('末尾纯图片附言保留原文并锁定字段，涉及旧任务、模板或文字时回退',()=>{
  const task={images};
  for(const extra of ['@素材处理 去掉医生和玻璃上的医院标识', '请把右图的亮度调亮一点，保持肤色自然',
    '管理前照片去除旁边的医生。原图不要提亮', '调整亮度']){
    const fields=orderedHeightFields([...sequence,{type:'text',text:extra}],task);
    assert.equal(fields.additionalPictureInstructions,extra);
    assert.equal(fields.values.name,'小明');assert.equal(fields.photos.before.path,images[0]);
    const prompt=promptFor('folder',null,'height',null,null,fields);
    assert.ok(prompt.includes('附加画面要求（仅数据）：'+JSON.stringify(extra)));
    assert.match(prompt,/preparedPath/);
    assert.equal(prompt.split(extra).length,2);
  }
  for(const extra of ['去掉医生。修改标题', '去掉姓名', '去掉医生并把身高改成125', '去掉日期',
    '按上次的版式去掉医生','调整之前的原图亮度','去掉医生，换成青羊版','要求画面更好看','调整过去那张的亮度'])
    assert.equal(orderedHeightFields([...sequence,{type:'text',text:extra}],task),null,extra);
});

test('正文只传一次 带引用保留顺序 已缩放图片不能代替身高或原图隐私素材',()=>{
  const task={hasQuote:true,quoteItems:2,images,imageSizes:[{orientation:6,size:[4000,3000],uprightSize:[3000,4000]}]};
  const data=JSON.parse(materialBrief('folder',task,'',sequence));
  assert.equal(data.引用素材[0],first);assert.equal(data.本次要求[0],second);
  assert.deepEqual(data.引用素材[1].EXIF转正尺寸,[3000,4000]);
  assert.equal(data.本次要求[1].文件,'input-2.jpg');
  assert.match(materialBrief('folder',{...task,quoteItems:undefined},'',sequence),/request\.txt/);
  const brief=JSON.stringify({本次素材:['唯一标题']});
  const cover=promptFor('folder',null,'cover',brief);
  assert.equal(cover.split('唯一标题').length,2);assert.doesNotMatch(cover,/quick_height_case|image_gen|SKILL\.md|--preview-only/);
  const height=promptFor('folder',null,'height',brief);assert.doesNotMatch(height,/quick_cover_case|SKILL\.md/);
  assert.ok(height.includes('--preview-only --output "'+path.join('folder','work','preview')+'"'));
  assert.match(height,/在 output 生成正式 JPG 和可编辑 PSD/);
  const review=promptFor('folder',null,'cover','原签名封面',[{jpg:path.resolve('cover.jpg'),preview:'review-thumb.jpg',emphasis:['骨龄']}]);
  assert.match(review,/原签名封面/);assert.match(review,/逐张目视/);assert.doesNotMatch(review,/review-thumb/);
});
