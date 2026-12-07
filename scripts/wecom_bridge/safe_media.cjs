'use strict';
const https=require('node:https');
const dns=require('node:dns');
const net=require('node:net');
const fs=require('node:fs');
const path=require('node:path');
const {execFile}=require('node:child_process');
const {promisify}=require('node:util');
const {decryptFile}=require('@wecom/aibot-node-sdk');
const MAX_INPUT=30*1024*1024;
const officialMediaDomains=['weixin.qq.com','qpic.cn','wecom.work'];
const mediaUrlReasons=new Set(['INVALID_URL','INVALID_SCHEME','URL_CREDENTIALS','INVALID_PORT',
  'NON_PUBLIC_HOST','DNS_EMPTY','DNS_FAKE_IP_198_18','DNS_NON_PUBLIC_IP']);

function unsafeUrl(code) {
  return new Error('UNSAFE_MEDIA_URL',{cause:{code}});
}
function fakeIp(address) {
  return net.isIP(address)===4 && /^198\.(18|19)\./.test(address);
}
function officialFakeIp(hostname,env=process.env) {
  if(env.ALLOW_WECOM_FAKE_IP?.trim().toLowerCase()!=='true')return false;
  const host=hostname.toLowerCase().replace(/\.$/,'');
  if(!officialMediaDomains.some(domain=>host.endsWith('.'+domain)))return false;
  const allowed=env.WECOM_FAKE_IP_HOSTS ?? officialMediaDomains.map(domain=>'*.'+domain).join(',');
  return allowed.toLowerCase().split(',').map(name=>name.trim()).some(name=>
    name.startsWith('*.') ? host.endsWith(name.slice(1)) : host===name);
}

function publicAddress(address) {
  if (net.isIP(address) === 4) {
    const [a,b]=address.split('.').map(Number);
    return !(a===0 || a===10 || a===127 || a>=224 || (a===169&&b===254) ||
      (a===172&&b>=16&&b<=31) || (a===192&&b===168) || (a===100&&b>=64&&b<=127) ||
      (a===198&&(b===18||b===19)));
  }
  // Public global-unicast IPv6 only; IPv4-mapped, local and transition addresses are rejected.
  return net.isIP(address)===6 && /^[23]/i.test(address) &&
    !/^(2001:0:|2001:db8:|2002:)/i.test(address);
}
function safeUrl(value) {
  let url;
  try{url=new URL(value);}catch{throw unsafeUrl('INVALID_URL');}
  if (url.protocol!=='https:') throw unsafeUrl('INVALID_SCHEME');
  if (url.username || url.password) throw unsafeUrl('URL_CREDENTIALS');
  if (url.port && url.port!=='443') throw unsafeUrl('INVALID_PORT');
  const host=url.hostname.replace(/^\[|\]$/g,'');
  if (host.replace(/\.$/,'')==='localhost' || !host.includes('.') && !net.isIP(host) || net.isIP(host) && !publicAddress(host))
    throw unsafeUrl('NON_PUBLIC_HOST');
  return url;
}
function publicLookup(hostname, options, callback) {
  dns.lookup(hostname,{all:true},(error, addresses) => {
    if (error) return callback(error);
    if (!addresses.length) return callback(unsafeUrl('DNS_EMPTY'));
    if (addresses.some(a=>!publicAddress(a.address) && !fakeIp(a.address)))
      return callback(unsafeUrl('DNS_NON_PUBLIC_IP'));
    if (addresses.some(a=>fakeIp(a.address)) && !officialFakeIp(hostname))
      return callback(unsafeUrl('DNS_FAKE_IP_198_18'));
    // Return the validated addresses directly, avoiding a second DNS lookup.
    if (options.all) callback(null,addresses);
    else callback(null,addresses[0].address,addresses[0].family);
  });
}
async function boundedDownload(value, redirects=0) {
  const url=safeUrl(value);
  return new Promise((resolve,reject) => {
    const req=https.get(url,{lookup:publicLookup},res=>{
      if ([301,302,303,307,308].includes(res.statusCode)) {
        res.resume(); clearTimeout(timer);
        if (redirects>=3 || !res.headers.location) return reject(Error('MEDIA_REDIRECT'));
        let target;
        try{target=new URL(res.headers.location,url).href;}catch{return reject(Error('MEDIA_REDIRECT'));}
        return boundedDownload(target, redirects+1).then(resolve,reject);
      }
      if (res.statusCode!==200) {res.resume(); return reject(Error('MEDIA_DOWNLOAD_FAILED'));}
      if (Number(res.headers['content-length'])>MAX_INPUT+64) {res.destroy();return reject(Error('IMAGE_TOO_LARGE'));}
      const chunks=[]; let size=0;
      res.on('data',chunk=>{size+=chunk.length;if(size>MAX_INPUT+64) req.destroy(Error('IMAGE_TOO_LARGE'));else chunks.push(chunk);});
      res.on('error',reject);res.on('end',()=>resolve(Buffer.concat(chunks)));
    });
    const timer=setTimeout(()=>req.destroy(Error('MEDIA_DOWNLOAD_TIMEOUT')),20000);
    req.on('error',reject);req.on('close',()=>clearTimeout(timer));
  });
}
function imageExtension(bytes) {
  if(bytes.subarray(0,3).equals(Buffer.from([255,216,255]))) return 'jpg';
  if(bytes.subarray(0,8).equals(Buffer.from([137,80,78,71,13,10,26,10]))) return 'png';
  throw Error('UNSUPPORTED_IMAGE');
}
async function downloadImage(item) {
  const encrypted=await boundedDownload(item.url);
  const bytes=item.aeskey ? decryptFile(encrypted,item.aeskey) : encrypted;
  if(bytes.length>MAX_INPUT)throw Error('IMAGE_TOO_LARGE');
  imageExtension(bytes);return bytes;
}
async function prepareImages({folder,pictures,download=downloadImage,verify=verifyImages}) {
  // Finish all in-flight writes before reporting failure; keep the original order
  // even when later images download first.
  const results=await Promise.allSettled(pictures.map(async (item,index)=>{
    const bytes=await download(item);
    const file=path.join(folder,`input-${index+1}.${imageExtension(bytes)}`);
    await fs.promises.writeFile(file,bytes,{flag:'wx'});
    return file;
  }));
  const failed=results.find(result=>result.status==='rejected');
  if(failed)throw failed.reason;
  const images=results.map(result=>result.value);
  await verify(images);
  return images;
}
function outputFiles(out, images) {
  if(!Array.isArray(images)||!images.length||images.length>20)throw Error('INVALID_OUTPUT');
  if(fs.lstatSync(out).isSymbolicLink() || path.relative(path.resolve(out),fs.realpathSync(out)))throw Error('INVALID_OUTPUT');
  // Python expands Windows 8.3 directory names when resolving render outputs.
  // Compare native paths on both sides, after rejecting links in the output root.
  const base=fs.realpathSync.native(out),seen=new Set();
  return images.map(file=>{
    if(typeof file!=='string')throw Error('INVALID_OUTPUT');
    const real=fs.realpathSync.native(file),relative=path.relative(base,real),stat=fs.statSync(real);
    if(!relative || relative==='..' || relative.startsWith('..'+path.sep) || path.isAbsolute(relative) ||
      fs.lstatSync(file).isSymbolicLink() || !stat.isFile() || stat.nlink>1 || stat.size>10*1024*1024 ||
      !/\.(jpe?g|png)$/i.test(real) || seen.has(real.toLowerCase()))throw Error('INVALID_OUTPUT');
    seen.add(real.toLowerCase());const bytes=fs.readFileSync(real);imageExtension(bytes);
    return {real,bytes};
  });
}
async function verifyImages(files,{sizes=false}={}){
  if(!files.length)return [];
  const root=path.resolve(__dirname,'../..');
  try{
    const result=await promisify(execFile)(path.join(root,'.venv','Scripts','python.exe'),
      [path.join(root,'scripts','wecom_verify_images.py'),...(sizes?['--sizes']:[]),...files],
      {windowsHide:true,timeout:30000,maxBuffer:4096});
    if(sizes)return JSON.parse(result.stdout);
  }catch{throw Error('INVALID_IMAGE_DATA');}
}
module.exports={publicAddress,safeUrl,publicLookup,boundedDownload,downloadImage,prepareImages,imageExtension,outputFiles,verifyImages,mediaUrlReasons};
