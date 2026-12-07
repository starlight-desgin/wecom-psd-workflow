'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {readJson,stateFile,status} = require('./runtime.cjs');
const {outputFiles} = require('./safe_media.cjs');
const {outputRoot,plainDirectory} = require('./archive.cjs');
const {deliver} = require('./delivery.cjs');

const hash = bytes => crypto.createHash('sha256').update(bytes).digest('hex');
const retryable = new Set(['failed','timed_out','needs_info','cancelled','delivery_failed']);
const cancellable = new Set(['preparing','queued','processing']);

function resultIn(folder) {
  const file = path.join(folder,'result.json');
  if (!fs.existsSync(file)) return null;
  const stat = fs.lstatSync(file);
  if (!stat.isFile() || stat.isSymbolicLink() || stat.nlink>1 || stat.size>1024*1024) throw Error('INVALID_RESULT');
  try { return readJson(file); } catch { return null; }
}

function under(directory,file) {
  if (typeof file!=='string' || !path.isAbsolute(file)) return false;
  const relative = path.relative(directory,file);
  return !!relative && relative!=='..' && !relative.startsWith('..'+path.sep) && !path.isAbsolute(relative);
}

function regularInput(file) {
  try { const info=fs.lstatSync(file); return info.isFile() && !info.isSymbolicLink() && info.nlink===1; }
  catch { return false; }
}

async function originalImages(folder,task,root) {
  const revision=readJson(stateFile(folder,'status.json'),{}).latestDeliveredRevision;
  let records=folder;
  if(revision!==undefined){
    if(typeof revision!=='string' || !/^[a-z0-9][a-z0-9-]{0,63}$/.test(revision))return null;
    records=path.join(path.dirname(stateFile(folder,'delivery.json')),'revisions',revision);
    if(readJson(path.join(records,'status.json'))?.status!=='completed')return null;
  }
  const journal = readJson(stateFile(records,'delivery.json'));
  if(revision && (!journal?.fingerprints?.length || journal.items?.length!==journal.fingerprints.length ||
     !journal.items.every(item=>item?.status==='sent')))return null;
  const manual = journal ? null : readJson(stateFile(records,'manual_delivery.json'));
  const hashes = journal?.fingerprints ?? (manual?.success===true ? [manual.sha256] : []);
  if (!Array.isArray(hashes) || !hashes.length || hashes.length>20 || !hashes.every(h=>/^[a-f0-9]{64}$/.test(h))) return null;
  const output = path.join(folder,'output');
  try {
    const result = resultIn(records);
    if (result?.status==='completed' && Array.isArray(result.images) && result.images.length===hashes.length &&
        result.images.every(file=>under(output,file))) {
      const files = outputFiles(output,result.images);
      if (files.every((file,i)=>hash(file.bytes)===hashes[i])) return files;
    }
  } catch { /* Local products may have been cleaned up. Check this job's verified archive. */ }
  const privacy = task.kind==='photo_privacy';
  const manifest = readJson(stateFile(records,privacy?'privacy-archive.json':'archive.json'));
  if (!manifest?.verifiedAt || !Array.isArray(manifest.images) || manifest.images.length!==hashes.length) return null;
  const name = privacy ? '原图隐私处理_'+hash(path.resolve(folder)).slice(0,12) : '任务_'+task.id.slice(0,12);
  const directory = path.join(root,'JPG',name);
  try {
    await plainDirectory(directory);
    const files = [];
    for (const [i,file] of manifest.images.entries()) {
      if (!under(directory,file) || path.relative(directory,path.dirname(file)) || !/\.jpe?g$/i.test(file)) return null;
      const stat = await fs.promises.lstat(file);
      if (stat.isSymbolicLink() || !stat.isFile() || stat.nlink>1 || stat.size>10*1024*1024) return null;
      const bytes = await fs.promises.readFile(file);
      if (hash(bytes)!==hashes[i]) return null;
      files.push({real:file,bytes});
    }
    return files;
  } catch { return null; }
}

class AdminJobs {
  constructor({data,queue,enqueue,cancelActive,health,getClient}) {
    Object.assign(this,{data,queue,enqueue,cancelActive,health,getClient});
    this.resending = new Set();
  }
  async operate(action,{task},commandDir) {
    const id=task.id, label=id.slice(0,8), folder=path.join(this.data,id);
    if (path.relative(fs.realpathSync(this.data),fs.realpathSync(folder))!==id || fs.lstatSync(folder).isSymbolicLink())
      throw Error('INVALID_TASK_DIRECTORY');
    // Refresh after the command stream's first acknowledgement. The job may have finished.
    const state = readJson(stateFile(folder,'status.json'),{});
    const commandId = path.basename(commandDir);
    if (!/^[a-f0-9]{64}$/.test(commandId)) throw Error('INVALID_COMMAND_ID');
    if (action==='cancel') {
      if (!cancellable.has(state.status)) return '任务 '+label+' 当前已结束或进入发送阶段，无法取消。';
      status(folder,{status:'cancelled',cancelledAt:new Date().toISOString(),lastAdminCommand:commandId});
      this.queue.cancelWaiting(id);
      this.cancelActive(id);
      this.health();
      return '已取消任务 '+label+'，素材和已有成品已保留。';
    }
    if (this.resending.has(id) || this.queue.jobs.has(id)) return '任务 '+label+' 正在处理，请稍后查看进度。';
    const repeat = action==='resend' && ['completed','delivery_unknown'].includes(state.status);
    const firstDelivery = readJson(stateFile(folder,'delivery.json'));
    const resumeDelivery = state.status==='delivery_failed' && firstDelivery?.fingerprints?.length>0;
    if (repeat || resumeDelivery) {
      this.resending.add(id);
      try {
        const files = await originalImages(folder,task,outputRoot());
        if (!files) return '任务 '+label+' 的本机和归档图片无法与原发送记录核对，请引用原素材重新制作。';
        // Each explicit resend has its own journal. Original positive and uncertain
        // acknowledgements remain available, including after a partial new send.
        const receiptDir = repeat ? commandDir : folder;
        const done = await deliver({client:this.getClient(),folder:receiptDir,chatid:task.chatid,
          files,notifyCompletion:false});
        if (!done) {
          const receipt = readJson(stateFile(receiptDir,'status.json'),{});
          return '任务 '+label+' 已确认发送 '+(receipt.sent||0)+' / '+files.length+' 张，请先核对群内图片。';
        }
        if (resumeDelivery) return '任务 '+label+' 已按原回执续发，整套 '+files.length+' 张成品均已发到本群。';
        status(folder,{status:'completed',sent:files.length,total:files.length,lastAdminResend:commandId,
          resentAt:new Date().toISOString()});
        return '任务 '+label+' 的 '+files.length+' 张成品已补发到本群。';
      } finally { this.resending.delete(id); }
    }
    if (!retryable.has(state.status)) {
      if (state.status==='completed') return '任务 '+label+' 已完成，需要再次收图可发送「补发成品 '+label+'」。';
      if (state.status==='delivery_unknown') return '任务 '+label+' 的原发送回执待核查。核对群消息后，可用「补发成品 '+label+'」再发整套图片。';
      return '任务 '+label+' 当前无法重试，请先查询进度。';
    }
    const answer = resultIn(folder);
    const out = path.join(folder,'output');
    const hasResult = answer?.status==='completed' && Array.isArray(answer.images) && answer.images.length>0 &&
      answer.images.length<=20 && answer.images.every(file=>under(out,file) && regularInput(file)) &&
      !['ARCHIVE_PSD_MISSING','PRIVACY_REVIEW_REQUIRED','INVALID_IMAGE_DATA','INVALID_RESULT','INVALID_OUTPUT'].includes(state.errorCode);
    if (action==='resend' && !hasResult) return '任务 '+label+' 尚无已验收成品，可发送「重试任务 '+label+'」继续制作和检查。';
    if (firstDelivery?.items?.some(item=>['sending','unknown'].includes(item.status))) return '原发送回执待核查，请先检查群内图片。';
    if (!task.ready || !Array.isArray(task.images) || (!hasResult && (!regularInput(path.join(folder,'request.txt')) ||
        !task.images.every(file=>under(folder,file) && regularInput(file))))) return '任务 '+label+' 的原素材不完整，请原发送人重新提交。';
    if (!this.queue.canAccept(task.key)) return '队列暂满，请稍后重试任务 '+label+'。';
    const waiting = this.queue.willWait(task.key);
    if (!hasResult && fs.existsSync(path.join(folder,'result.json')))
      fs.copyFileSync(path.join(folder,'result.json'),path.join(commandDir,'previous-result.json'),fs.constants.COPYFILE_EXCL);
    // A failed result stays intact until the new attempt produces a valid answer.
    // The persisted retry id lets startup recovery resume the exact same attempt.
    const previous = state.status;
    status(folder,{status:'queued',adminRun:hasResult?null:commandId,lastAdminCommand:commandId,
      adminAttemptLimit:Math.max(2,(state.attempts||0)+1),retryFrom:previous,
      retryQueuedAt:new Date().toISOString(),errorCode:null});
    this.enqueue(task,folder,null);
    this.health();
    return '任务 '+label+(waiting?' 已重新排队，':' 已受理重试，')+
      (hasResult?'将复核已有成品并继续发送。':'将用原素材继续制作和检查。');
  }
}

module.exports = {AdminJobs};
