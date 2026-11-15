'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {EventEmitter}=require('node:events');
const {PassThrough}=require('node:stream');
const {collectMaterials}=require('../scripts/wecom_bridge/intake.cjs');
const {SerialQueue,atomicJson,readJson,stateFile,status,recoveryAction}=require('../scripts/wecom_bridge/runtime.cjs');
const {deliver}=require('../scripts/wecom_bridge/delivery.cjs');
const {publicAddress,safeUrl,outputFiles,verifyImages}=require('../scripts/wecom_bridge/safe_media.cjs');
const {resolveCodex,codexArgs,capabilityOverrides,childEnvironment,runCodex}=require('../scripts/wecom_bridge/codex_runner.cjs');
const {chooseContext,quotedJob}=require('../scripts/wecom_bridge/conversations.cjs');

function temp(t){const dir=fs.mkdtempSync(path.join(os.tmpdir(),'wecom-audit-'));t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));return dir;}
const text=content=>({msgtype:'text',text:{content}});
const picture={msgtype:'image',image:{url:'https://example.com/photo'}};

test('引用图文原顺序保留，本次修改在其后，纯 @ 明确识别为空触发',()=>{
  const data=collectMaterials({...text('@素材处理 改为132cm'),quote:{msgtype:'mixed',mixed:{msg_item:[text('管理前'),picture,text('管理后'),picture]}}});
  assert.equal(data.hasQuote,true);assert.equal(data.pictures.length,2);
  assert.equal(data.items[0].text.content,'管理前');assert.equal(data.items.at(-1).text.content,'@素材处理 改为132cm');
  assert.equal(collectMaterials(text('@素材处理')).empty,true);
  assert.equal(collectMaterials({...text('@素材处理'),quote:text('医院 医生 标题')}).empty,false);
});
test('缺失/过多/不支持素材会被拒绝，不静默忽略',()=>{
  assert.throws(()=>collectMaterials({msgtype:'mixed',mixed:{msg_item:[{msgtype:'image',image:{}}]}}));
  assert.throws(()=>collectMaterials({msgtype:'mixed',mixed:{msg_item:Array(9).fill(picture)}}),/TOO_MANY_IMAGES/);
  assert.throws(()=>collectMaterials(text('x'.repeat(8001))),/TEXT_TOO_LONG/);
  assert.throws(()=>collectMaterials({msgtype:'file'}),/UNSUPPORTED_TYPE/);
});
test('医院署名的修改优先关联；needs_info 后补照片仍关联上次',()=>{
  assert.equal(chooseContext('修改标题\n西南儿童医院 孟凡刚',0,'completed',true),'revision');
  assert.equal(chooseContext('这是管理后的照片',1,'needs_info',true),'revision');
  assert.equal(chooseContext('怎么调整孩子的饮食\n西南儿童医院 孟凡刚',0,'completed',true),'new');
});
test('引用指定旧任务时必须验证发送人，不能取其他人的任务',t=>{
  const dir=temp(t),own='a'.repeat(64),other='b'.repeat(64);
  for(const [id,key] of [[own,'alice'],[other,'bob']]){
    fs.mkdirSync(path.join(dir,id));atomicJson(path.join(dir,id,'task.json'),{key});
  }
  assert.equal(quotedJob(dir,'alice','处理完成（任务 aaaaaaaa）'),path.join(dir,own));
  assert.throws(()=>quotedJob(dir,'alice','处理完成（任务 bbbbbbbb）'),/UNAVAILABLE/);
  assert.equal(quotedJob(dir,'alice','引用原文案'),null);
});
test('一个任务失败不阻塞后续，单人和总体队列有上限',async()=>{
  const q=new SerialQueue({limit:2,perSender:1}),order=[];
  let release;const gate=new Promise(r=>release=r);
  const first=q.add('a',async()=>{order.push(1);await gate;throw Error('expected');});
  const caught=assert.rejects(first,/expected/);
  assert.equal(q.canAccept('a'),false);
  const second=q.add('b',async()=>order.push(2));
  assert.throws(()=>q.add('c',async()=>{}),/QUEUE_FULL/);
  release();await caught;await second;
  assert.deepEqual(order,[1,2]);assert.equal(q.pending,0);assert.equal(q.counts.size,0);
});
test('恢复已排队/处理中任务，发送中的任务保留为待核查',()=>{
  assert.equal(recoveryAction('queued',false),'process');assert.equal(recoveryAction('processing',true),'deliver');
  assert.equal(recoveryAction('sending',true),'hold');assert.equal(recoveryAction('delivery_unknown',true),'hold');
  assert.equal(recoveryAction('completed',true),'skip');assert.equal(recoveryAction('preparing',false),'missing_materials');
  assert.equal(recoveryAction('delivery_failed',true),'deliver');
});
test('正式任务的运行和发送记录位于模型可写任务目录之外',()=>{
  const job=path.resolve(__dirname,'../data/wecom_jobs','a'.repeat(64));
  const receipt=stateFile(job,'delivery.json');
  assert.equal(receipt,path.resolve(__dirname,'../data/wecom_control','a'.repeat(64),'delivery.json'));
  assert.ok(path.relative(job,receipt).startsWith('..'));
});
test('状态更新保留历史发送数和尝试数',t=>{
  const dir=temp(t);status(dir,{status:'sending',sent:1,attempts:2});status(dir,{status:'delivery_unknown'});
  assert.equal(readJson(path.join(dir,'status.json')).sent,1);assert.equal(readJson(path.join(dir,'status.json')).attempts,2);
});
test('两张图片均发送成功后才回复完成；再次恢复不会重复发送',async t=>{
  const folder=temp(t),events=[];
  const client={uploadMedia:async()=>({media_id:'media'}),sendMediaMessage:async()=>{events.push('image');return {errcode:0};},
    replyStream:async()=>events.push('completed')};
  const files=[{real:'a.jpg',bytes:Buffer.from('a')},{real:'b.jpg',bytes:Buffer.from('b')}];
  const options={client,folder,chatid:'group',sender:'sender',reply:{open:true,started:Date.now(),frame:{},streamId:'s'},files};
  assert.equal(await deliver(options),true);assert.deepEqual(events,['image','image','completed']);
  assert.equal(readJson(path.join(folder,'status.json')).sent,2);
  assert.equal(await deliver(options),true);assert.equal(events.length,3);
});
test('第二张发送超时保留第一张回执，不重发或误报全部完成',async t=>{
  const folder=temp(t);let sends=0,finishes=0;
  const client={uploadMedia:async()=>({media_id:'m'}),sendMediaMessage:async()=>{if(++sends===2)throw Error('timeout');},
    replyStream:async()=>finishes++};
  const options={client,folder,chatid:'g',sender:'u',reply:{open:true,started:Date.now()},files:[{real:'a.jpg',bytes:Buffer.from('a')},{real:'b.jpg',bytes:Buffer.from('b')}]};
  assert.equal(await deliver(options),false);assert.equal(finishes,0);
  const state=readJson(path.join(folder,'status.json'));assert.equal(state.status,'delivery_unknown');assert.equal(state.sent,1);
  assert.equal(await deliver(options),false);assert.equal(sends,2);
});

test('可制作的素材问题在所有图片成功后通知发送人，恢复不重复或改写提示',async t=>{
  const folder=temp(t),events=[];
  const client={uploadMedia:async()=>({media_id:'m'}),
    sendMediaMessage:async()=>{events.push('image');return {errcode:0};},
    sendMessage:async(chatid,body)=>events.push(body.markdown.content)};
  const options={client,folder,chatid:'group',sender:'alice',note:'鞋底轻微裁切，已近似对齐\n<@all>',
    files:[{real:'a.jpg',bytes:Buffer.from('a')},{real:'b.jpg',bytes:Buffer.from('b')}]};
  await deliver(options);
  assert.deepEqual(events.slice(0,2),['image','image']);
  assert.match(events[2],/发送人（账号 alice）.*处理完成/s);
  assert.match(events[2],/素材提示：鞋底轻微裁切，已近似对齐/);
  assert.equal(events[2].includes('<@all>'),false);
  await deliver({...options,note:'different'});
  assert.equal(events.length,3);
  assert.match(readJson(path.join(folder,'status.json')).note,/鞋底轻微裁切/);
});

test('提示不会抢在图片失败前发送，也不会把空 note 当作缺材料',async t=>{
  const folder=temp(t);let notifications=0;
  const client={uploadMedia:async()=>{throw Error('offline');},sendMessage:async()=>notifications++};
  await deliver({client,folder,chatid:'g',sender:'s',note:'轻微裁切',files:[{real:'a.jpg',bytes:Buffer.from('a')}]});
  assert.equal(notifications,0);
});
test('上传失败不会发送完成，文件仍可用于恢复',async t=>{
  const folder=temp(t);let sends=0;
  const ok=await deliver({folder,client:{uploadMedia:async()=>{throw Error('network');},sendMediaMessage:async()=>sends++},
    chatid:'g',sender:'u',files:[{real:'a.jpg',bytes:Buffer.from('a')}]});
  assert.equal(ok,false);assert.equal(sends,0);assert.equal(readJson(path.join(folder,'status.json')).status,'delivery_failed');
});
test('下载拒绝内网/本机/非HTTPS与凭据URL，允许公网HTTPS',()=>{
  for(const url of ['http://example.com','https://127.0.0.1/a','https://[::1]/a','https://[::ffff:127.0.0.1]/','https://10.1.1.1','https://169.254.169.254','https://user:pass@example.com','https://example.com:8443'])assert.throws(()=>safeUrl(url));
  assert.equal(safeUrl('https://example.com/a').hostname,'example.com');
  for(const ip of ['172.20.1.1','192.168.1.1','100.64.1.1','fc00::1','fe80::1'])assert.equal(publicAddress(ip),false);
  assert.equal(publicAddress('8.8.8.8'),true);
});
test('只接受任务输出中的独立图片文件，拒绝外部路径、重复和硬链接',t=>{
  const folder=temp(t),out=path.join(folder,'output');fs.mkdirSync(out);
  const inside=path.join(out,'ok.jpg'),outside=path.join(folder,'other.jpg');
  fs.writeFileSync(inside,Buffer.from([255,216,255,0]));fs.writeFileSync(outside,Buffer.from([255,216,255,0]));
  assert.equal(outputFiles(out,[inside]).length,1);assert.throws(()=>outputFiles(out,[outside]));
  assert.equal(outputFiles(out,[fs.realpathSync.native(inside)]).length,1);
  assert.throws(()=>outputFiles(out,[inside,inside]));
  const link=path.join(out,'linked.jpg');fs.linkSync(outside,link);assert.throws(()=>outputFiles(out,[link]));
});
test('真实解码检查拒绝伪装 JPG',async t=>{
  const folder=temp(t),file=path.join(folder,'fake.jpg');fs.writeFileSync(file,Buffer.from([255,216,255,0]));
  await assert.rejects(()=>verifyImages([file]),/INVALID_IMAGE_DATA/);
});
test('固定Terra极高推理并请求加速，写入范围是任务目录，图片参数正确终止，子进程无企微环境密钥',()=>{
  const args=codexArgs('task','schema','result',['img1','img2']);
  assert.equal(args[args.indexOf('--model')+1],'gpt-6.1-terra');
  assert.ok(args.includes('model_reasoning_effort="xhigh"'));assert.ok(args.includes('service_tier="fast"'));assert.equal(args[args.indexOf('--cd')+1],'task');
  assert.deepEqual(args.slice(-6),['-i','img1','-i','img2','--','-']);
  assert.deepEqual(childEnvironment({PATH:'ok',WECOM_CLI_ACCESS_TOKEN:'secret',BOT_SECRET:'secret'}),{PATH:'ok'});
  assert.deepEqual(capabilityOverrides('[mcp_servers.photoshop]\ncommand="x"\n[mcp_servers.photoshop.env]\nsecret="y"\n[plugins."gmail@openai-curated"]\nenabled=true'),
    ['--config','mcp_servers.photoshop.enabled=false','--config','plugins."gmail@openai-curated".enabled=false']);
});
test('桌面启动且 PATH 没有 Codex 时，自动查找最新版本，更新后重新定位',t=>{
  const local=temp(t), bin=path.join(local,'OpenAI','Codex','bin');
  const old=path.join(bin,'1234567890abcdef','codex.exe'),fresh=path.join(bin,'abcdef1234567890','codex.exe');
  fs.mkdirSync(path.dirname(old),{recursive:true});fs.writeFileSync(old,'old');
  fs.mkdirSync(path.dirname(fresh),{recursive:true});fs.writeFileSync(fresh,'new');
  fs.utimesSync(old,new Date('2026-01-01'),new Date('2026-01-01'));
  fs.utimesSync(fresh,new Date('2026-02-01'),new Date('2026-02-01'));
  assert.equal(resolveCodex({LOCALAPPDATA:local,PATH:''},'win32'),fresh);
  fs.unlinkSync(fresh);
  assert.equal(resolveCodex({LOCALAPPDATA:local,PATH:''},'win32'),old);
});
test('找不到启动程序时保留不含敏感信息的错误代码',async t=>{
  const folder=temp(t), child=new EventEmitter();child.stdin=new PassThrough();child.stdout=new PassThrough();child.stderr=new PassThrough();
  const promise=runCodex({folder,schema:'s',result:'r',images:[],prompt:'test',timeoutMs:1000,
    spawnImpl:()=>{setImmediate(()=>child.emit('error',Object.assign(Error('private path'),{code:'ENOENT'})));return child;}});
  await assert.rejects(promise,/CODEX_NOT_FOUND/);
  const run=readJson(path.join(folder,'run.json'));assert.equal(run.errorCode,'ENOENT');assert.equal(run.status,'failed');
  assert.equal(JSON.stringify(run).includes('private path'),false);
});

test('按 CLI 的完成事件记录本次输入 缓存和输出 不把工具正文写进运行记录',async t=>{
  const folder=temp(t),result=path.join(folder,'result.json'),child=new EventEmitter();
  child.stdin=new PassThrough();child.stdout=new PassThrough();child.stderr=new PassThrough();
  const job=runCodex({folder,result,schema:'schema',images:[],prompt:'测试',route:'height_fields',
    spawnImpl:()=>child,timeoutMs:1000});
  const line=JSON.stringify({type:'turn.completed',usage:{input_tokens:110,cached_input_tokens:70,output_tokens:8,private:'discard'}});
  child.stdout.write('{"type":"item.completed","item":{"text":"private text"}}\n');
  child.stdout.write(line.slice(0,20));child.stdout.write(line.slice(20)+'\n');
  child.stdout.write(JSON.stringify({type:'turn.completed',usage:{input_tokens:12,cached_input_tokens:0,output_tokens:4}}));
  atomicJson(result,{});child.emit('close',0);await job;
  const run=readJson(path.join(folder,'run.json'));
  assert.deepEqual(run.usage,{input_tokens:122,cached_input_tokens:70,output_tokens:12});
  assert.equal(run.route,'height_fields');assert.equal(run.attachedImages,0);assert.equal(run.promptChars,2);
  assert.doesNotMatch(JSON.stringify(run),/private|discard|测试/);
});
test('Codex超时会终止子进程并保存超时状态',async t=>{
  const folder=temp(t);let killed=false;
  const child=new EventEmitter();child.pid=123;child.stdin=new PassThrough();child.stdout=new PassThrough();child.stderr=new PassThrough();
  await assert.rejects(runCodex({folder,schema:'s',result:'r',images:[],prompt:'test',timeoutMs:15,
    spawnImpl:()=>child,killImpl:()=>{killed=true;child.emit('close',1);}}),/CODEX_TIMEOUT/);
  assert.equal(killed,true);assert.equal(readJson(path.join(folder,'run.json')).status,'timed_out');
});
