'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const crypto=require('node:crypto');
const {setTimeout:delay}=require('node:timers/promises');
const {archiveTemplates,withArchiveRetry}=require('../scripts/wecom_bridge/archive.cjs');
const psdHeader=Buffer.from('384250530001','hex');

function archiveFixture(t){
  const root=fs.mkdtempSync(path.join(os.tmpdir(),'material-parallel-archive-'));
  t.after(()=>fs.rmSync(root,{recursive:true,force:true}));
  return (job,names)=>{
    const folder=path.join(root,job),archiveRoot=path.join(root,'share');
    const files=names.map((name,index)=>{
      const real=path.join(folder,'output',name+'.jpg');
      fs.mkdirSync(path.dirname(real),{recursive:true});
      fs.writeFileSync(real,Buffer.from([255,216,255,index]));
      fs.writeFileSync(real.slice(0,-4)+'.psd',psdHeader);
      return {real};
    });
    return {folder,files,archiveRoot,workflow:'cover'};
  };
}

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
test('身高对比修订版的两张 JPG 共用同一修订版 PSD', async t => {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(),'material-archive-'));
  t.after(() => fs.rmSync(folder,{recursive:true,force:true}));
  const output = path.join(folder,'output');
  const archiveRoot = path.join(folder,'share');
  fs.mkdirSync(output);
  const files = ['case_正常版_调整.jpg','case_隐私版_调整.jpg']
    .map(name => ({real:path.join(output,name)}));
  for (const file of files) fs.writeFileSync(file.real,Buffer.from([255,216,255,1]));
  const header = Buffer.from('384250530001','hex');
  fs.writeFileSync(path.join(output,'case_可编辑.psd'),header);
  const args = {folder,files,archiveRoot,workflow:'height'};
  await assert.rejects(archiveTemplates(args),/ARCHIVE_PSD_MISSING/);
  assert.equal(fs.existsSync(archiveRoot),false);

  const revised = 'case_可编辑_调整.psd';
  fs.writeFileSync(path.join(output,revised),header);
  const saved = await archiveTemplates(args);
  assert.equal(saved.images.length,2);
  assert.deepEqual(saved.psd.map(file => path.basename(file)),[revised]);
});
test('each cover needs its own PSD before any images are archived',async t=>{
  const folder=fs.mkdtempSync(path.join(os.tmpdir(),'material-archive-'));t.after(()=>fs.rmSync(folder,{recursive:true,force:true}));
  const output=path.join(folder,'output'),archiveRoot=path.join(folder,'share');
  fs.mkdirSync(output);
  const files=['one.jpg','two_正常版_医生.jpg'].map(name=>({real:path.join(output,name)}));
  for(const file of files)fs.writeFileSync(file.real,Buffer.from([255,216,255,1]));
  fs.writeFileSync(path.join(output,'one.psd'),Buffer.from('384250530001','hex'));
  fs.writeFileSync(path.join(output,'two_可编辑_医生.psd'),Buffer.from('384250530001','hex'));
  const args={folder,files,archiveRoot,workflow:'cover'};
  await assert.rejects(archiveTemplates(args),/ARCHIVE_PSD_MISSING/);
  assert.equal(fs.existsSync(archiveRoot),false);
  fs.copyFileSync(path.join(output,'one.psd'),path.join(output,'two_正常版_医生.psd'));
  assert.deepEqual((await archiveTemplates(args)).psd.map(file=>path.basename(file)),['one.psd','two_正常版_医生.psd']);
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

test('多个归档批次共享三路写入，成品和 PSD 校验记录始终按输入顺序返回',async t=>{
  const fixture=archiveFixture(t),names=['z-first','a-second','m-third'];
  const args=[fixture('job1',names),fixture('job2',['last','next'])];
  const copy=fs.promises.copyFile;
  let active=0,peak=0;
  t.mock.method(fs.promises,'copyFile',async (...params)=>{
    peak=Math.max(peak,++active);
    try{
      await delay(path.basename(params[0]).startsWith('z')?30:5);
      return await copy(...params);
    }finally{active--;}
  });
  const results=await Promise.all(args.map(archiveTemplates));
  assert.equal(peak,3);
  for(const [i,saved] of results.entries()){
    const jpgs=args[i].files.map(({real})=>path.basename(real));
    const psds=jpgs.map(name=>name.replace(/\.jpg$/,'.psd'));
    assert.deepEqual(saved.images.map(file=>path.basename(file)),jpgs);
    assert.deepEqual(saved.psd.map(file=>path.basename(file)),psds);
    assert.deepEqual(saved.psdSources.map(({file})=>path.basename(file)),psds);
    assert.ok(saved.psdSources.every(({sha256})=>sha256===crypto.createHash('sha256').update(psdHeader).digest('hex')));
    const receipt=JSON.parse(fs.readFileSync(path.join(args[i].folder,'archive.json'),'utf8'));
    assert.deepEqual(receipt.images,saved.images);assert.deepEqual(receipt.psd,saved.psd);
  }
});

test('任一 PSD 魔数错误或 JPG 是硬链接时，整批不启动归档写入',async t=>{
  const fixture=archiveFixture(t),args=fixture('bad-input',['valid','bad']);
  const image=args.files[1].real,psd=image.slice(0,-4)+'.psd';
  fs.writeFileSync(psd,'not a PSD');
  await assert.rejects(archiveTemplates(args),/ARCHIVE_FAILED/);
  assert.equal(fs.existsSync(args.archiveRoot),false);
  fs.writeFileSync(psd,psdHeader);
  fs.linkSync(image,path.join(args.folder,'duplicate.jpg'));
  await assert.rejects(archiveTemplates(args),/ARCHIVE_FAILED/);
  assert.equal(fs.existsSync(args.archiveRoot),false);
});

test('同名归档按输入保留第一份，内容冲突且不写成功回执',async t=>{
  const args=archiveFixture(t)('same-name',['dir1/cover','dir2/cover']);
  await assert.rejects(archiveTemplates(args),/ARCHIVE_CONFLICT/);
  const target=path.join(args.archiveRoot,'JPG','任务_same-name','cover.jpg');
  assert.deepEqual(fs.readFileSync(target),fs.readFileSync(args.files[0].real));
  assert.equal(fs.existsSync(path.join(args.folder,'archive.json')),false);
});

test('写入失败时等待其他已有归档写入收尾，再把异常交给重试逻辑',async t=>{
  const args=archiveFixture(t)('io-error',['one']);
  let copying,release;
  const started=new Promise(resolve=>{copying=resolve;});
  const hold=new Promise(resolve=>{release=resolve;});
  const copy=fs.promises.copyFile;
  t.mock.method(fs.promises,'copyFile',async (...params)=>{
    if(params[0].endsWith('.psd'))throw Object.assign(Error('transient'),{code:'EIO'});
    copying();
    await hold;
    return copy(...params);
  });
  let finished=false;
  const failed=assert.rejects(archiveTemplates(args),{code:'EIO'}).then(()=>{finished=true;});
  await started;
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(finished,false);
  release();await failed;
  assert.equal(fs.existsSync(path.join(args.folder,'archive.json')),false);
});
