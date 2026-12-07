'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),vm=require('node:vm');
const crypto=require('node:crypto'),{EventEmitter}=require('node:events'),{PassThrough}=require('node:stream');
const {createRequire}=require('node:module');
const bridge=path.resolve(__dirname,'../scripts/wecom_bridge');
const group='fixture-group',adminUser='FixtureAdmin',hash=v=>crypto.createHash('sha256').update(v).digest('hex');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function deferred(){
  let resolve,reject;
  const promise=new Promise((onResolve,onReject)=>{resolve=onResolve;reject=onReject;});
  return {promise,resolve,reject};
}
async function until(check){
  const untilAt=Date.now()+3000;
  while(!check()){if(Date.now()>untilAt)assert.fail('Expected worker event did not arrive');await new Promise(r=>setTimeout(r,5));}
}
const imageBytes=Buffer.from([255,216,255,11]);

// Use the real worker's message/event listeners and on-disk job/control separation.
// Only the network transport, image processor and model process are test doubles.
async function fixture(t,{render,prepareCover,cardDenied=false,concurrency,authenticate=true}={}){
  const root=fs.mkdtempSync(path.join(os.tmpdir(),'material-admin-'));
  const src=path.join(root,'scripts','wecom_bridge'),control=path.join(root,'data','wecom_control');
  const data=path.join(root,'data','wecom_jobs'),archive=path.join(root,'archive');
  for(const dir of [src,control,data,archive])fs.mkdirSync(dir,{recursive:true});
  for(const name of fs.readdirSync(bridge).filter(n=>n.endsWith('.cjs')))fs.copyFileSync(path.join(bridge,name),path.join(src,name));
  const get=createRequire(path.join(src,'worker.cjs')),runtime=get('./runtime.cjs');
  runtime.atomicJson(path.join(root,'data','wecom_test_group.json'),{chatid:group,adminUserId:adminUser});
  runtime.atomicJson(path.join(root,'data','settings.json'),{output_root:archive});
  const calls={text:[],cards:[],updates:[],media:[],notices:[],renders:[],uploads:[],logs:[],lifecycle:[]},client=new EventEmitter();
  Object.assign(client,{
    connect(){if(authenticate)this.emit('authenticated');},
    disconnect(){calls.lifecycle.push('disconnect');this.emit('disconnected');},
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
  if(prepareCover)stub('./local_cover.cjs',{prepareLocalCover:prepareCover});
  stub('./codex_runner.cjs',{...get('./codex_runner.cjs'),async runCodex(args){
    calls.renders.push(args);
    if(render)return render(args);
    runtime.atomicJson(args.result,{status:'needs_info',images:[],note:'补充照片'});
  }});
  const stdin=new PassThrough(),timers=new Set();
  const workerFile=path.join(src,'worker.cjs'),context={require:get,__dirname:src,__filename:workerFile,module:{exports:{}},
    process:{pid:process.pid,env:{WECOM_JOB_CONCURRENCY:concurrency},stdin,exit:code=>calls.lifecycle.push(code)},AbortController,
    console:{log:(...args)=>calls.logs.push(args.join(' '))},clearInterval,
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
    await f.say('暂停接单',{sender:'wangqihang',quote:{msgtype:'text',text:{content:'发送人（账号 FixtureAdmin）'}}});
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

test('跨发送人接单和健康状态准确，取消等待项及单个在途任务各自生效',async t=>{
  const gates=new Map();
  const f=await fixture(t,{render:async args=>{
    const {promise,resolve,reject}=deferred();
    gates.set(path.basename(args.folder),resolve);
    args.signal.addEventListener('abort',()=>reject(Error('JOB_CANCELLED')),{once:true});
    await promise;
    publish(args);
  }});
  const first=await f.say('制作第一单',{sender:'designer',msgid:'first'});
  const second=await f.say('制作第二单',{sender:'another',msgid:'second'});
  const waiting=await f.say('制作第三单',{sender:'designer',msgid:'waiting'});
  const next=await f.say('制作第四单',{sender:'designer',msgid:'next'});
  await until(()=>f.calls.renders.length===2);
  assert.equal(f.worker.queue.pending,4);
  for(const msgid of [first,second])assert.match(f.calls.text.find(r=>r.id===msgid).text,/开始处理/);
  for(const msgid of [waiting,next])assert.match(f.calls.text.find(r=>r.id===msgid).text,/正在排队/);
  const health=()=>f.runtime.readJson(path.join(f.root,'data','wecom_health.json'));
  assert.equal(health().activeJob,hash(first));assert.equal(health().maxConcurrency,2);
  assert.deepEqual(health().activeJobs,[hash(first),hash(second)]);
  await f.say('机器人状态');
  const view=f.calls.text.at(-1).text;
  assert.match(view,/等待 2 项/);
  assert.ok(view.includes('当前正在处理任务 '+[first,second].map(msgid=>hash(msgid).slice(0,8)).join('、')));
  await f.say('当前队列');const list=f.calls.text.at(-1).text;
  assert.ok(list.indexOf(hash(first).slice(0,8))>=0 && list.indexOf(hash(first).slice(0,8))<list.indexOf(hash(second).slice(0,8)));
  await f.say('取消任务 '+hash(waiting).slice(0,8));assert.equal(f.worker.queue.pending,3);
  await f.say('暂停接单');assert.equal(f.calls.renders[0].signal.aborted,false);
  await f.say('取消任务 '+hash(first).slice(0,8));await until(()=>gates.has(hash(next)));
  assert.equal(f.calls.renders[0].signal.aborted,true);assert.equal(f.calls.renders[1].signal.aborted,false);
  assert.deepEqual(health().activeJobs,[hash(second),hash(next)]);
  for(const msgid of [second,next])gates.get(hash(msgid))();
  await f.worker.queue.drain();
  assert.equal(f.worker.queue.pending,0);assert.equal(f.calls.renders.length,3);
  const state=msgid=>f.runtime.readState(path.join(f.data,hash(msgid)),'status.json').status;
  for(const msgid of [first,waiting])assert.equal(state(msgid),'cancelled');
  for(const msgid of [second,next])assert.equal(state(msgid),'completed');
  assert.equal(f.calls.media.length,2);
  assert.deepEqual(health().activeJobs,[]);assert.equal(health().activeJob,null);
});

test('制作并发可配置为 1 或 3，非法值回退为 2',async t=>{
  for(const [concurrency,expected] of [['1',1],['3',3],['4',2],['1.5',2],['invalid',2]]){
    const f=await fixture(t,{concurrency});
    assert.equal(f.worker.queue.concurrency,expected);
    assert.equal(f.runtime.readJson(path.join(f.root,'data','wecom_health.json')).maxConcurrency,expected);
  }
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

const templateId='1'.repeat(32);
const psdHeader=Buffer.from('384250530001','hex');
const masterBytes=Buffer.concat([psdHeader,Buffer.from('base')]);
const finalBytes=Buffer.concat([psdHeader,Buffer.from('made')]);

function writeFile(file,bytes){
  fs.mkdirSync(path.dirname(file),{recursive:true});
  fs.writeFileSync(file,bytes);
  return file;
}

function setCleanupSwitch(t,value){
  const key='CLEANUP_WORK_TEMPLATE_ON_SUCCESS',previous=process.env[key];
  if(value===undefined)delete process.env[key];else process.env[key]=value;
  t.after(()=>{if(previous===undefined)delete process.env[key];else process.env[key]=previous;});
}

function stageHeight(folder,token,{complete=true,master=masterBytes,editable=finalBytes}={}){
  const dir=path.join(folder,'work','height-case-'+token.repeat(32));
  const template=writeFile(path.join(dir,'template.psd'),master);
  const psd=writeFile(path.join(dir,'editable.psd'),editable);
  if(complete)writeFile(path.join(dir,'.render-completed'),'completed\n');
  return {dir,template,psd};
}

function stageCover(folder,token){
  const dir=path.join(folder,'work','cover-case-'+token.repeat(32));
  const template=writeFile(path.join(dir,templateId+'.psd'),masterBytes);
  const psd=writeFile(path.join(dir,'jobs','0','result.psd'),finalBytes);
  writeFile(path.join(dir,'.render-completed'),'completed\n');
  return {template,psd};
}

function publish({folder,result}){
  const jpg=writeFile(path.join(folder,'output','asset.jpg'),imageBytes);
  const psd=writeFile(path.join(folder,'output','asset.psd'),finalBytes);
  writeFile(result,JSON.stringify({status:'completed',images:[jpg],note:''}));
  return {jpg,psd};
}

test('重试成功后清理本次工作 PSD，保留旧现场、不同内容、成品和主模板',async t=>{
  setCleanupSwitch(t);
  let removed,keepers,products;
  const f=await fixture(t,{render:args=>{
    const {folder}=args,work=path.join(folder,'work');
    const height=stageHeight(folder,'a');
    const failed=stageHeight(folder,'b',{complete:false});
    const edited=stageHeight(folder,'c',{master:finalBytes,editable:masterBytes});
    const cover=stageCover(folder,'d');
    const previews=path.join(work,'cover-review-abcdefgh');
    removed=[height.template,height.psd,writeFile(path.join(work,'template.psd'),masterBytes),
      failed.template,failed.psd,edited.psd,cover.template,cover.psd,path.dirname(cover.psd),previews,failed.dir,
      ...['reference.png','readback.png','before-meter.png','after-meter.png','normal.jpg','private.jpg']
        .map(name=>writeFile(path.join(height.dir,name),'render')),
      writeFile(path.join(previews,'1.jpg'),imageBytes)];
    keepers=[edited.template,path.join(height.dir,'.render-completed'),
      writeFile(path.join(height.dir,'before.jpg'),imageBytes),
      writeFile(path.join(work,'inspect','template.psd'),masterBytes),
      writeFile(path.join(work,'稿件.psd'),finalBytes),writeFile(path.join(work,'notes.json'),'{}')];
    products=publish(args);
  }});
  const master=writeFile(path.join(f.root,'data','templates',templateId,'template.psd'),masterBytes);
  const {folder}=f.job('a'.repeat(64),'failed');
  const previous=stageHeight(folder,'e');
  const input=writeFile(path.join(folder,'input-1.jpg'),imageBytes);
  await f.say('重试任务 aaaaaaaa');await f.worker.queue.tail;
  assert.equal(f.runtime.readState(folder,'status.json').status,'completed');
  assert.equal(f.calls.media.length,1);
  for(const file of removed)assert.equal(fs.existsSync(file),false,file);
  for(const file of [...keepers,previous.template,previous.psd])assert.ok(fs.existsSync(file),file);
  for(const [file,expected] of [[input,imageBytes],[products.jpg,imageBytes],[products.psd,finalBytes],[master,masterBytes]])
    assert.deepEqual(fs.readFileSync(file),expected);
  const archive=f.runtime.readState(folder,'archive.json');
  assert.deepEqual(fs.readFileSync(archive.psd[0]),finalBytes);
  assert.ok(f.runtime.readState(folder,'delivery.json'));
  assert.ok(f.runtime.readState(folder,'task.json'));
});

for(const {name,state,endRender,endDelivery} of [
  {name:'制作失败',state:'failed',endRender:args=>writeFile(args.result,'{"status":"failed","images":[],"note":""}')},
  {name:'制作超时',state:'timed_out',endRender:()=>{throw Error('CODEX_TIMEOUT');}},
  {name:'成品 PSD 为空',state:'failed',endRender:(_,psd)=>fs.truncateSync(psd,0)},
  {name:'发送失败',state:'delivery_failed',endDelivery:client=>{client.uploadMedia=async()=>{throw Error('offline');};}},
  {name:'回执待核查',state:'delivery_unknown',endDelivery:client=>{client.sendMediaMessage=async()=>{throw Error('no acknowledgement');};}},
  {name:'发送期间成品被移走',state:'completed',endDelivery:(client,getPsd)=>{
    client.sendMediaMessage=async()=>{fs.unlinkSync(getPsd());return {errcode:0};};
  }},
  {name:'发送期间成品被改写为相同大小',state:'completed',endDelivery:(client,getPsd)=>{
    client.sendMediaMessage=async()=>{
      fs.writeFileSync(getPsd(),masterBytes);
      fs.utimesSync(getPsd(),new Date(0),new Date(0));
      return {errcode:0};
    };
  }},
  {name:'发送期间 JPG 被改写为相同大小',state:'completed',endDelivery:(client,_,getJpg)=>{
    client.sendMediaMessage=async()=>{fs.writeFileSync(getJpg(),Buffer.from([255,216,255,99]));return {errcode:0};};
  }},
  {name:'发送期间共享 PSD 被移走',state:'completed',endDelivery:(client,_,__,f)=>{
    client.sendMediaMessage=async()=>{
      const archive=path.join(f.archive,'PSD');
      fs.unlinkSync(path.join(archive,fs.readdirSync(archive)[0],'asset.psd'));
      return {errcode:0};
    };
  }},
]){
  test(name+'时保留本次工作模板和中间 PSD',async t=>{
    setCleanupSwitch(t);
    let staged,products;
    const f=await fixture(t,{render:args=>{
      staged=stageHeight(args.folder,'a');
      products=publish(args);
      endRender?.(args,products.psd);
    }});
    writeFile(path.join(f.root,'data','templates',templateId,'template.psd'),masterBytes);
    endDelivery?.(f.client,()=>products.psd,()=>products.jpg,f);
    const msg=await f.say('制作素材');await f.worker.queue.tail;
    assert.equal(f.runtime.readState(path.join(f.data,hash(msg)),'status.json').status,state);
    assert.deepEqual(fs.readFileSync(staged.template),masterBytes);
    assert.deepEqual(fs.readFileSync(staged.psd),finalBytes);
  });
}

test('本地封面失败后的补做成功，同一轮两次试跑的冗余副本均可清理',async t=>{
  setCleanupSwitch(t);
  let failed,retried;
  const f=await fixture(t,{
    prepareCover:async folder=>{failed=stageCover(folder,'a');throw Error('LOCAL_COVER_FAILED');},
    render:args=>{retried=stageCover(args.folder,'b');publish(args);}
  });
  writeFile(path.join(f.root,'data','templates',templateId,'template.psd'),masterBytes);
  const msg=await f.say('制作科普封面');await f.worker.queue.tail;
  assert.equal(f.runtime.readState(path.join(f.data,hash(msg)),'status.json').status,'completed');
  for(const file of [failed.template,failed.psd,retried.template,retried.psd])assert.equal(fs.existsSync(file),false);
});

test('被替代时拒绝新任务，等待两项在途任务和队尾都收尾，再断开并以 23 退出',async t=>{
  const ids=['running','pending','other'].map(hash);
  const gates=new Map(ids.map(id=>[id,deferred()]));
  const f=await fixture(t,{render:async args=>{
    await gates.get(path.basename(args.folder)).promise;
    publish(args);
  }});
  await f.say('第一份素材',{msgid:'running'});
  await f.say('第二份素材',{msgid:'pending'});
  await f.say('另一位的素材',{sender:'another',msgid:'other'});
  await until(()=>f.calls.renders.length===2);
  assert.deepEqual(f.calls.renders.map(run=>path.basename(run.folder)),[ids[0],ids[2]]);
  f.client.emit('event.disconnected_event');
  f.client.emit('event.disconnected_event');
  await f.say('新任务',{msgid:'refused'});
  assert.equal(fs.existsSync(path.join(f.data,hash('refused'))),false);
  assert.deepEqual(f.calls.lifecycle,[]);
  const health=path.join(f.root,'data','wecom_health.json');
  assert.equal(f.runtime.readJson(health).acceptingNewJobs,false);
  gates.get(ids[0]).resolve();
  await until(()=>f.calls.renders.length===3);
  gates.get(ids[1]).resolve();
  await until(()=>f.worker.queue.pending===1);
  assert.deepEqual(f.calls.lifecycle,[]);
  gates.get(ids[2]).resolve();
  await f.worker.queue.drain();
  await until(()=>f.calls.lifecycle.length===2);
  assert.equal(f.calls.renders.length,3);
  assert.deepEqual(f.calls.lifecycle,['disconnect',23]);
  assert.equal(f.runtime.readJson(health).replacedByOtherConnection,true);
  assert.equal(f.runtime.readJson(health).pending,0);
});

test('恢复时单人满载仍可优先填入其他发送人的任务，腾出名额后接续本人的下一项',async t=>{
  const ids=['a','b','c'].map(letter=>letter.repeat(64));
  const gates=new Map(ids.map(id=>[id,deferred()]));
  const f=await fixture(t,{authenticate:false,render:async args=>{
    await gates.get(path.basename(args.folder)).promise;
    publish(args);
  }});
  f.worker.queue.perSender=1;
  for(const id of ids){
    const {folder}=f.job(id,'queued',{sender:id===ids[2]?'another':'designer'});
    f.runtime.status(folder,{attempts:0});
  }
  f.client.emit('authenticated');
  const started=()=>f.calls.renders.map(run=>path.basename(run.folder));
  await until(()=>started().length===2);
  assert.deepEqual(new Set(started()),new Set([ids[0],ids[2]]));
  gates.get(ids[0]).resolve();
  await until(()=>started().length===3);
  assert.equal(started()[2],ids[1]);
  gates.get(ids[1]).resolve();gates.get(ids[2]).resolve();
  await f.worker.queue.drain();
  assert.equal(f.calls.media.length,3);
});

test('归档和发送后仍清理已移动 PSD 的工作目录里的模板与渲染预览',async t=>{
  setCleanupSwitch(t);
  let staged,preview,jpg,psd;
  const f=await fixture(t,{render:({folder,result})=>{
    staged=stageHeight(folder,'a');
    preview=writeFile(path.join(staged.dir,'reference.png'),Buffer.from('render preview'));
    jpg=writeFile(path.join(folder,'output','asset.jpg'),imageBytes);
    psd=path.join(folder,'output','asset.psd');
    fs.renameSync(staged.psd,psd);
    writeFile(result,JSON.stringify({status:'completed',images:[jpg],note:''}));
  }});
  writeFile(path.join(f.root,'data','templates',templateId,'template.psd'),masterBytes);
  const msg=await f.say('制作素材');await f.worker.queue.drain();
  assert.equal(f.runtime.readState(path.join(f.data,hash(msg)),'status.json').status,'completed');
  for(const file of [staged.psd,staged.template,preview])assert.equal(fs.existsSync(file),false);
  assert.deepEqual(fs.readFileSync(psd),finalBytes);
  assert.equal(fs.lstatSync(psd).nlink,1);assert.deepEqual(fs.readFileSync(jpg),imageBytes);
});

test('工作模板被占用只记 warning，成品仍成功发送',async t=>{
  setCleanupSwitch(t);
  let staged;
  const f=await fixture(t,{render:args=>{staged=stageHeight(args.folder,'a');publish(args);}});
  const master=writeFile(path.join(f.root,'data','templates',templateId,'template.psd'),masterBytes);
  const unlink=fs.unlinkSync;
  t.mock.method(fs,'unlinkSync',file=>{
    if(staged && path.basename(file)==='template.psd' && path.basename(path.dirname(file))===path.basename(staged.dir))
      throw Object.assign(Error('private path'),{code:'EBUSY'});
    return unlink(file);
  });
  const msg=await f.say('制作素材');await f.worker.queue.tail;
  assert.equal(f.runtime.readState(path.join(f.data,hash(msg)),'status.json').status,'completed');
  assert.equal(f.calls.media.length,1);
  assert.deepEqual(fs.readFileSync(staged.template),masterBytes);
  assert.deepEqual(fs.readFileSync(master),masterBytes);
  assert.ok(!fs.existsSync(staged.psd));
  assert.ok(f.calls.logs.some(line=>line.includes('WARNING 临时 PSD 清理跳过 EBUSY')));
  assert.ok(!f.calls.logs.join('\n').includes('private path'));
});

test('关闭自动清理仍完成交付并保留工作 PSD',async t=>{
  setCleanupSwitch(t,'false');
  let staged;
  const f=await fixture(t,{render:args=>{staged=stageHeight(args.folder,'a');publish(args);}});
  writeFile(path.join(f.root,'data','templates',templateId,'template.psd'),masterBytes);
  const msg=await f.say('制作素材');await f.worker.queue.tail;
  assert.equal(f.runtime.readState(path.join(f.data,hash(msg)),'status.json').status,'completed');
  assert.ok(fs.existsSync(staged.template));
  assert.ok(fs.existsSync(staged.psd));
});

test('工作目录联接不得清理别的任务文件',async t=>{
  setCleanupSwitch(t);
  const f=await fixture(t,{render:args=>{
    fs.symlinkSync(path.dirname(otherTemplate),path.join(args.folder,'work'),process.platform==='win32'?'junction':'dir');
    publish(args);
  }});
  writeFile(path.join(f.root,'data','templates',templateId,'template.psd'),masterBytes);
  const otherTemplate=writeFile(path.join(f.data,'b'.repeat(64),'work','template.psd'),masterBytes);
  const msg=await f.say('制作素材');await f.worker.queue.tail;
  assert.equal(f.runtime.readState(path.join(f.data,hash(msg)),'status.json').status,'completed');
  assert.deepEqual(fs.readFileSync(otherTemplate),masterBytes);
  assert.ok(f.calls.logs.some(line=>line.includes('WARNING 临时 PSD 清理跳过 UNSAFE_WORK_PATH')));
});

test('工作目录中的硬链接不能当作临时副本清理',async t=>{
  setCleanupSwitch(t);
  let linked;
  const f=await fixture(t,{render:args=>{
    linked=path.join(args.folder,'work','template.psd');
    fs.mkdirSync(path.dirname(linked));
    fs.linkSync(otherTemplate,linked);
    publish(args);
  }});
  writeFile(path.join(f.root,'data','templates',templateId,'template.psd'),masterBytes);
  const otherTemplate=writeFile(path.join(f.data,'b'.repeat(64),'work','template.psd'),masterBytes);
  const msg=await f.say('制作素材');await f.worker.queue.tail;
  assert.equal(f.runtime.readState(path.join(f.data,hash(msg)),'status.json').status,'completed');
  assert.equal(fs.lstatSync(linked).nlink,2);
  assert.deepEqual(fs.readFileSync(otherTemplate),masterBytes);
  assert.ok(f.calls.logs.some(line=>line.includes('WARNING 临时 PSD 清理跳过 UNSAFE_WORK_PATH')));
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
