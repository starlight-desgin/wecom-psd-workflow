'use strict';
const fs=require('node:fs');
const path=require('node:path');
const {execFile}=require('node:child_process');
const {plainDirectory}=require('./archive.cjs');
const {killTree,childEnvironment}=require('./codex_runner.cjs');
const ROOT=path.resolve(__dirname,'../..');

// The only user input to the unsandboxed local renderer is text, supplied on
// stdin. All paths and arguments are chosen by the worker in a fresh job.
async function prepareLocalCover(folder,text,signal){
  if(signal.aborted)throw Error('JOB_CANCELLED');
  await plainDirectory(folder);
  folder=await fs.promises.realpath(folder);
  const output=path.join(folder,'output'), work=path.join(folder,'work');
  for(const dir of [output,work]){
    await fs.promises.mkdir(dir,{recursive:true});
    await plainDirectory(dir);
  }
  const args=['-I','-X','utf8',path.join(ROOT,'scripts','quick_cover_case.py'),'-','--signed-text',
    '--output',output,'--work-root',work];
  const response=await new Promise((resolve,reject)=>{
    if(signal.aborted){reject(Error('JOB_CANCELLED'));return;}
    let timedOut=false;
    const child=execFile(path.join(ROOT,'.venv','Scripts','python.exe'),args,
      {cwd:ROOT,windowsHide:true,env:childEnvironment(),maxBuffer:128*1024,encoding:'utf8'},
      (error,stdout)=>{
        clearTimeout(timer);signal.removeEventListener('abort',cancel);
        if(signal.aborted)reject(Error('JOB_CANCELLED'));
        else if(timedOut || error)reject(Error('LOCAL_COVER_FAILED'));
        else resolve(stdout);
      });
    const cancel=()=>killTree(child);
    const timer=setTimeout(()=>{timedOut=true;cancel();},3*60*1000);
    signal.addEventListener('abort',cancel,{once:true});
    child.stdin.on('error',()=>{});
    child.stdin.end(text,'utf8');
  });
  const answer=JSON.parse(response);
  if(answer.matched===false)return null;
  if(answer.matched!==true || !Array.isArray(answer.items) || !answer.items.length ||
      answer.items.length>20 || answer.items.length!==answer.files?.length ||
      answer.items.length!==answer.previews?.length)throw Error('LOCAL_COVER_FAILED');
  return answer.items.map((item,i)=>{
    const [jpg,psd]=answer.files[i];
    if(path.dirname(jpg)!==output || !/\.jpg$/i.test(jpg) || psd!==jpg.slice(0,-4)+'.psd')throw Error('LOCAL_COVER_FAILED');
    const preview=answer.previews[i],relative=path.relative(work,preview);
    if(!relative || relative.startsWith('..') || path.isAbsolute(relative))throw Error('LOCAL_COVER_FAILED');
    return {...item,jpg,preview};
  });
}

module.exports={prepareLocalCover};
