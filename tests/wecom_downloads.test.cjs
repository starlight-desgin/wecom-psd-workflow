'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {EventEmitter}=require('node:events'),dns=require('node:dns'),https=require('node:https');
const {createLimiter}=require('../scripts/wecom_bridge/runtime.cjs');
const {prepareImages,safeUrl,publicLookup,boundedDownload}=require('../scripts/wecom_bridge/safe_media.cjs');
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

test('URL 拦截原因可区分，错误对象不含原地址、认证信息或查询串',()=>{
  for(const [url,code] of [
    ['https://fixture:credential@media.qpic.cn/?token=secret','URL_CREDENTIALS'],
    ['ftp://media.qpic.cn/private','INVALID_SCHEME'],['https://media.qpic.cn:8443','INVALID_PORT'],
    ['https://198.18.0.42','NON_PUBLIC_HOST'],['https://localhost./','NON_PUBLIC_HOST'],
    ['https://[/private','INVALID_URL'],
  ])assert.throws(()=>safeUrl(url),error=>{
    assert.equal(error.message,'UNSAFE_MEDIA_URL');assert.deepEqual(error.cause,{code});
    assert.ok(!String(error).includes(url));return true;
  });
});

test('Fake-IP 默认拒绝，开启后只允许匹配官方域名并继续拦截其他非公网记录',async t=>{
  const previous={allow:process.env.ALLOW_WECOM_FAKE_IP,hosts:process.env.WECOM_FAKE_IP_HOSTS};
  t.after(()=>{
    for(const [key,value] of [['ALLOW_WECOM_FAKE_IP',previous.allow],['WECOM_FAKE_IP_HOSTS',previous.hosts]]){
      if(value===undefined)delete process.env[key];else process.env[key]=value;
    }
  });
  delete process.env.ALLOW_WECOM_FAKE_IP;delete process.env.WECOM_FAKE_IP_HOSTS;
  let records=[{address:'198.19.2.3',family:4},{address:'1.1.1.1',family:4}];
  t.mock.method(dns,'lookup',(_,options,callback)=>{assert.equal(options.all,true);callback(null,records);});
  const lookup=host=>new Promise((resolve,reject)=>publicLookup(host,{all:true},(error,data)=>error?reject(error):resolve(data)));
  const rejects=(host,code)=>assert.rejects(lookup(host),error=>error.cause?.code===code);
  await rejects('cdn.qpic.cn','DNS_FAKE_IP_198_18');
  process.env.ALLOW_WECOM_FAKE_IP='true';
  for(const host of ['cdn.qpic.cn','media.weixin.qq.com','blob.wecom.work.'])assert.deepEqual(await lookup(host),records);
  await rejects('cdn.qpic.cn.example.org','DNS_FAKE_IP_198_18');
  process.env.WECOM_FAKE_IP_HOSTS='cdn.qpic.cn,*.example.org';
  await rejects('any.example.org','DNS_FAKE_IP_198_18');
  await rejects('other.qpic.cn','DNS_FAKE_IP_198_18');
  assert.deepEqual(await lookup('cdn.qpic.cn'),records);
  records.push({address:'10.1.2.3',family:4});await rejects('cdn.qpic.cn','DNS_NON_PUBLIC_IP');
  records=[];await rejects('cdn.qpic.cn','DNS_EMPTY');
});

test('下载跳转的非法位置被安全拒绝，每次跳转仍验证目标 HTTPS',async t=>{
  let location='https://[bad';const visited=[];
  t.mock.method(https,'get',(url,options,callback)=>{
    visited.push(url.hostname);assert.equal(options.lookup,publicLookup);
    const request=new EventEmitter();
    setImmediate(()=>{
      callback({statusCode:302,headers:{location},resume(){}});
      request.emit('close');
    });
    return request;
  });
  await assert.rejects(boundedDownload('https://media.qpic.cn/image'),/MEDIA_REDIRECT/);
  location='http://media.qpic.cn/image';
  await assert.rejects(boundedDownload('https://media.qpic.cn/image'),error=>error.cause?.code==='INVALID_SCHEME');
  assert.deepEqual(visited,['media.qpic.cn','media.qpic.cn']);
});
