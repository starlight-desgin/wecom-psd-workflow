'use strict';
const fs=require('node:fs');
const path=require('node:path');
const os=require('node:os');
const {spawn}=require('node:child_process');
const {atomicJson,atomicText,stateFile}=require('./runtime.cjs');
const MODEL='gpt-6.1-terra', EFFORT='xhigh', SERVICE_TIER='fast';
const allowedEfforts=new Set(['low','medium','high','xhigh']);
const STDERR_LIMIT=4096;
const stderrCategories=[
  ['RATE_LIMIT',/\brate[ _-]limit(?:ed)?\b|\b429 too many requests\b/i],
  ['AUTHENTICATION',/\b(?:401 unauthorized|403 forbidden|authentication failed|invalid.api.key)\b/i],
  ['CONTEXT_LIMIT',/\b(?:context length exceeded|context window exceeded|maximum context length)\b/i],
  ['SANDBOX',/\b(?:sandbox (?:denied|violation)|workspace write denied)\b/i],
  ['NETWORK',/\b(?:ETIMEDOUT|ECONNREFUSED|ECONNRESET|connection (?:reset|refused)|request timed out)\b/i],
  ['SERVICE_UNAVAILABLE',/\b(?:502 bad gateway|503 service unavailable|504 gateway timeout)\b/i],
  ['FILESYSTEM',/\b(?:EACCES|EPERM|EBUSY|ENOSPC|permission denied|no space left)\b/i],
  ['PANIC',/\bpanicked at\b|\bpanic:/i],
];

function stderrSummary(tail){
  const found=new Set();
  for(const line of tail.toString('utf8').split(/\r?\n/)){
    if(!line.trim())continue;
    const category=stderrCategories.find(([,pattern])=>pattern.test(line))?.[0];
    found.add(category||'REDACTED');
  }
  return [...found];
}

// Desktop-launched Windows processes do not inherit the PATH that the Codex
// app injects into its own terminals. Locate the locally installed CLI on
// every job so a desktop upgrade can replace its versioned directory.
function resolveCodex(env=process.env, platform=process.platform) {
  if (platform!=='win32') return 'codex';
  const local=env.LOCALAPPDATA || path.join(env.USERPROFILE || os.homedir(),'AppData','Local');
  const bin=path.join(local,'OpenAI','Codex','bin');
  let installed=[];
  try {
    for (const entry of fs.readdirSync(bin,{withFileTypes:true})) {
      if(!entry.isDirectory() || !/^[a-f0-9]{16,64}$/i.test(entry.name))continue;
      const file=path.join(bin,entry.name,'codex.exe');
      try {const info=fs.statSync(file);if(info.isFile())installed.push({file,time:info.mtimeMs});}catch{}
    }
  } catch {}
  installed.sort((a,b)=>b.time-a.time || a.file.localeCompare(b.file));
  if(installed.length)return installed[0].file;
  for(const dir of (env.PATH || env.Path || '').split(';').filter(Boolean)){
    const file=path.join(dir.replace(/^"|"$/g,''),'codex.exe');
    try{if(fs.statSync(file).isFile())return file;}catch{}
  }
  const legacy=path.join(bin,'codex.exe');
  try{if(fs.statSync(legacy).isFile())return legacy;}catch{}
  return 'codex';
}

function capabilityOverrides(config) {
  const keys=[...config.matchAll(/^\[((?:mcp_servers\.(?:[\w-]+|"[^"\r\n]+")|plugins\."[^"\r\n]+"))\]\s*$/gm)].map(m=>m[1]);
  return keys.flatMap(key=>['--config',key+'.enabled=false']);
}
function localCapabilityOverrides(){
  const config=path.join(process.env.CODEX_HOME||path.join(os.homedir(),'.codex'),'config.toml');
  return fs.existsSync(config)?capabilityOverrides(fs.readFileSync(config,'utf8')):[];
}

function effortForRoute({route,previous,adminRun,attempts,hasAdditionalInstructions,hasImages}) {
  const override=process.env.WECOM_CODEX_EFFORT_OVERRIDE?.trim();
  if(allowedEfforts.has(override))return override;
  if(previous || adminRun || attempts!==1)return EFFORT;
  if(route==='local_cover_review')return 'medium';
  if((route==='height_fields' && !hasAdditionalInstructions) || (route==='cover' && !hasImages))return 'high';
  return EFFORT;
}

function codexArgs(folder,schema,result,images=[],effort=EFFORT) {
  if(!allowedEfforts.has(effort))throw Error('INVALID_REASONING_EFFORT');
  const args=['exec','--model',MODEL,'--config',`model_reasoning_effort="${effort}"`,
    '--config',`service_tier="${SERVICE_TIER}"`,
    '--skip-git-repo-check','--sandbox','workspace-write','--cd',folder,
    '--json','--output-schema',schema,'-o',result,...localCapabilityOverrides()];
  for(const image of images)args.push('-i',image);
  args.push('--','-');return args;
}
function childEnvironment(env=process.env) {
  return Object.fromEntries(Object.entries(env).filter(([key])=>!/^WECOM_|^(MATERIAL_BOT|BOT_SECRET|BOT_ID)/i.test(key)));
}
function killTree(child) {
  if(!child.pid)return;
  if(process.platform==='win32') {
    const killer=spawn('taskkill.exe',['/PID',String(child.pid),'/T','/F'],{windowsHide:true,stdio:'ignore'});
    killer.on('error',()=>child.kill());
    killer.on('close',code=>{if(code && child.exitCode===null && child.signalCode===null)child.kill();});
  } else child.kill('SIGKILL');
}
async function runCodex({folder,schema,result,images,prompt,timeoutMs=12*60*1000,onProgress=()=>{},signal,
  route='template',effort=EFFORT,spawnImpl=spawn, killImpl=killTree}) {
  if(signal?.aborted)throw Error('JOB_CANCELLED');
  const args=codexArgs(folder,schema,result,images,effort);
  const runFile=stateFile(folder,'run.json');
  fs.mkdirSync(path.dirname(runFile),{recursive:true});
  const run={model:MODEL,reasoningEffort:effort,requestedServiceTier:SERVICE_TIER,route,
    promptChars:prompt.length,attachedImages:images?.length||0,startedAt:new Date().toISOString(),status:'starting'};
  atomicJson(runFile,run);
  await new Promise((resolve,reject)=>{
    const executable=resolveCodex();
    const child=spawnImpl(executable,args,{
      cwd:folder,stdio:['pipe','pipe','pipe'],windowsHide:true,env:childEnvironment()});
    run.pid=child.pid || null;run.status=child.pid?'running':'starting';atomicJson(runFile,run);
    let timedOut=false,cancelled=false,buffer='',completed=0,settled=false;
    let stderrBytes=0,stderrTail=Buffer.alloc(0);
    const timer=setTimeout(()=>{if(!cancelled)timedOut=true;killImpl(child);},timeoutMs);
    const cancel=()=>{
      if(settled || timedOut || cancelled)return;
      cancelled=true;killImpl(child);
    };
    signal?.addEventListener('abort',cancel,{once:true});
    const done=(error,code)=>{
      if(settled)return;settled=true;clearTimeout(timer);
      if(buffer)recordEvent(buffer);
      signal?.removeEventListener('abort',cancel);
      const summaries=stderrSummary(stderrTail);
      const failure=cancelled?'JOB_CANCELLED':timedOut?'CODEX_TIMEOUT':error?.code==='ENOENT'?'CODEX_NOT_FOUND':
        error || code!==0?'CODEX_FAILED':!fs.existsSync(result)?'CODEX_NO_RESULT':null;
      Object.assign(run,{finishedAt:new Date().toISOString(),exitCode:code??null,
        status:cancelled?'cancelled':timedOut?'timed_out':failure?'failed':'completed',
        errorCode:error && ['ENOENT','EACCES','EPERM','E2BIG'].includes(error.code)?error.code:null,
        errorCategory:failure==='CODEX_FAILED'?(summaries.find(item=>item!=='REDACTED')||failure):failure,
        stderrBytes,stderrCaptured:false});
      if(failure && stderrBytes){
        // CLI stderr can echo commands, group text, paths and secrets. Persist
        // only fixed labels derived from its bounded tail, never arbitrary text.
        const lines=summaries.map(item=>item==='REDACTED'?'[已脱敏]':item);
        try{
          atomicText(stateFile(folder,'codex_stderr.log'),lines.join('\n')+'\n');
          run.stderrCaptured=true;
        }catch{}
      }
      try{atomicJson(runFile,run);}catch(writeError){reject(writeError);return;}
      if(failure)reject(Error(failure));else resolve();
    };
    // Persist lifecycle metadata only. Do not copy group content, model reasoning,
    // image URLs or API credentials into service logs.
    function recordEvent(line){
      let event;try{event=JSON.parse(line);}catch{return;}
      if(event?.type==='thread.started'){run.threadId=event.thread_id;atomicJson(runFile,run);}
      if(event?.type==='item.completed'){completed++;onProgress(completed);}
      if(event?.type==='turn.completed' && event.usage){
        for(const key of ['input_tokens','cached_input_tokens','output_tokens','reasoning_output_tokens']){
          const count=event.usage[key];
          if(Number.isSafeInteger(count) && count>=0){
            run.usage??={};
            run.usage[key]=(run.usage[key]||0)+count;
          }
        }
      }
    }
    child.stdout.setEncoding('utf8');
    child.stdout.on('data',chunk=>{
      buffer+=chunk;
      const lines=buffer.split('\n');buffer=lines.pop();if(buffer.length>1024*1024)buffer='';
      for(const line of lines)recordEvent(line);
    });
    child.stderr.on('data',chunk=>{
      if(!Buffer.isBuffer(chunk))chunk=Buffer.from(chunk);
      stderrBytes+=chunk.length;
      stderrTail=chunk.length>=STDERR_LIMIT?Buffer.from(chunk.subarray(-STDERR_LIMIT)):
        Buffer.concat([stderrTail.subarray(Math.max(0,stderrTail.length+chunk.length-STDERR_LIMIT)),chunk]);
    });
    child.stdin.on('error',()=>{});
    child.on('error',error=>done(error,null));child.on('close',code=>done(null,code));
    child.stdin.end(prompt);
  });
}
module.exports={MODEL,EFFORT,SERVICE_TIER,effortForRoute,resolveCodex,codexArgs,capabilityOverrides,childEnvironment,runCodex,killTree};
