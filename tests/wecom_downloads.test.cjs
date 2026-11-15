'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {createLimiter}=require('../scripts/wecom_bridge/runtime.cjs');
const {prepareImages}=require('../scripts/wecom_bridge/safe_media.cjs');
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));

test('并发下载跨任务最多三张且保留图文顺序',async t=>{
  const folder=fs.mkdtempSync(path.join(os.tmpdir(),'wecom-download-'));
  t.after(()=>fs.rmSync(folder,{recursive:true,force:true}));
  const limit=createLimiter(3);let active=0,peak=0;const completed=[];
  const download=item=>limit(async()=>{
    active++;peak=Math.max(peak,active);
    try{await pause(item===0?60:5);completed.push(item);return Buffer.from([255,216,255,item]);}
    finally{active--;}
  });
  const dirs=['first','second'].map(name=>path.join(folder,name));
  dirs.forEach(dir=>fs.mkdirSync(dir));let checks=0;
  const batches=await Promise.all(dirs.map((dir,batch)=>prepareImages({folder:dir,
    pictures:[0,1,2,3].map(n=>n+4*batch),download,verify:async images=>{
      checks++;assert.equal(images.length,4);
      images.forEach((file,i)=>assert.equal(fs.readFileSync(file)[3],i+4*batch));
    }})));
  assert.equal(peak,3);assert.equal(checks,2);assert.notEqual(completed[0],0);
  batches.forEach(files=>assert.deepEqual(files.map(file=>path.basename(file)),['input-1.jpg','input-2.jpg','input-3.jpg','input-4.jpg']));
});

test('一张下载失败会等待其余写入收尾并释放限额',async t=>{
  const folder=fs.mkdtempSync(path.join(os.tmpdir(),'wecom-download-'));
  t.after(()=>fs.rmSync(folder,{recursive:true,force:true}));
  const limit=createLimiter(2);let verified=false,finished=false;
  await assert.rejects(prepareImages({folder,pictures:[0,1],download:item=>limit(async()=>{
    if(item===0)throw Error('DOWNLOAD_FAILED');
    await pause(20);finished=true;return Buffer.from([255,216,255,1]);
  }),verify:async()=>{verified=true;}}),/DOWNLOAD_FAILED/);
  assert.equal(finished,true);assert.equal(verified,false);
  assert.ok(fs.existsSync(path.join(folder,'input-2.jpg')));
  assert.equal(await limit(async()=>42),42);
});
