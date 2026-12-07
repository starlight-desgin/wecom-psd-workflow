'use strict';
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const fsp=fs.promises;
const {setTimeout:delay}=require('node:timers/promises');
const {readJson,writeState,createLimiter}=require('./runtime.cjs');
const ROOT=path.resolve(__dirname,'../..');
const DEFAULT_OUTPUT=path.join(ROOT,'output');
const limitArchiveCopy=createLimiter(3);
const activeTargets=new Map();
function outputRoot(){
  const configured=readJson(path.join(ROOT,'data/settings.json'),{}).output_root || DEFAULT_OUTPUT;
  if(typeof configured!=='string' || !path.isAbsolute(configured))throw Error('ARCHIVE_FAILED');
  return configured;
}
async function fileHash(file){
  const digest=crypto.createHash('sha256');
  for await(const chunk of fs.createReadStream(file))digest.update(chunk);
  return digest.digest('hex');
}
const transientIO=new Set(['EAGAIN','EBUSY','EINTR','EIO','ETIMEDOUT','ENETDOWN','ENETUNREACH',
  'EHOSTUNREACH','ENOTCONN','ECONNRESET','ECONNABORTED','EPIPE']);

async function withArchiveRetry(save,signal){
  for(let attempt=0;;attempt++){
    if(signal?.aborted)throw Error('JOB_CANCELLED');
    try{return await save();}
    catch(error){
      // Both archive writers compare existing files before accepting a retry.
      // Review errors and content conflicts require action on the original job.
      if(!error.code)throw error;
      if(transientIO.has(error.code) && attempt<2){
        await delay(attempt===0?500:2000);
        continue;
      }
      throw new Error('ARCHIVE_FAILED',{cause:error});
    }
  }
}
async function plainDirectory(directory,errorCode='ARCHIVE_FAILED'){
  // Inspect the ancestors rather than compare lexical/real paths: Windows
  // short names (ADMINI~1) and their long forms are the same safe directory.
  for(let current=path.resolve(directory);;){
    const stat=await fsp.lstat(current);
    if(!stat.isDirectory() || stat.isSymbolicLink())throw Error(errorCode);
    const parent=path.dirname(current);if(parent===current)break;current=parent;
  }
}
function fileStamp({dev,ino,size,mtimeMs,ctimeMs}){
  return {dev,ino,size,mtimeMs,ctimeMs};
}
async function plainFile(file){
  const stat=await fsp.lstat(file);
  if(!stat.isFile() || stat.isSymbolicLink() || stat.nlink!==1)throw Error('ARCHIVE_FAILED');
  return stat;
}
async function copyVerified(source,target){
  const stat=await plainFile(source);
  const expected=await fileHash(source);
  await fsp.mkdir(path.dirname(target),{recursive:true});
  await plainDirectory(path.dirname(target));
  let existing=false;
  try{await fsp.copyFile(source,target,fs.constants.COPYFILE_EXCL);}
  catch(error){if(error.code!=='EEXIST')throw error;existing=true;}
  const saved=await fsp.lstat(target);
  if(!saved.isFile() || saved.isSymbolicLink() || saved.nlink!==1 || await fileHash(target)!==expected)
    throw Error(existing?'ARCHIVE_CONFLICT':'ARCHIVE_FAILED');
  return {file:source,sha256:expected,...fileStamp(stat),archiveFile:target,archiveStat:fileStamp(saved)};
}
function queueCopy(source,target){
  // Sources in different subdirectories can map to the same archive name.
  // Verify those writes in order even when distinct targets run in parallel.
  const resolved=path.resolve(target);
  const key=process.platform==='win32'?resolved.toLowerCase():resolved;
  const previous=activeTargets.get(key);
  const run=Promise.resolve(previous).catch(()=>{}).then(()=>limitArchiveCopy(()=>copyVerified(source,target)));
  activeTargets.set(key,run);
  return run.finally(()=>{if(activeTargets.get(key)===run)activeTargets.delete(key);});
}
async function archiveTemplates({folder,files,workflow,archiveRoot=outputRoot(),receiptFolder=folder}){
  const id=path.basename(folder);
  const output=await fsp.realpath(path.join(folder,'output'));
  const label='任务_'+id.slice(0,12);
  const documents=new Set();
  const images=[];
  for(const f of files){
    await plainFile(f.real);
    const real=await fsp.realpath(f.real);
    const relative=path.relative(output,real);
    if(!relative || relative.startsWith('..') || path.isAbsolute(relative))throw Error('ARCHIVE_FAILED');
    const parsed=path.parse(real);
    if(!/^\.jpe?g$/i.test(parsed.ext))throw Error('ARCHIVE_FAILED');
    const paired=workflow==='cover' ? parsed.name
      : parsed.name.replace(/^(.*)_(?:正常版|隐私版)(_.+)?$/, '$1_可编辑$2');
    let source;
    for(const name of new Set([paired,parsed.name])){
      const candidate=path.join(parsed.dir,name+'.psd');
      try{await fsp.lstat(candidate);source=candidate;break;}
      catch(error){if(error.code!=='ENOENT')throw error;}
    }
    if(!source)throw Error('ARCHIVE_PSD_MISSING');
    documents.add(source);
    images.push(real);
  }
  for(const source of documents){
    const stat=await plainFile(source);
    if(stat.size>512*1024*1024)throw Error('ARCHIVE_FAILED');
    const fd=await fsp.open(source,'r'),header=Buffer.alloc(6);
    try{await fd.read(header,0,6,0);}finally{await fd.close();}
    if(header.toString('ascii',0,4)!=='8BPS' || header.readUInt16BE(4)!==1)throw Error('ARCHIVE_FAILED');
  }
  const copy=(source,kind)=>queueCopy(source,path.join(archiveRoot,kind,label,path.basename(source)));
  // Let all copies settle before a retry, and report failures in input order.
  const copies=await Promise.allSettled([
    ...Array.from(documents,source=>copy(source,'PSD')),
    ...images.map(source=>copy(source,'JPG')),
  ]);
  const failure=copies.find(result=>result.status==='rejected');
  if(failure)throw failure.reason;
  const psdSources=copies.slice(0,documents.size).map(result=>result.value);
  const saved={psd:psdSources.map(source=>source.archiveFile),
    images:copies.slice(documents.size).map(result=>result.value.archiveFile)};
  writeState(receiptFolder,'archive.json',{root:archiveRoot,...saved,verifiedAt:new Date().toISOString()});
  return {...saved,psdSources};
}
module.exports={outputRoot,archiveTemplates,fileHash,plainDirectory,withArchiveRetry};
