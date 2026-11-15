'use strict';
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const fsp=fs.promises;
const {setTimeout:delay}=require('node:timers/promises');
const {readJson,writeState}=require('./runtime.cjs');
const ROOT=path.resolve(__dirname,'../..');
const DEFAULT_OUTPUT=path.join(ROOT,'output');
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
async function copyVerified(source,target){
  const stat=await fsp.lstat(source);
  if(!stat.isFile() || stat.isSymbolicLink() || stat.nlink>1)throw Error('ARCHIVE_FAILED');
  const expected=await fileHash(source);
  await fsp.mkdir(path.dirname(target),{recursive:true});
  await plainDirectory(path.dirname(target));
  let existing=false;
  try{await fsp.copyFile(source,target,fs.constants.COPYFILE_EXCL);}
  catch(error){if(error.code!=='EEXIST')throw error;existing=true;}
  const saved=await fsp.lstat(target);
  if(!saved.isFile() || saved.isSymbolicLink() || saved.nlink>1 || await fileHash(target)!==expected)
    throw Error(existing?'ARCHIVE_CONFLICT':'ARCHIVE_FAILED');
  return target;
}
async function archiveTemplates({folder,files,archiveRoot=outputRoot(),receiptFolder=folder}){
  const id=path.basename(folder),saved={images:[],psd:[]};
  const output=await fsp.realpath(path.join(folder,'output'));
  const label='任务_'+id.slice(0,12);
  const documents=new Set();
  const images=[];
  for(const f of files){
    if((await fsp.lstat(f.real)).isSymbolicLink())throw Error('ARCHIVE_FAILED');
    const real=await fsp.realpath(f.real);
    const relative=path.relative(output,real);
    if(!relative || relative.startsWith('..') || path.isAbsolute(relative))throw Error('ARCHIVE_FAILED');
    const parsed=path.parse(real);
    if(!/^\.jpe?g$/i.test(parsed.ext))throw Error('ARCHIVE_FAILED');
    const paired=parsed.name.replace(/_(?:正常版|隐私版)(_\d+)?$/, '_可编辑$1');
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
    const stat=await fsp.lstat(source);
    if(!stat.isFile() || stat.isSymbolicLink() || stat.nlink>1 || stat.size>512*1024*1024)throw Error('ARCHIVE_FAILED');
    const fd=await fsp.open(source,'r'),header=Buffer.alloc(6);
    try{await fd.read(header,0,6,0);}finally{await fd.close();}
    if(header.toString('ascii',0,4)!=='8BPS' || header.readUInt16BE(4)!==1)throw Error('ARCHIVE_FAILED');
  }
  for(const source of documents){
    saved.psd.push(await copyVerified(source,path.join(archiveRoot,'PSD',label,path.basename(source))));
  }
  for(const source of images){
    saved.images.push(await copyVerified(source,path.join(archiveRoot,'JPG',label,path.basename(source))));
  }
  writeState(receiptFolder,'archive.json',{root:archiveRoot,...saved,verifiedAt:new Date().toISOString()});
  return saved;
}
module.exports={outputRoot,archiveTemplates,fileHash,plainDirectory,withArchiveRetry};
