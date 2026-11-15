'use strict';
const fs=require('node:fs');
const path=require('node:path');
const crypto=require('node:crypto');
const {atomicJson,readJson,stateFile,status}=require('./runtime.cjs');
const {finishReply,notify}=require('./notifications.cjs');
const {safeReason}=require('./conversations.cjs');

async function deliver({client,folder,chatid,sender,reply,files,note='',notifyCompletion=true}) {
  const receipt=stateFile(folder,'delivery.json');
  fs.mkdirSync(path.dirname(receipt),{recursive:true});
  let journal=readJson(receipt);
  const fingerprints=files.map(f=>crypto.createHash('sha256').update(f.bytes).digest('hex'));
  if(journal && JSON.stringify(journal.fingerprints)!==JSON.stringify(fingerprints))throw Error('OUTPUT_CHANGED');
  if(!journal)journal={fingerprints,items:files.map(()=>({status:'pending'})),
    notice:typeof note==='string' && note.trim()?safeReason(note):''};
  if(journal.notice===undefined && !journal.completionAttempted)
    journal.notice=typeof note==='string' && note.trim()?safeReason(note):'';
  // An interrupted send can have succeeded remotely. Never blindly repeat it.
  if(journal.items.some(i=>['sending','unknown'].includes(i.status))) {
    status(folder,{status:'delivery_unknown',sent:journal.items.filter(i=>i.status==='sent').length});
    return false;
  }
  for(let i=0;i<files.length;i++){
    const entry=journal.items[i];if(entry.status==='sent')continue;
    const f=files[i];
    let uploaded;
    try { uploaded=await client.uploadMedia(f.bytes,{type:'image',filename:path.basename(f.real)}); }
    catch {status(folder,{status:'delivery_failed',sent:i,note:'图片上传失败，已保留成品'});return false;}
    entry.status='sending';entry.startedAt=new Date().toISOString();atomicJson(receipt,journal);
    status(folder,{status:'sending',sent:i,total:files.length});
    try {
      const ack=await client.sendMediaMessage(chatid,'image',uploaded.media_id);
      if(ack?.errcode && ack.errcode!==0)throw Error('REMOTE_SEND_FAILED');
      entry.status='sent';entry.sentAt=new Date().toISOString();atomicJson(receipt,journal);
    } catch {
      entry.status='unknown';atomicJson(receipt,journal);
      status(folder,{status:'delivery_unknown',sent:i,total:files.length});return false;
    }
  }
  status(folder,{status:'completed',sent:files.length,total:files.length,mode:'media',note:journal.notice||''});
  if(!notifyCompletion)return true; // The admin's command stream reports its own resend receipt.
  const label=path.basename(folder).slice(0,8);
  const message=`处理完成，已发送 ${files.length} 张成品图片（任务 ${label}）`+
    (journal.notice?'\n素材提示：'+journal.notice:'');
  // A completed status means each image has a positive send acknowledgement.
  // Quoted text is updated only afterwards; inline stream images are unreliable.
  if(!journal.completionAttempted){
    journal.completionAttempted=true;atomicJson(receipt,journal);
    try {
      if(reply?.open && Date.now()-reply.started<290000)await finishReply(client,reply,message);
      else await notify(client,chatid,sender,message);
      journal.completionAck=true;atomicJson(receipt,journal);
    } catch {journal.completionAck=false;atomicJson(receipt,journal);}
  }
  return true;
}
module.exports={deliver};
