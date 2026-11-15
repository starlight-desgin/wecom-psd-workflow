'use strict';
const fs=require('node:fs');
const path=require('node:path');
const os=require('node:os');
const {spawn}=require('node:child_process');
const {atomicJson,stateFile}=require('./runtime.cjs');
const MODEL='gpt-6.1-terra', EFFORT='xhigh', SERVICE_TIER='fast';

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

function codexArgs(folder,schema,result,images=[]) {
  const args=['exec','--model',MODEL,'--config',`model_reasoning_effort="${EFFORT}"`,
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
  route='template',spawnImpl=spawn, killImpl=killTree}) {
  if(signal?.aborted)throw Error('JOB_CANCELLED');
  const runFile=stateFile(folder,'run.json');
  fs.mkdirSync(path.dirname(runFile),{recursive:true});
  const run={model:MODEL,reasoningEffort:EFFORT,requestedServiceTier:SERVICE_TIER,route,
    promptChars:prompt.length,attachedImages:images?.length||0,startedAt:new Date().toISOString(),status:'starting'};
  atomicJson(runFile,run);
  await new Promise((resolve,reject)=>{
    const executable=resolveCodex();
    const child=spawnImpl(executable,codexArgs(folder,schema,result,images),{
      cwd:folder,stdio:['pipe','pipe','pipe'],windowsHide:true,env:childEnvironment()});
    run.pid=child.pid || null;run.status=child.pid?'running':'starting';atomicJson(runFile,run);
    let timedOut=false,cancelled=false,buffer='',completed=0,settled=false;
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
      Object.assign(run,{finishedAt:new Date().toISOString(),exitCode:code??null,
        status:cancelled?'cancelled':timedOut?'timed_out':error||code!==0?'failed':'completed',
        errorCode:error && ['ENOENT','EACCES','EPERM','E2BIG'].includes(error.code)?error.code:null});
      atomicJson(runFile,run);
      if(cancelled)reject(Error('JOB_CANCELLED'));
      else if(timedOut)reject(Error('CODEX_TIMEOUT'));
      else if(error?.code==='ENOENT')reject(Error('CODEX_NOT_FOUND'));
      else if(error||code!==0)reject(Error('CODEX_FAILED'));else resolve();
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
    child.stderr.on('data',()=>{});
    child.stdin.on('error',()=>{});
    child.on('error',error=>done(error,null));child.on('close',code=>done(null,code));
    child.stdin.end(prompt);
  });
  if(!fs.existsSync(result))throw Error('CODEX_NO_RESULT');
}
module.exports={MODEL,EFFORT,SERVICE_TIER,resolveCodex,codexArgs,capabilityOverrides,childEnvironment,runCodex,killTree};
