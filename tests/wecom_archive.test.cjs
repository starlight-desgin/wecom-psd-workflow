'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {archiveTemplates,withArchiveRetry}=require('../scripts/wecom_bridge/archive.cjs');

test('共享归档短暂断开可恢复，内容冲突直接留待核对',async()=>{
  let attempts=0;
  const saved=await withArchiveRetry(async()=>{
    if(++attempts===1)throw Object.assign(Error('connection lost'),{code:'ECONNRESET'});
    return 'saved';
  });
  assert.equal(saved,'saved');assert.equal(attempts,2);
  attempts=0;
  await assert.rejects(withArchiveRetry(async()=>{attempts++;throw Error('ARCHIVE_CONFLICT');}),/ARCHIVE_CONFLICT/);
  assert.equal(attempts,1);
});
test('template delivery archives pictures and layered PSD separately, is idempotent, and protects edits',async t=>{
  const folder=fs.mkdtempSync(path.join(os.tmpdir(),'material-archive-'));t.after(()=>fs.rmSync(folder,{recursive:true,force:true}));
  const out=path.join(folder,'output');fs.mkdirSync(out);
  const jpg=path.join(out,'case_正常版_2.jpg'),psd=path.join(out,'case_可编辑_2.psd');
  fs.writeFileSync(jpg,Buffer.from([255,216,255,1]));fs.writeFileSync(psd,Buffer.from('384250530001','hex'));
  const args={folder,files:[{real:jpg}],archiveRoot:path.join(folder,'share')};
  const saved=await archiveTemplates(args);
  assert.equal(saved.images.length,1);assert.equal(saved.psd.length,1);
  assert.ok(saved.images[0].includes(path.sep+'JPG'+path.sep));assert.ok(saved.psd[0].includes(path.sep+'PSD'+path.sep));
  assert.deepEqual(await archiveTemplates(args),saved);
  fs.writeFileSync(saved.images[0],'user edit');
  await assert.rejects(archiveTemplates(args),/ARCHIVE_CONFLICT/);
  assert.equal(fs.readFileSync(saved.images[0],'utf8'),'user edit');
});
test('each cover needs its own PSD before any images are archived',async t=>{
  const folder=fs.mkdtempSync(path.join(os.tmpdir(),'material-archive-'));t.after(()=>fs.rmSync(folder,{recursive:true,force:true}));
  const output=path.join(folder,'output'),archiveRoot=path.join(folder,'share');
  fs.mkdirSync(output);
  const files=['one.jpg','two.jpg'].map(name=>({real:path.join(output,name)}));
  for(const file of files)fs.writeFileSync(file.real,Buffer.from([255,216,255,1]));
  fs.writeFileSync(path.join(output,'one.psd'),Buffer.from('384250530001','hex'));
  fs.writeFileSync(path.join(folder,'two.psd'),Buffer.from('384250530001','hex'));
  await assert.rejects(archiveTemplates({folder,files,archiveRoot}),/ARCHIVE_PSD_MISSING/);
  assert.equal(fs.existsSync(archiveRoot),false);
  fs.copyFileSync(path.join(folder,'two.psd'),path.join(output,'two.psd'));
  assert.equal((await archiveTemplates({folder,files,archiveRoot})).psd.length,2);
});
test('archive refuses a file outside the completed output directory',async t=>{
  const folder=fs.mkdtempSync(path.join(os.tmpdir(),'material-archive-'));t.after(()=>fs.rmSync(folder,{recursive:true,force:true}));
  fs.mkdirSync(path.join(folder,'output'));const file=path.join(folder,'outside.jpg');fs.writeFileSync(file,'x');
  await assert.rejects(archiveTemplates({folder,files:[{real:file}],archiveRoot:path.join(folder,'share')}),/ARCHIVE_FAILED/);
});

test('PSD归档期间事件循环继续工作且恢复校验不读入整幅PSD',async t=>{
  const folder=fs.mkdtempSync(path.join(os.tmpdir(),'material-archive-'));t.after(()=>fs.rmSync(folder,{recursive:true,force:true}));
  const output=path.join(folder,'output');fs.mkdirSync(output);
  const jpg=path.join(output,'one.jpg'),psd=path.join(output,'one.psd');
  fs.writeFileSync(jpg,Buffer.from([255,216,255,1]));
  const content=Buffer.alloc(16*1024*1024);Buffer.from('384250530001','hex').copy(content);fs.writeFileSync(psd,content);
  let responsive=false;setImmediate(()=>responsive=true);
  const saved=await archiveTemplates({folder,files:[{real:jpg}],archiveRoot:path.join(folder,'share')});
  assert.equal(responsive,true);assert.equal(fs.statSync(saved.psd[0]).size,content.length);
});
