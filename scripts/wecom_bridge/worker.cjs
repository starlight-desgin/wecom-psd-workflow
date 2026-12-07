'use strict';
const fs=require('node:fs'), path=require('node:path'), crypto=require('node:crypto');
const {WSClient,generateReqId}=require('@wecom/aibot-node-sdk');
const {acknowledge,finishReply,notify}=require('./notifications.cjs');
const {senderKey,chooseContext,loadPrevious,savePrevious,safeReason,quotedJob}=require('./conversations.cjs');
const {orderedMaterials}=require('./material_sequence.cjs');
const {atomicJson,readJson,readState,writeState,stateFile,status,SerialQueue,recoveryAction,createLimiter}=require('./runtime.cjs');
const {collectMaterials}=require('./intake.cjs');
const {downloadImage,prepareImages,outputFiles,verifyImages,mediaUrlReasons}=require('./safe_media.cjs');
const {MODEL,EFFORT,SERVICE_TIER,effortForRoute,runCodex}=require('./codex_runner.cjs');
const {deliver}=require('./delivery.cjs');
const {archivePrivacy}=require('./privacy.cjs');
const {originalRequest,originalSequence,workflowFor,materialBrief,orderedHeightFields,missingMaterials,promptFor}=require('./template_flow.cjs');
const {prepareLocalCover}=require('./local_cover.cjs');
const {archiveTemplates,outputRoot,withArchiveRetry}=require('./archive.cjs');
const {snapshotWork,cleanupWorkPsds}=require('./work_cleanup.cjs');
const {statusCommand,jobStatusMessage}=require('./job_status.cjs');
const {AdminMenu,adminCommand}=require('./admin_menu.cjs');
const {AdminJobs}=require('./admin_jobs.cjs');

const root=path.resolve(__dirname,'../..'), data=path.join(root,'data','wecom_jobs');
const binding=readJson(path.join(root,'data','wecom_test_group.json'));
fs.mkdirSync(data,{recursive:true});
const concurrency=process.env.WECOM_JOB_CONCURRENCY?.trim();
const queue=new SerialQueue({concurrency:/^[1-3]$/.test(concurrency)?Number(concurrency):2});
let client,botId,connected=false,recovered=false,stopping=false,replacedByOtherConnection=false;
const activeControllers=new Map();
const liveReplies=new Map();
const management=new AdminJobs({data,queue,enqueue:enqueueExisting,cancelActive:cancelLive,health,getClient:()=>client});
const admin=new AdminMenu({control:path.join(root,'data','wecom_control'),binding,log,onIntakeChange:health,
  activity,
  manageJob:(...args)=>management.operate(...args)});
const limitDownload=createLimiter(3);
const serviceStarted=new Date().toISOString();
const workerRevision=crypto.createHash('sha256').update(fs.readFileSync(__filename)).digest('hex');
function activity(){
  const activeJobs=[...activeControllers.keys()];
  return {connected,activeJob:activeJobs[0]||null,activeJobs,ids:[...queue.jobs.keys()]};
}
function health(){
  try{
    const {activeJob,activeJobs}=activity();
    atomicJson(path.join(root,'data','wecom_health.json'),{pid:process.pid,startedAt:serviceStarted,
      updatedAt:new Date().toISOString(),workerRevision,connected,activeJob,activeJobs,maxConcurrency:queue.concurrency,
      pending:queue.pending,model:MODEL,reasoningEffort:EFFORT,requestedServiceTier:SERVICE_TIER,
      features:['height_template','cover_template','photo_privacy','admin_menu'],adminConfigured:!!admin.owner,
      acceptingNewJobs:!stopping && !admin.paused,replacedByOtherConnection,
      enginePath:readJson(path.join(root,'data/settings.json'),{}).engine_path,outputRoot:outputRoot()});
    return true;
  }catch(error){
    // The heartbeat is diagnostic. It must never fail a job or its cleanup.
    const code=/^[A-Z][A-Z0-9_]{1,40}$/.test(error?.code||'')?error.code:'UNKNOWN';
    log('服务状态写入失败 '+code);return false;
  }
}
function log(code,id=''){console.log(new Date().toISOString(),code,id.slice(0,8));}
function cancelLive(id){
  activeControllers.get(id)?.abort();
  const pending=liveReplies.get(id);
  if(pending)void pending.then(reply=>{
    if(reply?.open && Date.now()-reply.started<290000)
      return finishReply(client,reply,'任务 '+id.slice(0,8)+' 已由管理员取消');
  }).catch(()=>log('取消提示发送失败',id));
}
function enqueueExisting(task,folder,reply,prepared=null){
  if(stopping || queue.jobs.has(task.id))return;
  queue.add(task.key,()=>execute(task,folder,reply,prepared)
    .catch(async error=>fail(task,folder,await reply,error)),task.id).finally(()=>{
    if(liveReplies.get(task.id)===reply)liveReplies.delete(task.id);
    health();
  }).catch(()=>log('任务队列异常',task.id));
}
async function limitedDownload(item){
  return limitDownload(()=>downloadImage(item));
}
async function feedback(task,reply,message){
  try{
    if(reply?.open && Date.now()-reply.started<290000)await finishReply(client,reply,message);
    else await notify(client,task.chatid,task.sender,message);
  }catch{log('反馈发送失败',task.id);}
}
const errorNotes={
  TOO_MANY_IMAGES:'图片超过 8 张，请分批发送',TEXT_TOO_LONG:'文案超过 8000 字，请分批发送',
  UNSUPPORTED_TYPE:'目前支持文字、JPG/PNG 图片及图文混排，请用这些格式发送素材',
  UNSUPPORTED_IMAGE:'图片格式不支持，请使用 JPG 或 PNG',IMAGE_TOO_LARGE:'单张图片不能超过 30MB',
  INVALID_IMAGE_DATA:'图片无法正常解码或尺寸过大，请重新发送可正常打开的 JPG/PNG 原图',
  UNSAFE_MEDIA_URL:'图片下载地址不符合要求，请重新发送原图',
  MEDIA_DOWNLOAD_FAILED:'图片下载失败，请重新发送原图',MEDIA_DOWNLOAD_TIMEOUT:'图片下载超时，请重新发送原图',
  MEDIA_REDIRECT:'图片下载链接发生异常跳转，请重新发送原图',
  CODEX_TIMEOUT:'制作超过 12 分钟，任务已停止，素材和已有结果已保留，请联系管理员检查',
  CODEX_FAILED:'制作程序未完成，素材和已有结果已保留，请联系管理员检查',
  CODEX_NOT_FOUND:'制作程序未找到，素材已保留，请联系管理员检查本机 Codex 安装',
  CODEX_NO_RESULT:'制作程序未返回成品清单，素材和已有结果已保留，请联系管理员检查',
  INVALID_RESULT:'制作返回的成品清单未通过核对，请管理员重试本任务',
  INVALID_OUTPUT:'成品文件未通过核对，请管理员重试本任务',
  EMPTY_TRIGGER:'目前无法读取此前未 @ 机器人的群消息。请将文案和照片合在一条消息里 @素材处理，或引用含素材的消息后 @素材处理',
  QUOTED_TASK_UNAVAILABLE:'引用的任务不属于你或无法唯一确定，请引用你自己的原素材消息后说明修改要求',
  PRIVACY_REVIEW_REQUIRED:'隐私图片尚未全部通过复查，未发送成品，请管理员检查本次任务',
  PRIVACY_ARCHIVE_CONFLICT:'隐私图片已保留，归档遇到同名冲突，请管理员检查',
  ARCHIVE_FAILED:'成品已生成，但共享目录写入校验未通过，本机结果已保留，请管理员检查',
  ARCHIVE_PSD_MISSING:'成品缺少与 JPG 对应的可编辑 PSD，暂未发送，已保留本机结果供管理员检查',
  ARCHIVE_CONFLICT:'共享目录存在不同内容的同名成品，本次结果已保留，请管理员检查',
};

async function answerStatus(frame,token,id){
  const receipt=path.join(root,'data','wecom_control','_queries',id+'.json');
  if(fs.existsSync(receipt))return;
  fs.mkdirSync(path.dirname(receipt),{recursive:true});
  // Record the attempt before sending so a repeated callback cannot reply twice
  // when the first receipt is uncertain. Queries never enter the render queue.
  atomicJson(receipt,{status:'query_sending',target:token,updatedAt:new Date().toISOString()});
  await client.replyStream({headers:{req_id:frame.headers?.req_id}},generateReqId('stream'),
    jobStatusMessage(data,frame.body.chatid,token),true);
  atomicJson(receipt,{status:'query_replied',target:token,updatedAt:new Date().toISOString()});
  log('任务状态已查询',id);
}

function accept(frame){
  const body=frame.body||{};
  if(stopping || body.msgtype==='event' || body.chattype!=='group' || body.chatid!==binding.chatid ||
    typeof body.msgid!=='string' || !body.msgid || body.msgid.length>256 ||
    typeof body.from?.userid!=='string' || !body.from.userid || body.from.userid.length>256 ||
    body.aibotid && body.aibotid!==botId)return;
  const id=crypto.createHash('sha256').update(body.msgid).digest('hex'),folder=path.join(data,id);
  if(fs.existsSync(folder) || admin.handled(id))return;
  const command=adminCommand(body);
  if(command){
    void admin.handleText(client,frame,id,command).catch(()=>log('管理回复未确认',id));return;
  }
  const query=statusCommand(body);
  if(query){
    void answerStatus(frame,query,id).catch(()=>log('状态查询回复未确认',id));return;
  }
  if(admin.paused){
    void admin.handleText(client,frame,id,{action:'intakePaused'}).catch(()=>log('暂停接单提示未确认',id));return;
  }
  const sender=body.from.userid,key=senderKey(body.chatid,sender);
  if(!queue.canAccept(key)){
    void notify(client,body.chatid,sender,'当前任务较多，请稍后再发（每人最多 4 项待处理任务）').catch(()=>{});return;
  }
  fs.mkdirSync(folder);
  const task={version:2,id,chatid:body.chatid,sender,key,receivedAt:new Date().toISOString(),ready:false};
  writeState(folder,'task.json',task);status(folder,{status:'preparing',attempts:0});
  const replyPromise=acknowledge(client,{headers:{req_id:frame.headers?.req_id}},queue.willWait(key),id)
    .then(reply=>{writeState(folder,'reply.json',reply);return reply;})
    .catch(()=>{log('开始提示发送失败',id);return null;});
  liveReplies.set(id,replyPromise);
  const prepared=(async()=>{
    const materials=collectMaterials(body);
    if(materials.empty)throw Error('EMPTY_TRIGGER');
    task.currentText=materials.currentText;task.hasQuote=materials.hasQuote;task.quoteText=materials.quoteText;
    task.quoteItems=materials.quoteItems;
    fs.writeFileSync(path.join(folder,'request.txt'),materials.request,'utf8');
    // Download promptly while preceding jobs run: temporary URLs expire.
    const images=await prepareImages({folder,pictures:materials.pictures,download:limitedDownload,
      verify:async files=>{task.imageSizes=await verifyImages(files,{sizes:true});}});
    task.sequence=orderedMaterials(materials.items,images);
    atomicJson(path.join(folder,'message_sequence.json'),task.sequence);
    task.images=images;task.ready=true;task.readyAt=new Date().toISOString();writeState(folder,'task.json',task);
    if(readState(folder,'status.json',{}).status!=='cancelled')
      status(folder,{status:'queued',prepareMs:Date.now()-Date.parse(task.receivedAt)});
    return task;
  })();
  prepared.catch(()=>{});
  enqueueExisting(task,folder,replyPromise,prepared);
  log('已接收',id);health();
}

async function fail(task,folder,reply,error){
  const code=Object.hasOwn(errorNotes,error.message)?error.message:'TASK_FAILED';
  const current=readState(folder,'status.json',{});
  if(current.status==='cancelled' || error.message==='JOB_CANCELLED')return;
  if(['sending','delivery_unknown','completed'].includes(current.status)){
    if(current.status!=='completed')status(folder,{status:'delivery_unknown'});
    log('保留发送核查记录',task.id);return;
  }
  const osCode=error.cause?.code ?? error.code;
  const systemCode=/^(?:E[A-Z0-9_]{1,30}|UNKNOWN)$/.test(osCode||'')?osCode:null;
  const mediaReason=code==='UNSAFE_MEDIA_URL' && mediaUrlReasons.has(osCode)?osCode:null;
  status(folder,{status:code==='EMPTY_TRIGGER'?'needs_info':code==='CODEX_TIMEOUT'?'timed_out':'failed',errorCode:code,systemCode,mediaReason});
  await feedback(task,reply,errorNotes[code]||'处理未完成，素材和记录已保留，请联系管理员检查');
  log([code,mediaReason||systemCode,mediaReason==='DNS_FAKE_IP_198_18'?'疑似本机代理 Fake-IP 拦截企微图片下载':null]
    .filter(Boolean).join(' '),task.id);
}


async function execute(task,folder,reply,preparedMaterials=null){
  const controller=new AbortController();
  const warnCleanup=message=>log(message,task.id);
  let workBefore=null,executionStarted=null;
  let progressTimer;
  try{
    activeControllers.set(task.id,controller);health();
    if(preparedMaterials){reply=await reply;await preparedMaterials;}
    if(controller.signal.aborted || readState(folder,'status.json',{}).status==='cancelled')return;
    executionStarted=Date.now();
    const queuedAt=readState(folder,'status.json',{}).retryQueuedAt || task.readyAt;
    if(queuedAt)status(folder,{queueWaitMs:Math.max(0,executionStarted-Date.parse(queuedAt))});
    // Earlier worker versions may already have queued a status command. Resolve
    // those without running Codex or replacing the sender's revision target.
    const query=statusCommand({msgtype:'text',text:{content:task.currentText}});
    if(query && !task.images.length){
      await feedback(task,reply,jobStatusMessage(data,task.chatid,query));
      status(folder,{status:'queried',queryTarget:query});return;
    }
    const request=originalRequest(folder,task);
    const current=readState(folder,'status.json',{});
    const orderedFields=!current.adminRun && !task.hasQuote && task.images.length===2 ?
      orderedHeightFields(originalSequence(folder,task),task):null;
    let previous=null;
    const context=readState(folder,'context.json');
    const named=!context?.previous && quotedJob(data,task.key,task.currentText,true);
    if(named){
      if(named===folder)throw Error('QUOTED_TASK_UNAVAILABLE');
      previous=named;
    }else if(context && Object.hasOwn(context,'previous')){
      // An explicitly fresh job stays fresh even if its sender later created another task.
      if(context.previous!==null){
        if(!/^[a-f0-9]{64}$/.test(context.previous))throw Error('CONTEXT_OWNER_MISMATCH');
        const candidate=path.join(data,context.previous),owner=readState(candidate,'task.json');
        if(owner?.key!==task.key)throw Error('CONTEXT_OWNER_MISMATCH');
        previous=candidate;
      }
    }else if(task.hasQuote){
      // A quote is an explicit target. Do not merge it with an unrelated latest job.
      previous=quotedJob(data,task.key,task.quoteText);
    }else if(!orderedFields){
      const last=loadPrevious(data,task.key),hasPrevious=!!last && last!==folder;
      const lastStatus=hasPrevious?readState(last,'status.json',{}).status:null;
      const route=chooseContext(request,task.images.length,lastStatus,hasPrevious);
      if(route==='revision'){
        if(readState(last,'task.json')?.key!==task.key)throw Error('CONTEXT_OWNER_MISMATCH');
        previous=last;
      }else if(route==='missing'){
        status(folder,{status:'needs_info'});await feedback(task,reply,'未找到你的原任务，请引用原素材消息后说明修改要求并 @素材处理');return;
      }
    }
    writeState(folder,'context.json',{previous:previous?path.basename(previous):null});
    savePrevious(data,task.key,folder);
    const previousTask=previous?readState(previous,'task.json',{}):null;
    task.workflow=orderedFields && !previous?'height':workflowFor(task,request,previousTask);
    if(!task.kind || task.kind==='template' || task.kind==='photo_privacy')
      task.kind=task.workflow==='photo_privacy'?'photo_privacy':'template';
    writeState(folder,'task.json',task);
    const out=path.join(folder,'output');fs.mkdirSync(out,{recursive:true});
    const schema=path.join(folder,'schema.json'),canonical=path.join(folder,'result.json');
    if(current.adminRun && !/^[a-f0-9]{64}$/.test(current.adminRun))throw Error('INVALID_RESULT');
    const result=current.adminRun?path.join(folder,'result-retry-'+current.adminRun+'.json'):canonical;
    const missing=missingMaterials(task,task.workflow,previous);
    if(!fs.existsSync(result) && missing){
      atomicJson(result,{status:'needs_info',images:[],note:missing});
      status(folder,{route:'local_needs_info'});
    }
    if(!fs.existsSync(result)){
      const attempts=(current.attempts||0)+1;if(attempts>(current.adminAttemptLimit||2))throw Error('CODEX_FAILED');
      status(folder,{status:'processing',attempts,route:task.workflow,model:MODEL,reasoningEffort:null,requestedServiceTier:SERVICE_TIER});
      if(task.kind==='template')workBefore=await snapshotWork(data,folder,warnCleanup);
      let lastProgress=Date.now(),updates=0;
      progressTimer=setInterval(()=>{
        if(!controller.signal.aborted && reply?.open && Date.now()-reply.started<250000 && ++updates<=3){
          client.replyStream(reply.frame,reply.streamId,'正在制作并检查图片（任务 '+task.id.slice(0,8)+'）',false).catch(()=>{});
        }
        health();
      },60000);
      let prepared=null;
      if(task.workflow==='cover' && !previous && !task.hasQuote && !task.images.length && attempts===1 && !current.adminRun){
        try{prepared=await prepareLocalCover(folder,request,controller.signal);}
        catch(error){
          if(controller.signal.aborted)throw error;
          log('本地封面未完成 转封面制作',task.id);
        }
      }
      const fields=task.workflow==='height' && !previous ? orderedFields:null;
      if(fields)atomicJson(path.join(folder,'height-fields.json'),fields);
      const route=prepared?'local_cover_review':fields?'height_fields':task.workflow;
      const images=prepared?prepared.map(item=>item.preview):task.images;
      const effort=effortForRoute({route,previous:previous || task.hasQuote,adminRun:current.adminRun,attempts,
        hasAdditionalInstructions:Boolean(fields?.additionalPictureInstructions),hasImages:task.images.length>0});
      status(folder,{route,reasoningEffort:effort,coverReviewFiles:prepared?prepared.map(item=>path.basename(item.jpg)):null,
        coverReviewResult:prepared?path.basename(result):null});
      atomicJson(schema,{type:'object',properties:{status:{type:'string',enum:['completed','needs_info','failed']},
        images:{type:'array',items:{type:'string'}},note:{type:'string'}},required:['status','images','note'],additionalProperties:false});
      const materials=prepared?request:fields?null:materialBrief(folder,task,request);
      const prompt=promptFor(folder,previous,task.workflow,materials,
        prepared,fields && {...fields,尺寸:task.imageSizes})+(current.adminRun?
        '\n管理员重试：先复核当前 output 和 work，仅修复未通过的项目。':'');
      await runCodex({folder,schema,result,images,prompt,route,effort,signal:controller.signal,
        timeoutMs:Math.max(1,12*60*1000-(Date.now()-executionStarted)),onProgress:()=>{
        if(Date.now()-lastProgress>15000){lastProgress=Date.now();status(folder,{lastActivityAt:new Date().toISOString()});}
      }});
    }
    clearInterval(progressTimer);progressTimer=null;
    if(controller.signal.aborted)return;
    const answer=readJson(result);
    if(!answer || !['completed','needs_info','failed'].includes(answer.status) || typeof answer.note!=='string')throw Error('INVALID_RESULT');
    const review=readState(folder,'status.json',{});
    if(answer.status==='completed' && review.coverReviewResult===path.basename(result)){
      const names=review.coverReviewFiles;
      if(!Array.isArray(names) || !names.length || !Array.isArray(answer.images))throw Error('INVALID_RESULT');
      if(!answer.images.length){
        // An accepted local cover batch already has a trusted file list in input
        // order. Persist the normal result contract, including after a restart.
        answer.images=names.map(name=>path.join(out,name));
        atomicJson(result,answer);
      }else if(answer.images.length!==names.length)throw Error('INVALID_RESULT');
    }
    if(result!==canonical)atomicJson(canonical,answer);
    if(answer.status!=='completed'){
      if(review.route!=='local_needs_info')log('模型返回 '+answer.status,task.id);
      status(folder,{status:answer.status,note:answer.note.slice(0,1000)});
      await feedback(task,reply,answer.status==='needs_info'?'素材需补充：'+safeReason(answer.note)+'。请引用原素材补充后 @素材处理':'处理未完成，素材已保留，请联系管理员检查');return;
    }
    let files;
    try{files=outputFiles(out,answer.images);}
    catch(error){if(error.code)throw new Error('INVALID_OUTPUT',{cause:error});throw error;}
    await verifyImages(files.map(f=>f.real));
    if(controller.signal.aborted)return;
    const archiveStarted=Date.now();
    const archived=await withArchiveRetry(()=>task.kind==='photo_privacy'
      ? archivePrivacy({folder,files,expected:task.images}) : archiveTemplates({folder,files,workflow:task.workflow}),controller.signal);
    if(controller.signal.aborted)return;
    status(folder,{status:'ready',total:files.length,archiveMs:Date.now()-archiveStarted});
    const deliveryStarted=Date.now();
    const delivered=await deliver({client,folder,chatid:task.chatid,sender:task.sender,reply,files,
      note:answer.note,notifyCompletion:current.notifyCompletion!==false});
    const finalState=status(folder,{deliveryMs:Date.now()-deliveryStarted});
    if(delivered && finalState.status==='completed' && !controller.signal.aborted && workBefore)
      await cleanupWorkPsds({jobsRoot:data,folder,before:workBefore,images:files,psdSources:archived?.psdSources,warn:warnCleanup});
    if(!delivered)await feedback(task,reply,'图片已制作，但发送未完成或回执不确定，已保留成品供管理员核查');
    log(delivered?'成品已发送':'成品待核查',task.id);
  }finally{
    clearInterval(progressTimer);activeControllers.delete(task.id);
    try{if(executionStarted!==null)status(folder,{executeMs:Date.now()-executionStarted});}finally{health();}
  }
}

async function recover(){
  const jobs=fs.readdirSync(data,{withFileTypes:true}).filter(e=>e.isDirectory()&&/^[a-f0-9]{64}$/.test(e.name))
    .map(e=>path.join(data,e.name)).sort((a,b)=>fs.statSync(a).birthtimeMs-fs.statSync(b).birthtimeMs);
  let deferred=[],notices=Promise.resolve();
  const noticeLater=(task,send)=>{
    notices=notices.then(()=>{if(!stopping)return send();}).catch(()=>log('任务记录需检查',task.id));
  };
  const enqueueRecovered=({task,folder,reply})=>{
    enqueueExisting(task,folder,reply);
    log('恢复待处理任务',task.id);
  };
  for(const folder of jobs){
    if(stopping)break;
    try{
      const task=readState(folder,'task.json');
      if(!task || task.version!==2 || task.chatid!==binding.chatid || task.id!==path.basename(folder) || task.key!==senderKey(task.chatid,task.sender))continue;
      const current=readState(folder,'status.json',{});
      const action=recoveryAction(current.status,fs.existsSync(path.join(folder,'result.json')));
      if(action==='hold'){
        status(folder,{status:'delivery_unknown'});
        if(!current.recoveryNoticeAttempted)noticeLater(task,()=>{
          if(readState(folder,'status.json',{}).status!=='delivery_unknown')return;
          status(folder,{recoveryNoticeAttempted:true});
          return feedback(task,null,'任务 '+task.id.slice(0,8)+' 的发送回执不确定，已保留成品，请管理员核查，暂不重复发送');
        });
        log('发送回执需人工核查',task.id);continue;
      }
      if(action==='skip')continue;
      const reply=readState(folder,'reply.json');
      if(action==='missing_materials' || !task.ready){
        status(folder,{status:'needs_info',note:'服务中断时素材未下载完整'});
        noticeLater(task,()=>feedback(task,reply,'服务中断时素材未下载完整，请引用原素材重新 @素材处理'));continue;
      }
      const entry={task,folder,reply};
      if(queue.canAccept(task.key))enqueueRecovered(entry);
      else deferred.push(entry);
    }catch{log('任务记录需检查',path.basename(folder));}
  }
  // A full sender's backlog must leave room for other senders to recover first.
  while(deferred.length && !stopping){
    await queue.waitForRelease();
    if(stopping)break;
    deferred=deferred.filter(entry=>{
      const {task,folder}=entry;
      try{
        if(queue.jobs.has(task.id))return false;
        const action=recoveryAction(readState(folder,'status.json',{}).status,fs.existsSync(path.join(folder,'result.json')));
        if(action!=='process' && action!=='deliver')return false;
        if(!queue.canAccept(task.key))return true;
        enqueueRecovered(entry);
      }catch{log('任务记录需检查',task.id);}
      return false;
    });
  }
  await notices;
}
async function stopReplaced(){
  if(stopping)return;
  stopping=true;connected=false;replacedByOtherConnection=true;
  health();log('被其他连接替代，停止接收新任务');
  await queue.drain();
  try{await client.disconnect();}
  catch{log('关闭连接失败');}
  finally{health();process.exit(23);}
}
function start(){
let input='';process.stdin.setEncoding('utf8');
process.stdin.on('data',chunk=>{input+=chunk;if(input.length>16384)process.exit(1);});
process.stdin.on('end',()=>{
  const credentials=JSON.parse(input);input='';botId=credentials.bot_id;
  client=new WSClient({botId,secret:credentials.secret,maxReconnectAttempts:-1,maxReplyQueueSize:30,
    logger:{debug(){},info(){},warn(){},error(){}}});
  client.on('authenticated',()=>{
    if(stopping)return;
    connected=true;log('已连接测试群机器人');health();
    if(!recovered){recovered=true;recover().catch(()=>log('恢复任务失败'));}
  });
  client.on('disconnected',()=>{connected=false;health();log('连接已断开');});
  client.on('reconnecting',()=>{connected=false;health();log('正在重连');});
  client.on('error',()=>log('连接或认证错误'));
  client.on('event.disconnected_event',()=>void stopReplaced());
  client.on('event.template_card_event',frame=>{
    if(!stopping)void admin.handleCard(client,frame,botId).catch(()=>log('管理卡片回复未确认'));
  });
  client.on('message',frame=>{try{accept(frame);}catch{log('消息接入失败');}});
  health();client.connect();setInterval(health,30000).unref();
});
}
if(require.main===module)start();
module.exports={promptFor};
