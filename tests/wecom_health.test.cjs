'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),vm=require('node:vm');
const runtime=require('../scripts/wecom_bridge/runtime.cjs');
const bridge=path.resolve(__dirname,'../scripts/wecom_bridge');

function temp(t){
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'wecom-health-'));
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));return dir;
}

test('Windows 状态文件被短暂占用后重试成功', {skip:process.platform!=='win32'},t=>{
  const dir=temp(t),file=path.join(dir,'state.json');
  runtime.atomicJson(file,{before:true});
  const rename=fs.renameSync;let calls=0;
  t.mock.method(fs,'renameSync',(...args)=>{
    if(++calls<=2)throw Object.assign(Error('sharing violation'),{code:calls===1?'EPERM':'EACCES'});
    return rename(...args);
  });
  runtime.atomicJson(file,{after:true});
  assert.equal(calls,3);assert.deepEqual(runtime.readJson(file),{after:true});
  assert.deepEqual(fs.readdirSync(dir),['state.json']);
});

test('持续占用时有限重试 保留原状态并清理临时文件', {skip:process.platform!=='win32'},t=>{
  const dir=temp(t),file=path.join(dir,'state.json');
  runtime.atomicJson(file,{before:true});let calls=0;
  t.mock.method(fs,'renameSync',()=>{calls++;throw Object.assign(Error('busy'),{code:'EBUSY'});});
  assert.throws(()=>runtime.atomicJson(file,{after:true}),{code:'EBUSY'});
  assert.equal(calls,6);assert.deepEqual(runtime.readJson(file),{before:true});
  assert.deepEqual(fs.readdirSync(dir),['state.json']);
});

test('非占用错误立即上报 保留原状态',t=>{
  const dir=temp(t),file=path.join(dir,'state.json');
  runtime.atomicJson(file,{before:true});let calls=0;
  t.mock.method(fs,'renameSync',()=>{calls++;throw Object.assign(Error('full'),{code:'ENOSPC'});});
  assert.throws(()=>runtime.atomicJson(file,{after:true}),{code:'ENOSPC'});
  assert.equal(calls,1);assert.deepEqual(runtime.readJson(file),{before:true});
  assert.deepEqual(fs.readdirSync(dir),['state.json']);
});

function workerFixture(t,{heartbeatError,cleanupError=false,archiveError,prepare,modelImages=['made.jpg'],modelStatus='completed'}={}){
  const root=temp(t),dir=path.join(root,'scripts','wecom_bridge');
  const folder=path.join(root,'data','wecom_jobs','a'.repeat(64));
  fs.mkdirSync(folder,{recursive:true});fs.writeFileSync(path.join(folder,'request.txt'),'青羊');
  const task={id:'a'.repeat(64),key:'sender',currentText:'青羊',hasQuote:false,images:[],readyAt:new Date().toISOString()};
  runtime.writeState(folder,'task.json',task);
  const events=[],logs=[],requests=[],notices=[];
  const overrides={
    '@wecom/aibot-node-sdk':{WSClient:class{constructor(){throw Error('unexpected connection');}}},
    './runtime.cjs':{...runtime,
      atomicJson(file,value){
        if(path.basename(file)==='wecom_health.json' && heartbeatError)throw heartbeatError;
        runtime.atomicJson(file,value);
      },
      status(target,value){
        if(cleanupError && Object.hasOwn(value,'executeMs'))throw Object.assign(Error('cleanup'),{code:'EPERM'});
        return runtime.status(target,value);
      }},
    './local_cover.cjs':{prepareLocalCover:prepare||(()=>{throw Error('unexpected cover');})},
    './codex_runner.cjs':{...require(path.join(bridge,'codex_runner.cjs')),runCodex:async request=>{
      requests.push(request);events.push('make');runtime.atomicJson(request.result,{status:modelStatus,images:modelImages,note:'测试群素材'});
    }},
    './safe_media.cjs':{...require(path.join(bridge,'safe_media.cjs')),outputFiles:()=>[{real:'made.jpg'}],verifyImages:async()=>events.push('verify')},
    './archive.cjs':{...require(path.join(bridge,'archive.cjs')),outputRoot:()=>path.join(root,'archive'),
      archiveTemplates:async()=>{events.push('archive');if(archiveError)throw archiveError;}},
    './delivery.cjs':{deliver:async()=>{events.push('deliver');return true;}},
    './notifications.cjs':{acknowledge:async()=>{},finishReply:async()=>{},notify:async(_client,_chat,_user,text)=>notices.push(text)}
  };
  function fixtureRequire(name){
    if(Object.hasOwn(overrides,name))return overrides[name];
    return require(name.startsWith('./')?path.join(bridge,name):name);
  }
  const context={require:fixtureRequire,module:{exports:{}},__dirname:dir,__filename:path.join(bridge,'worker.cjs'),
    process,console:{log:(...args)=>logs.push(args.join(' '))},setInterval,clearInterval,AbortController};
  const source=fs.readFileSync(path.join(bridge,'worker.cjs'),'utf8');
  vm.runInNewContext(source+'\nmodule.exports={execute,fail,health,get active(){return activity().activeJob;}};',context);
  return {...context.module.exports,context,task,folder,events,logs,requests,notices};
}

for(const instruction of ['正常版不打码女孩，重新发送正常版','隐私版本女孩子需要打码','重新处理打码然后发群里']){
  test('按编号修改身高案例时沿用模板：'+instruction,async t=>{
    const f=workerFixture(t),id='b'.repeat(64),original=path.join(path.dirname(f.folder),id);
    fs.mkdirSync(original);
    runtime.writeState(original,'task.json',{key:f.task.key,workflow:'height'});
    f.task.currentText='@素材处理 任务 '+id.slice(0,8)+' '+instruction;
    // A retry may have a saved route and an empty context from the former classifier.
    f.task.workflow='photo_privacy';f.task.kind='photo_privacy';
    runtime.writeState(f.folder,'context.json',{previous:null});
    await f.execute(f.task,f.folder,null);
    assert.equal(runtime.readState(f.folder,'context.json').previous,id);
    assert.equal(f.task.kind,'template');
    assert.equal(f.requests[0].route,'height');
    assert.ok(f.requests[0].prompt.includes(original));
    assert.match(f.requests[0].prompt,/additionalChildEyes/);
    assert.deepEqual(f.events,['make','verify','archive','deliver']);
  });
}

test('运行状态持续写入失败也继续制作 验证 归档和发送 并清除活动任务',async t=>{
  const worker=workerFixture(t,{heartbeatError:Object.assign(Error('private path and content'),{code:'EPERM'})});
  await worker.execute(worker.task,worker.folder,null);
  assert.deepEqual(worker.events,['make','verify','archive','deliver']);
  assert.equal(worker.context.module.exports.active,null);
  assert.equal(runtime.readState(worker.folder,'status.json').status,'ready');
  assert.ok(worker.logs.some(line=>line.includes('服务状态写入失败 EPERM')));
  assert.ok(!worker.logs.join('\n').includes('private path and content'));
});

test('任务收尾记录失败仍清除活动任务并刷新运行状态',async t=>{
  const worker=workerFixture(t,{cleanupError:true});
  await assert.rejects(worker.execute(worker.task,worker.folder,null),{code:'EPERM'});
  assert.equal(worker.context.module.exports.active,null);
  const health=runtime.readJson(path.join(worker.folder,'..','..','wecom_health.json'));
  assert.equal(health.activeJob,null);
  assert.deepEqual(health.activeJobs,[]);
});

test('归档被拒时保留成品和系统错误码，不尝试发送也不把路径写入日志',async t=>{
  const f=workerFixture(t,{archiveError:Object.assign(Error('private share path'),{code:'EACCES'})});
  await f.execute(f.task,f.folder,null).catch(error=>f.fail(f.task,f.folder,null,error));
  const state=runtime.readState(f.folder,'status.json');
  assert.equal(state.status,'failed');assert.equal(state.errorCode,'ARCHIVE_FAILED');assert.equal(state.systemCode,'EACCES');
  assert.equal(runtime.readJson(path.join(f.folder,'result.json')).status,'completed');
  assert.deepEqual(f.events,['make','verify','archive']);
  assert.ok(f.logs.some(line=>line.includes('ARCHIVE_FAILED EACCES')));
  assert.ok(!JSON.stringify([state,f.logs]).includes('private share path'));
});

test('缺少原图直接生成补图回执 不启动模型或归档',async t=>{
  const f=workerFixture(t);
  f.task.currentText='郑州 原图打码';
  fs.writeFileSync(path.join(f.folder,'request.txt'),f.task.currentText);
  await f.execute(f.task,f.folder,null);
  const state=runtime.readState(f.folder,'status.json');
  assert.equal(state.status,'needs_info');assert.equal(state.route,'local_needs_info');
  assert.equal(f.requests.length,0);assert.ok(!f.events.includes('archive'));
  assert.match(runtime.readJson(path.join(f.folder,'result.json')).note,/原图/);
});

test('已本地排版的封面仅传成品预览 通过后沿用校验归档和发送入口',async t=>{
  const f=workerFixture(t,{modelImages:[],prepare:async()=>[{jpg:'full.jpg',preview:'thumb.jpg',emphasis:['骨龄']}]});
  f.task.currentText='孩子的骨龄怎么看\n西南儿童医院 王娟';
  fs.writeFileSync(path.join(f.folder,'request.txt'),f.task.currentText);
  await f.execute(f.task,f.folder,null);
  assert.equal(f.requests.length,1);assert.equal(f.requests[0].route,'local_cover_review');
  assert.equal(f.requests[0].effort,'medium');
  assert.equal(runtime.readState(f.folder,'status.json').reasoningEffort,'medium');
  assert.deepEqual([...f.requests[0].images],['thumb.jpg']);
  assert.match(f.requests[0].prompt,/full\.jpg/);
  assert.deepEqual(runtime.readJson(path.join(f.folder,'result.json')).images,[path.join(f.folder,'output','full.jpg')]);
  assert.deepEqual(f.events,['make','verify','archive','deliver']);
});

test('被修正的多个封面缺一张时不会归档或发送',async t=>{
  const batch=['first','second'].map(name=>({jpg:name+'.jpg',preview:name+'-review.jpg',emphasis:['骨龄']}));
  const f=workerFixture(t,{prepare:async()=>batch,modelImages:['fixed.jpg']});
  f.task.currentText='孩子的骨龄怎么看\n西南儿童医院 王娟';
  fs.writeFileSync(path.join(f.folder,'request.txt'),f.task.currentText);
  await assert.rejects(f.execute(f.task,f.folder,null),/INVALID_RESULT/);
  assert.deepEqual(f.events,['make']);
});

test('复核完成后中断可从本地清单恢复 无需重读旧文案或再次启动模型',async t=>{
  const f=workerFixture(t);
  f.task.workflow='cover';f.task.kind='template';
  runtime.writeState(f.folder,'context.json',{previous:null});
  runtime.status(f.folder,{status:'processing',route:'local_cover_review',coverReviewResult:'result.json',
    coverReviewFiles:['first.jpg','second.jpg']});
  runtime.atomicJson(path.join(f.folder,'result.json'),{status:'completed',images:[],note:''});
  fs.unlinkSync(path.join(f.folder,'request.txt'));
  await f.execute(f.task,f.folder,null);
  assert.equal(f.requests.length,0);
  assert.deepEqual(f.events,['verify','archive','deliver']);
  assert.deepEqual(runtime.readJson(path.join(f.folder,'result.json')).images,
    ['first.jpg','second.jpg'].map(name=>path.join(f.folder,'output',name)));
});

for(const [extra,effort] of [['','high'],['@素材处理 调整原图亮度','xhigh']]){
  test('身高单锁定字段并记录本次推理强度 '+effort,async t=>{
    const f=workerFixture(t),first='西安对比图\n成长记录\n半年长高6.5cm\n姓名：小明 复诊年龄：9.5岁\n管理前：2025年1月2日 身高：123.0cm';
    const second='管理后：2025年7月2日 身高：129.5cm';
    f.task.images=['input-1.jpg','input-2.jpg'];
    f.task.currentText=[first,second,extra].filter(Boolean).join('\n');
    f.task.sequence=[{type:'text',text:first},{type:'image',path:f.task.images[0]},
      {type:'text',text:second},{type:'image',path:f.task.images[1]}];
    if(extra)f.task.sequence.push({type:'text',text:extra});
    await f.execute(f.task,f.folder,null);
    assert.equal(f.requests[0].route,'height_fields');
    assert.equal(f.requests[0].effort,effort);
    assert.equal(runtime.readState(f.folder,'status.json').reasoningEffort,effort);
    assert.equal(runtime.readState(f.folder,'context.json').previous,null);
    if(extra)assert.match(f.requests[0].prompt,/附加画面要求.*调整原图亮度/);
    assert.equal(runtime.readJson(path.join(f.folder,'height-fields.json')).values.afterHeightValue,'129.5');
  });
}

test('非完成模型结果只记录分类与任务短编号',async t=>{
  for(const modelStatus of ['needs_info','failed']){
    const f=workerFixture(t,{modelStatus});await f.execute(f.task,f.folder,null);
    assert.ok(f.logs.some(line=>line.endsWith('模型返回 '+modelStatus+' aaaaaaaa')));
    assert.doesNotMatch(f.logs.join('\n'),/测试群素材/);
  }
});

test('下载和空成品清单错误使用安全分类及各自中文反馈',async t=>{
  const f=workerFixture(t);
  for(const [code,reason,reply] of [['UNSAFE_MEDIA_URL','DNS_FAKE_IP_198_18',/下载地址/],
    ['MEDIA_REDIRECT',null,/异常跳转/],['CODEX_NO_RESULT',null,/未返回成品清单/]]){
    await f.fail(f.task,f.folder,null,new Error(code,{cause:{code:reason,url:'https://secret.example/path'}}));
    assert.match(f.notices.at(-1),reply);
    assert.equal(runtime.readState(f.folder,'status.json').errorCode,code);
  }
  assert.match(f.logs.join('\n'),/DNS_FAKE_IP_198_18 疑似本机代理 Fake-IP/);
  assert.doesNotMatch(f.logs.join('\n'),/secret\.example/);
});
