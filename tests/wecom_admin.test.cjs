'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),vm=require('node:vm');
const crypto=require('node:crypto'),{EventEmitter}=require('node:events'),{PassThrough}=require('node:stream');
const {createRequire}=require('node:module');
const bridge=path.resolve(__dirname,'../scripts/wecom_bridge');
const group='fixture-group',adminUser='FixtureAdmin',hash=v=>crypto.createHash('sha256').update(v).digest('hex');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
async function until(check){
  const untilAt=Date.now()+3000;
  while(!check()){if(Date.now()>untilAt)assert.fail('Expected worker event did not arrive');await new Promise(r=>setTimeout(r,5));}
}
const imageBytes=Buffer.from([255,216,255,11]);

// Use the real worker's message/event listeners and on-disk job/control separation.
// Only the network transport, image processor and model process are test doubles.
async function fixture(t,{render,cardDenied=false}={}){
  const root=fs.mkdtempSync(path.join(os.tmpdir(),'material-admin-'));
  const src=path.join(root,'scripts','wecom_bridge'),control=path.join(root,'data','wecom_control');
  const data=path.join(root,'data','wecom_jobs'),archive=path.join(root,'archive');
  for(const dir of [src,control,data,archive])fs.mkdirSync(dir,{recursive:true});
  for(const name of fs.readdirSync(bridge).filter(n=>n.endsWith('.cjs')))fs.copyFileSync(path.join(bridge,name),path.join(src,name));
  const get=createRequire(path.join(src,'worker.cjs')),runtime=get('./runtime.cjs');
  runtime.atomicJson(path.join(root,'data','wecom_test_group.json'),{chatid:group,adminUserId:adminUser});
  runtime.atomicJson(path.join(root,'data','settings.json'),{output_root:archive});
  const calls={text:[],cards:[],updates:[],media:[],notices:[],renders:[],uploads:[]},client=new EventEmitter();
  Object.assign(client,{
    connect(){this.emit('authenticated');},
    async replyStream(frame,stream,text,finish){calls.text.push({id:frame.headers.req_id,text,finish,stream});},
    async replyTemplateCard(frame,card){if(cardDenied)throw Error('unsupported');calls.cards.push(card);},
    async updateTemplateCard(frame,card,users){calls.updates.push({card,users});},
    async sendMessage(chat,body){calls.notices.push({chat,body});},
    async uploadMedia(bytes){calls.uploads.push(Buffer.from(bytes));return {media_id:String(calls.uploads.length)};},
    async sendMediaMessage(chat,type,media){calls.media.push({chat,type,media});return {errcode:0};}
  });
  const sdkDir=path.join(src,'node_modules','@wecom','aibot-node-sdk');
  fs.mkdirSync(sdkDir,{recursive:true});fs.writeFileSync(path.join(sdkDir,'index.js'),'');
  function stub(id,exports){const file=get.resolve(id);require.cache[file]={id:file,filename:file,loaded:true,exports};}
  stub('@wecom/aibot-node-sdk',{WSClient:class{constructor(){return client;}},generateReqId:()=>crypto.randomUUID()});
  stub('./safe_media.cjs',{...get('./safe_media.cjs'),prepareImages:async()=>[],verifyImages:async()=>{}});
  stub('./codex_runner.cjs',{MODEL:'test',EFFORT:'test',SERVICE_TIER:'test',async runCodex(args){
    calls.renders.push(args);
    if(render)return render(args);
    runtime.atomicJson(args.result,{status:'needs_info',images:[],note:'补充照片'});
  }});
  const stdin=new PassThrough(),timers=new Set();
  const workerFile=path.join(src,'worker.cjs'),context={require:get,__dirname:src,__filename:workerFile,module:{exports:{}},
    process:{pid:process.pid,stdin},AbortController,console:{log(){}},clearInterval,
    setInterval(fn,ms){const timer=setInterval(fn,ms);timers.add(timer);return timer;}};
  vm.runInNewContext(fs.readFileSync(workerFile,'utf8')+'\nstart();module.exports={queue,menu:admin};',context);
  const worker=context.module.exports;
  stdin.end(JSON.stringify({bot_id:'bot',secret:'fixture'}));await until(()=>client.listenerCount('message')===1);
  t.after(()=>{
    for(const timer of timers)clearInterval(timer);
    for(const cached of Object.keys(require.cache))if(cached.startsWith(src+path.sep))delete require.cache[cached];
    fs.rmSync(root,{recursive:true,force:true});
  });
  async function say(text,{sender=adminUser,msgid=crypto.randomUUID(),...extra}={}){
    client.emit('message',{headers:{req_id:msgid},body:{msgid,aibotid:'bot',chattype:'group',chatid:group,
      from:{userid:sender},msgtype:'text',text:{content:'@素材处理 '+text},...extra}});
    await tick();return msgid;
  }
  async function click(taskId,action,{sender=adminUser,msgid=crypto.randomUUID(),flat=false,...extra}={}){
    const detail={task_id:taskId,event_key:'material_admin_'+action};
    client.emit('event.template_card_event',{headers:{req_id:msgid},body:{msgid,aibotid:'bot',msgtype:'event',chatid:group,
      chattype:'group',from:{userid:sender},event:{eventtype:'template_card_event',...(flat?detail:{template_card_event:detail})},...extra}});
    await tick();
  }
  function job(id,state,{sender='designer',chatid=group,ready=true}={}){
    const folder=path.join(data,id);fs.mkdirSync(folder,{recursive:true});
    fs.writeFileSync(path.join(folder,'request.txt'),'原任务文案');
    const task={version:2,id,chatid,sender,key:get('./conversations.cjs').senderKey(chatid,sender),
      currentText:'原任务文案',kind:'template',ready,images:[],receivedAt:new Date().toISOString(),readyAt:new Date().toISOString()};
    runtime.writeState(folder,'task.json',task);runtime.status(folder,{status:state,attempts:2});
    return {task,folder};
  }
  function output(folder,buffers=[imageBytes]){
    const dir=path.join(folder,'output');fs.mkdirSync(dir,{recursive:true});
    const images=buffers.map((bytes,i)=>{
      const file=path.join(dir,'asset'+i+'.jpg');fs.writeFileSync(file,bytes);
      fs.writeFileSync(path.join(dir,'asset'+i+'.psd'),Buffer.from([56,66,80,83,0,1]));return file;
    });
    runtime.atomicJson(path.join(folder,'result.json'),{status:'completed',images,note:''});return images;
  }
  return {root,control,data,archive,calls,client,worker,say,click,job,output,runtime,get};
}

test('管理菜单由真实消息回调打开，重复或跨群消息不入队，客户端拒绝卡片时可用文字菜单',async t=>{
  for(const cardDenied of [false,true]){
    const f=await fixture(t,{cardDenied});f.worker.queue.limit=0;
    await f.say('管理菜单',{chatid:'foreign'});await f.say('管理菜单',{chattype:'single'});await f.say('管理菜单',{aibotid:'other'});
    assert.equal(f.calls.cards.length+f.calls.text.length,0);
    await f.say('管理菜单',{msgid:'show'});await f.say('管理菜单',{msgid:'show'});
    assert.equal(f.calls.cards.length+f.calls.text.length,1);
    if(cardDenied)assert.match(f.calls.text[0].text,/补发成品 编号/);
    else assert.deepEqual(f.calls.cards[0].button_list.map(b=>b.text),['机器人状态','当前队列','最近任务','暂停接单']);
    assert.deepEqual(fs.readdirSync(f.data),[]);assert.equal(f.calls.renders.length,0);
    await f.say('暂停接单',{sender:'fixtureadmin',quote:{msgtype:'text',text:{content:'发送人（账号 FixtureAdmin）'}}});
    assert.match(f.calls.text.at(-1).text,/仅供本群管理员/);assert.equal(f.worker.menu.paused,false);
  }
});

test('按钮绑定账号 群 机器人及已签发的卡片，暂停后查询可用，恢复不重放曾被拒的新素材',async t=>{
  const f=await fixture(t);await f.say('菜单');const id=f.calls.cards[0].task_id;
  for(const override of [{sender:'other'},{chatid:'foreign'},{chattype:'single'},{chatid:undefined},{aibotid:'other'}])
    await f.click(id,'pause',override);
  await f.click('matadmin_'+'a'.repeat(64),'pause');
  assert.equal(f.worker.menu.paused,false);assert.equal(f.calls.updates.length,0);
  await f.click(id,'pause',{msgid:'click-1'});await f.click(id,'pause',{msgid:'click-1'});
  assert.equal(f.calls.updates.length,1);assert.deepEqual(f.calls.updates[0].users,[adminUser]);
  assert.equal(f.calls.updates[0].card.button_list.at(-1).text,'恢复接单');
  const persisted=new (f.get('./admin_menu.cjs').AdminMenu)({control:f.control,binding:{chatid:group,adminUserId:adminUser},log(){}});
  assert.equal(persisted.paused,true);
  await f.say('新素材',{sender:'designer',msgid:'rejected'});assert.match(f.calls.text.at(-1).text,/已暂停接单/);
  await f.say('检查任务 aaaaaaaa',{sender:'designer'});assert.match(f.calls.text.at(-1).text,/未找到/);
  await f.click(id,'resume',{flat:true});assert.equal(f.worker.menu.paused,false);
  await f.say('新素材',{sender:'designer',msgid:'rejected'});assert.equal(f.calls.renders.length,0);
  await f.say('新素材',{sender:'designer'});await f.worker.queue.tail;assert.equal(f.calls.renders.length,1);
});

test('同群任务查找拒绝有歧义编号及素材目录伪造的身份记录',async t=>{
  const f=await fixture(t),prefix='cafe1234';
  f.job(prefix+'a'.repeat(56),'failed');f.job(prefix+'b'.repeat(56),'failed');
  f.job('d'.repeat(64),'failed',{chatid:'other'});
  const forged=f.job('e'.repeat(64),'failed');
  fs.renameSync(f.runtime.stateFile(forged.folder,'task.json'),path.join(forged.folder,'task.json'));
  await f.say('最近任务');const listing=f.calls.text.at(-1).text;
  assert.match(listing,/cafe1234a/);assert.match(listing,/cafe1234b/);assert.doesNotMatch(listing,/dddddddd|eeeeeeee|原任务文案/);
  await f.say('重试任务 cafe1234');assert.match(f.calls.text.at(-1).text,/匹配多项/);
  for(const token of ['dddddddd','eeeeeeee']){await f.say('重试任务 '+token);assert.match(f.calls.text.at(-1).text,/没有找到/);}
  await f.say('重试任务 123');assert.match(f.calls.text.at(-1).text,/填写任务编号/);
  assert.equal(f.calls.renders.length,0);
});

test('取消队列任务立即释放名额，取消正在制作的任务中断原进程且不交付',async t=>{
  const f=await fixture(t,{render:({signal})=>new Promise((_,reject)=>signal.addEventListener('abort',()=>reject(Error('JOB_CANCELLED')),{once:true}))});
  const first=await f.say('制作第一单',{sender:'designer',msgid:'first'});await until(()=>f.calls.renders.length===1);
  const second=await f.say('制作第二单',{sender:'another',msgid:'second'});assert.equal(f.worker.queue.pending,2);
  await f.say('当前队列');const list=f.calls.text.at(-1).text;
  assert.ok(list.indexOf(hash(first).slice(0,8))>=0 && list.indexOf(hash(first).slice(0,8))<list.indexOf(hash(second).slice(0,8)));
  await f.say('取消任务 '+hash(second).slice(0,8));assert.equal(f.worker.queue.pending,1);
  await f.say('暂停接单');assert.equal(f.calls.renders[0].signal.aborted,false);
  await f.say('取消任务 '+hash(first).slice(0,8));await f.worker.queue.tail;
  assert.equal(f.worker.queue.pending,0);assert.equal(f.calls.renders.length,1);assert.equal(f.calls.renders[0].signal.aborted,true);
  for(const msgid of [first,second])assert.equal(f.runtime.readState(path.join(f.data,hash(msgid)),'status.json').status,'cancelled');
  assert.equal(f.calls.media.length,0);
});

test('重试已达自动上限的失败任务，保留失败结果，维持原发送人与上下文，重复回调只执行一次',async t=>{
  const f=await fixture(t),id='a'.repeat(64),{folder,task}=f.job(id,'failed');
  f.runtime.atomicJson(path.join(folder,'result.json'),{status:'failed',images:[],note:'上次失败'});
  f.runtime.writeState(folder,'context.json',{previous:null});
  await f.say('重试任务 aaaaaaaa',{msgid:'retry'});await f.worker.queue.tail;await f.say('重试任务 aaaaaaaa',{msgid:'retry'});
  const state=f.runtime.readState(folder,'status.json');
  assert.equal(f.calls.renders.length,1);assert.equal(state.attempts,3);assert.equal(state.status,'needs_info');
  assert.equal(f.runtime.readJson(path.join(folder,'result.json')).status,'needs_info');
  assert.equal(f.runtime.readJson(path.join(f.worker.menu.requests,hash('retry'),'previous-result.json')).note,'上次失败');
  assert.equal(f.runtime.readState(folder,'task.json').sender,task.sender);assert.equal(f.runtime.readState(folder,'context.json').previous,null);
  assert.deepEqual(fs.readdirSync(path.join(f.data,'_senders')),[task.key+'.json']);
});

test('补发核对原回执摘要，本机清理后从本任务归档恢复，不改变首次发送回执',async t=>{
  const f=await fixture(t),id='f'.repeat(64),{folder}=f.job(id,'completed');
  const files=f.output(folder);
  const ledger={fingerprints:[hash(imageBytes)],items:[{status:'sent'}],completionAck:true,completionAttempted:true};
  f.runtime.writeState(folder,'delivery.json',ledger);
  const archived=path.join(f.archive,'JPG','任务_'+id.slice(0,12),'asset0.jpg');fs.mkdirSync(path.dirname(archived),{recursive:true});
  fs.writeFileSync(archived,imageBytes);f.runtime.writeState(folder,'archive.json',{verifiedAt:'2026-11-08',images:[archived]});
  fs.unlinkSync(files[0]);
  await f.say('补发成品 ffffffff',{msgid:'resend'});await until(()=>f.calls.text.some(c=>c.finish&&c.text.includes('已补发到本群')));
  await f.say('补发成品 ffffffff',{msgid:'resend'});
  assert.equal(f.calls.media.length,1);assert.equal(f.calls.media[0].chat,group);
  assert.deepEqual(f.runtime.readState(folder,'delivery.json'),ledger);assert.equal(f.calls.renders.length,0);
  fs.writeFileSync(archived,Buffer.from([255,216,255,99]));
  await f.say('补发成品 ffffffff',{msgid:'changed'});await until(()=>f.calls.text.some(c=>c.finish&&c.text.includes('无法与原发送记录核对')));
  assert.equal(f.calls.media.length,1);
});

test('已经补发的修订使用它自己的回执 旧图与首次发送记录保留',async t=>{
  const f=await fixture(t),{folder}=f.job('c'.repeat(64),'completed');
  const [oldFile]=f.output(folder);
  const original={fingerprints:[hash(imageBytes)],items:[{status:'sent'}]};
  f.runtime.writeState(folder,'delivery.json',original);
  const revision='source-decimal-v1';
  const records=path.join(path.dirname(f.runtime.stateFile(folder,'delivery.json')),'revisions',revision);
  fs.mkdirSync(records,{recursive:true});
  const bytes=Buffer.from([255,216,255,23]),file=path.join(path.dirname(oldFile),'revised.jpg');
  fs.writeFileSync(file,bytes);
  f.runtime.writeState(records,'result.json',{status:'completed',images:[file],note:''});
  f.runtime.writeState(records,'delivery.json',{fingerprints:[hash(bytes)],items:[{status:'sent'}]});
  f.runtime.writeState(records,'status.json',{status:'completed'});
  f.runtime.status(folder,{latestDeliveredRevision:revision});
  await f.say('补发成品 cccccccc');await until(()=>f.calls.text.some(c=>c.finish&&c.text.includes('已补发到本群')));
  assert.deepEqual(f.calls.uploads,[bytes]);assert.deepEqual(f.runtime.readState(folder,'delivery.json'),original);
  fs.unlinkSync(file);
  await f.say('补发成品 cccccccc');await until(()=>f.calls.text.some(c=>c.finish&&c.text.includes('无法与原发送记录核对')));
  assert.equal(f.calls.media.length,1);
});

test('未验收的输出不直接补发，重试已经验收的交付失败任务只发送缺少回执的图片',async t=>{
  const f=await fixture(t),unfinished=f.job('a'.repeat(64),'timed_out'),partial=f.job('b'.repeat(64),'delivery_failed');
  f.output(unfinished.folder);fs.unlinkSync(path.join(unfinished.folder,'result.json'));
  await f.say('补发成品 aaaaaaaa');assert.match(f.calls.text.at(-1).text,/尚无已验收成品/);assert.equal(f.calls.media.length,0);
  const second=Buffer.from([255,216,255,22]);f.output(partial.folder,[imageBytes,second]);
  f.runtime.writeState(partial.folder,'delivery.json',{fingerprints:[hash(imageBytes),hash(second)],items:[{status:'sent'},{status:'pending'}]});
  await f.say('重试任务 bbbbbbbb');await f.worker.queue.tail;
  assert.equal(f.calls.media.length,1);assert.deepEqual(f.calls.uploads[0],second);
  assert.equal(f.runtime.readState(partial.folder,'status.json').sent,2);assert.equal(f.calls.renders.length,0);
});

test('取消信号只终止本次启动的子进程，持久化已取消而非制作失败',async t=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'material-stop-'));t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));
  const controller=new AbortController(),child=new EventEmitter();let kills=0;
  Object.assign(child,{pid:123,stdin:new PassThrough(),stdout:new PassThrough(),stderr:new PassThrough()});
  const promise=require(path.join(bridge,'codex_runner.cjs')).runCodex({folder:dir,schema:'schema',result:'result',images:[],prompt:'test',
    signal:controller.signal,spawnImpl:()=>child,killImpl:target=>{assert.equal(target,child);kills++;setImmediate(()=>child.emit('close',1));}});
  controller.abort();controller.abort();await assert.rejects(promise,/JOB_CANCELLED/);
  assert.equal(kills,1);assert.equal(JSON.parse(fs.readFileSync(path.join(dir,'run.json'))).status,'cancelled');
});
