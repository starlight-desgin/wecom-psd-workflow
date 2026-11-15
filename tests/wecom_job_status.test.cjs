'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),vm=require('node:vm'),crypto=require('node:crypto');
const runtime=require('../scripts/wecom_bridge/runtime.cjs');
const {statusCommand,jobStatusMessage}=require('../scripts/wecom_bridge/job_status.cjs');
const bridge=path.resolve(__dirname,'../scripts/wecom_bridge');

function fixture(t){
  const root=fs.mkdtempSync(path.join(os.tmpdir(),'wecom-status-')),data=path.join(root,'data','wecom_jobs');
  fs.mkdirSync(data,{recursive:true});t.after(()=>fs.rmSync(root,{recursive:true,force:true}));
  function job(id,chatid='group',state='processing'){
    const folder=path.join(data,id);fs.mkdirSync(folder);
    runtime.writeState(folder,'task.json',{id,chatid,sender:'original-sender',key:'private-key'});
    runtime.writeState(folder,'status.json',{status:state,lastActivityAt:'2026-11-08T09:17:00Z',note:'private note F:\\private'});
    runtime.writeState(folder,'run.json',{startedAt:'2026-11-08T09:14:50Z'});return folder;
  }
  return {root,data,job};
}

test('截图中的任务检查及查询进度语法被识别',()=>{
  for(const text of ['@素材处理 任务 a1b2c3d4检查','查询任务 a1b2c3d4进度','请查看任务 A1B2C3D4 的状态。',
    '检查一下任务a1b2c3d4','<@robot> 任务a1b2c3d4状态','任务a1b2c3d4检查一下']){
    assert.equal(statusCommand({msgtype:'text',text:{content:text}}),'a1b2c3d4',text);
  }
});

test('制作和修改要求 有图素材及引用中的命令不被误判为查询',()=>{
  for(const text of ['检查图片是否对齐','任务a1b2c3d4检查并重新制作','把任务a1b2c3d4改成13岁','任务a1b2c3d4',
    '检查任务../../private','查询任务a1b2c3d','查询任务a1b2c3d4c'+'a'.repeat(56)]){
    assert.equal(statusCommand({msgtype:'text',text:{content:text}}),null,text);
  }
  assert.equal(statusCommand({msgtype:'mixed',mixed:{msg_item:[{msgtype:'text',text:{content:'任务a1b2c3d4检查'}}]}}),null);
  assert.equal(statusCommand({msgtype:'text',text:{content:'重做'},quote:{msgtype:'text',text:{content:'任务a1b2c3d4检查'}}}),null);
});

test('同群可查看状态和停滞时间 回复不包含素材 账号或路径',t=>{
  const f=fixture(t);f.job('a1b2c3d4'+'a'.repeat(56));
  const reply=jobStatusMessage(f.data,'group','a1b2c3d4',{now:Date.parse('2026-11-08T09:24:00Z')});
  assert.match(reply,/正在制作并检查图片/);assert.match(reply,/已运行 9分10秒/);assert.match(reply,/最近 7分0秒/);
  assert.doesNotMatch(reply,/private|original-sender|F:/);
});

test('不同群 不存在的编号及不唯一编号不泄露任务状态',t=>{
  const f=fixture(t);f.job('a1b2c3d4'+'a'.repeat(56));
  assert.match(jobStatusMessage(f.data,'other-group','a1b2c3d4'),/未找到该群的唯一任务/);
  assert.match(jobStatusMessage(f.data,'group','ffffffff'),/未找到该群的唯一任务/);
  f.job('a1b2c3d4'+'b'.repeat(56));
  assert.match(jobStatusMessage(f.data,'group','a1b2c3d4'),/未找到该群的唯一任务/);
  assert.match(jobStatusMessage(f.data,'group','a1b2c3d4'+'a'.repeat(56)),/正在制作/);
});

test('已完成和制作超时的查询不会声称正在排队',t=>{
  const f=fixture(t);f.job('a'.repeat(64),'group','completed');f.job('b'.repeat(64),'group','timed_out');
  assert.match(jobStatusMessage(f.data,'group','aaaaaaaa'),/已完成，成品已发送/);
  assert.match(jobStatusMessage(f.data,'group','bbbbbbbb'),/制作超时/);
});

function workerFixture(t){
  const f=fixture(t),calls=[];
  f.job('a1b2c3d4'+'a'.repeat(56));
  const overrides={
    '@wecom/aibot-node-sdk':{WSClient:class{},generateReqId:()=> 'test-stream'},
    './runtime.cjs':{...runtime,readJson(file,fallback){return path.basename(file)==='wecom_test_group.json'?{chatid:'group'}:runtime.readJson(file,fallback);}},
    './notifications.cjs':{acknowledge:async()=>{throw Error('query entered creation queue');},
      finishReply:async(_client,_reply,message)=>calls.push(message),notify:async(_client,_chat,_sender,message)=>calls.push(message)},
    './codex_runner.cjs':{MODEL:'test',EFFORT:'test',SERVICE_TIER:'test',runCodex:async()=>{throw Error('query started Codex');}},
    './archive.cjs':{outputRoot:()=>path.join(f.root,'archive')}
  };
  const source=fs.readFileSync(path.join(bridge,'worker.cjs'),'utf8');
  const context={require:name=>Object.hasOwn(overrides,name)?overrides[name]:require(name.startsWith('./')?path.join(bridge,name):name),
    module:{exports:{}},__dirname:path.join(f.root,'scripts','wecom_bridge'),__filename:path.join(bridge,'worker.cjs'),
    process,console:{log(){}},setInterval,clearInterval,AbortController};
  vm.runInNewContext(source+'\nclient={replyStream:async(...args)=>testCalls.push(args)};botId="bot";module.exports={accept,execute,queue};',
    vm.createContext({...context,testCalls:calls}));
  return {...f,...context.module.exports,calls};
}

test('忙碌或队列已满时 查询仍即时回复 重复回调不重复回复',async t=>{
  const f=workerFixture(t);f.queue.limit=0;
  const frame={headers:{req_id:'query-request'},body:{msgid:'query-message',chattype:'group',chatid:'group',from:{userid:'another-colleague'},
    msgtype:'text',text:{content:'@素材处理 任务 a1b2c3d4检查'}}};
  f.accept(frame);await new Promise(resolve=>setImmediate(resolve));f.accept(frame);await new Promise(resolve=>setImmediate(resolve));
  assert.equal(f.queue.pending,0);assert.equal(f.calls.length,1);assert.match(f.calls[0][2],/正在制作并检查图片/);
  assert.equal(f.calls[0][3],true);
  const queryId=crypto.createHash('sha256').update('query-message').digest('hex');
  assert.equal(fs.existsSync(path.join(f.data,queryId)),false);
  assert.equal(runtime.readJson(path.join(f.root,'data','wecom_control','_queries',queryId+'.json')).status,'query_replied');
  assert.equal(fs.existsSync(path.join(f.data,'_senders')),false);
});

test('旧版已排队查询不调用制作程序 不占用后续修改的关联',async t=>{
  const f=workerFixture(t),folder=f.job('c'.repeat(64),'group','queued');
  const task={id:'c'.repeat(64),key:'query-sender',chatid:'group',sender:'colleague',currentText:'@素材处理 任务a1b2c3d4检查',images:[]};
  await f.execute(task,folder,null);
  assert.equal(runtime.readState(folder,'status.json').status,'queried');
  assert.equal(f.calls.length,1);assert.match(f.calls[0],/任务 a1b2c3d4：正在制作并检查图片/);
  assert.equal(fs.existsSync(path.join(f.data,'_senders')),false);
  assert.equal(fs.existsSync(path.join(folder,'result.json')),false);
});
