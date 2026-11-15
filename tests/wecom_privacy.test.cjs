'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {isPrivacyTask,privacyPrompt,archivePrivacy}=require('../scripts/wecom_bridge/privacy.cjs');
test('原图隐私独立路由，不抢占身高和封面',()=>{
  for(const text of ['郑州 打码','青羊 原图隐私处理','批量照片打码','给这批照片隐私处理'])assert.equal(isPrivacyTask(text),true);
  for(const text of ['身高照片打码','管理前129cm管理后140cm，隐私版','科普封面加医生照片'])assert.equal(isPrivacyTask(text),false);
  assert.equal(isPrivacyTask('第二张亮一点','photo_privacy'),true);
  assert.equal(isPrivacyTask('修改身高图的隐私版','photo_privacy'),false);
  assert.equal(isPrivacyTask('修改原图打码，管理前的也处理'),true);
});
test('原图流程要求PhotoCraft、原尺寸、逐张复查和禁止重绘',()=>{
  const prompt=privacyPrompt('C:/task',null);
  for(const term of ['PhotoCraft','原图隐私处理说明.md','visualReview','verify-report','原尺寸','不得覆盖原图'])assert.ok(prompt.includes(term));
});
test('未验收或输出列表不一致不能归档',async t=>{
  const folder=fs.mkdtempSync(path.join(os.tmpdir(),'privacy-test-'));t.after(()=>fs.rmSync(folder,{recursive:true,force:true}));
  const out=path.join(folder,'output');fs.mkdirSync(out);
  const file={real:path.join(out,'one.jpg'),bytes:Buffer.from('image')};
  const args={folder,files:[file],archiveRoot:path.join(folder,'archive')};
  await assert.rejects(archivePrivacy({...args,verifyImpl:async()=>({verified:false,images:[file.real]})}),/REVIEW_REQUIRED/);
  await assert.rejects(archivePrivacy({...args,verifyImpl:async()=>({verified:true,images:[]})}),/REVIEW_REQUIRED/);
  assert.equal(fs.existsSync(args.archiveRoot),false);
});
test('验证后独立归档，恢复不覆盖不同内容或重复生成',async t=>{
  const folder=fs.mkdtempSync(path.join(os.tmpdir(),'privacy-test-'));t.after(()=>fs.rmSync(folder,{recursive:true,force:true}));
  const out=path.join(folder,'output');fs.mkdirSync(out);
  const file={real:path.join(out,'one.jpg'),bytes:Buffer.from('image')};
  const args={folder,files:[file],archiveRoot:path.join(folder,'archive'),verifyImpl:async()=>({verified:true,images:[file.real]})};
  const result=await archivePrivacy(args);
  assert.equal(fs.readFileSync(result[0],'utf8'),'image');
  assert.deepEqual(await archivePrivacy(args),result);
  fs.writeFileSync(result[0],'user-edited');
  await assert.rejects(archivePrivacy(args),/ARCHIVE_CONFLICT/);
  assert.equal(fs.readFileSync(result[0],'utf8'),'user-edited');
});
