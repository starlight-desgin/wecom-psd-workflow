'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const c = require('../scripts/wecom_bridge/conversations.cjs');

test('带新图的隐私处理请求独立于待补素材的旧任务，明确续作仍关联', () => {
  assert.equal(c.chooseContext('郑州，原图隐私处理  @素材处理 ',1,'needs_info',true),'new');
  assert.equal(c.chooseContext('郑州，原图隐私处理，适度调整亮度',2,'needs_info',true),'new');
  assert.equal(c.chooseContext('继续上一张的原图隐私处理，这张是补充照片',1,'needs_info',true),'revision');
  assert.equal(c.chooseContext('沿用上条要求，原图隐私处理',1,'completed',true),'revision');
  assert.equal(c.chooseContext('补充原图，打码位置改一下',1,'needs_info',true),'revision');
  assert.equal(c.chooseContext('',1,'needs_info',true),'revision');
});

test('任务关联按群和发送人隔离，后续任务可更新并保持原任务', t => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'wecom-context-test-'));
  t.after(() => fs.rmSync(dir, {recursive:true,force:true}));
  const a = c.senderKey('group', 'sender-a'), b = c.senderKey('group', 'sender-b');
  const first = path.join(dir, 'a'.repeat(64)), second = path.join(dir, 'b'.repeat(64));
  for (const item of [first,second]) { fs.mkdirSync(item); fs.writeFileSync(path.join(item,'request.txt'),'test'); }
  assert.equal(c.loadPrevious(dir, a), null);
  c.savePrevious(dir,a,first);
  assert.equal(c.loadPrevious(dir,a),first);
  assert.equal(c.loadPrevious(dir,b),null);
  c.savePrevious(dir,a,second);
  assert.equal(c.loadPrevious(dir,a),second);
  assert.equal(fs.existsSync(path.join(first,'request.txt')),true);
  assert.notEqual(c.senderKey('other-group','sender-a'),a);
});

test('调整请求与补充原因的处理', () => {
  assert.equal(c.isRevision('把刚才年龄改为13岁'),true);
  assert.equal(c.isRevision('重新生成上一张'),true);
  assert.equal(c.isRevision('制作西安身高案例'),false);
  assert.equal(c.safeReason('请核对\n<@all>日期'), '请核对 ＠all日期');
  assert.match(c.safeReason(''),/素材信息不足/);
});

test('补发旧任务不回退发送人的最新调整目标', t => {
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'wecom-recovery-context-'));
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));
  const key=c.senderKey('g','s'),older=path.join(dir,'a'.repeat(64)),newer=path.join(dir,'b'.repeat(64));
  for(const [folder,receivedAt] of [[older,'2026-10-31T01:00:00Z'],[newer,'2026-10-31T02:00:00Z']]){
    fs.mkdirSync(folder);fs.writeFileSync(path.join(folder,'request.txt'),'test');
    fs.writeFileSync(path.join(folder,'task.json'),JSON.stringify({key,receivedAt}));
  }
  c.savePrevious(dir,key,newer);c.savePrevious(dir,key,older);
  assert.equal(c.loadPrevious(dir,key),newer);
});

test('没有制作关键词的医院署名封面是新任务，补充与修改关联原任务', () => {
  const cover='怎么监测孩子的生长情况\n西南儿童医院 孟凡刚@素材处理';
  assert.equal(c.chooseContext(cover,0,null,false),'new');
  assert.equal(c.chooseContext(cover,0,'completed',true),'new');
  assert.equal(c.chooseContext('把标题改为关注孩子成长',0,'completed',true),'revision');
  assert.equal(c.chooseContext('白色上衣是管理前，黑色上衣是管理后',0,'needs_info',true),'revision');
  assert.equal(c.chooseContext('把上次标题改为关注成长',0,null,false),'missing');
});

test('Windows 短暂占用发送人指针时自动重试原子替换', {skip:process.platform!=='win32'}, t=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'wecom-context-busy-'));
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));
  const job=path.join(dir,'a'.repeat(64)),key=c.senderKey('g','s');
  fs.mkdirSync(job);fs.writeFileSync(path.join(job,'request.txt'),'fixture');
  const rename=fs.renameSync;let calls=0;
  t.mock.method(fs,'renameSync',(source,target)=>{
    if(++calls===1)throw Object.assign(Error('sharing violation'),{code:'EBUSY'});
    return rename(source,target);
  });
  c.savePrevious(dir,key,job);
  assert.equal(calls,2);assert.equal(c.loadPrevious(dir,key),job);
  assert.deepEqual(fs.readdirSync(path.join(dir,'_senders')),[key+'.json']);
});
