'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {readState, readJson} = require('./runtime.cjs');
const {isPrivacyTask} = require('./privacy.cjs');
const {cleanMention} = require('./intake.cjs');

function senderKey(chatid, userid) {
  if (!chatid || !userid) return null;
  return crypto.createHash('sha256').update(JSON.stringify([chatid, userid])).digest('hex');
}
function isRevision(text) {
  return /(修改|调整|改成|改为|改一下|更改|修正|不对|有误|错误|重做|重新制作|重新生成|上一(张|条|个|次)|刚才|之前|上次|替换|补充|重新处理|字体.{0,5}(大|小)|颜色.{0,5}(改|换))/.test(text);
}
function chooseContext(text, pictureCount, previousStatus, hasPrevious) {
  if (pictureCount > 0 && isPrivacyTask(text)) {
    // Exposure adjustments can be part of a fresh photo brief.
    const intent = text.replace(/调整(?:一下)?(?:亮度|曝光|色温|色彩)/g, '');
    if (isRevision(intent) || /继续|接着|沿用|同上|上条|上张|原来/.test(intent)) {
      return hasPrevious ? 'revision' : 'missing';
    }
    return 'new';
  }
  const refersToPrevious = /(上一(张|条|个|次)|刚才|之前|上次|原图|原来|重新制作|重新生成|重新处理)/.test(text);
  const command = text.replace(/@素材处理/g,'').trim();
  const explicitRevision = refersToPrevious || /^(请|帮我|麻烦)?\s*(把|将|修改|调整|改成|改为|改一下|更改|修正|重做|替换|补充|重新)/.test(command);
  if (explicitRevision && isRevision(text)) return hasPrevious ? 'revision' : 'missing';
  if (pictureCount >= 2 && /姓名\s*[:：]/.test(text) && /管理前\s*[:：]/.test(text) &&
      /管理后\s*[:：]/.test(text) && !isRevision(text) && !/继续|沿用|同上|接着|上条|上张/.test(text)) return 'new';
  const freshCover = /医院|心智高/.test(text) && /[\r\n]/.test(text) && !refersToPrevious;
  if (freshCover) return 'new';
  if (!pictureCount && /(?:正常|隐私)版/.test(command) && /打码|眼|重发|补发|重新发送/.test(command))
    return hasPrevious ? 'revision' : 'missing';
  if (isRevision(text)) return hasPrevious ? 'revision' : 'missing';
  if (hasPrevious && previousStatus === 'needs_info') return 'revision';
  return 'new';
}
function quotedJob(data, key, text, leadingOnly=false) {
  const match = /任务(?:编号)?\s*[:：]?\s*([a-f0-9]{8,64})\b/i.exec(cleanMention(typeof text==='string'?text:''));
  if (!match || (leadingOnly && match.index!==0)) return null;
  const token = match[1].toLowerCase();
  const matches = fs.readdirSync(data,{withFileTypes:true}).filter(e => e.isDirectory() && /^[a-f0-9]{64}$/.test(e.name) && e.name.startsWith(token));
  const own = matches.filter(e => {
    try { return readState(path.join(data,e.name),'task.json')?.key === key; } catch { return false; }
  });
  if (own.length!==1) throw Error('QUOTED_TASK_UNAVAILABLE');
  return path.join(data,own[0].name);
}
function loadPrevious(data, key) {
  if (!key) return null;
  const p = path.join(data, '_senders', key + '.json');
  if (!fs.existsSync(p)) return null;
  const v = JSON.parse(fs.readFileSync(p, 'utf8'));
  if (!/^[a-f0-9]{64}$/.test(v.job || '')) throw Error('任务关联记录无效');
  const folder = path.join(data, v.job);
  if (!fs.existsSync(path.join(folder, 'request.txt'))) throw Error('原任务记录不存在');
  return folder;
}
function savePrevious(data, key, folder) {
  if (!key) return;
  const id = path.basename(folder);
  if (!/^[a-f0-9]{64}$/.test(id)) throw Error('任务标识无效');
  const dir = path.join(data, '_senders'); fs.mkdirSync(dir, {recursive:true});
  const target = path.join(dir, key + '.json');
  // Recovering an older job must not steal the sender's latest revision target.
  if (fs.existsSync(target)) {
    if (readJson(target)?.job === id) return;
    const latest = loadPrevious(data, key);
    const oldTask = latest && readState(latest, 'task.json');
    const newTask = readState(folder, 'task.json');
    if (oldTask?.key === key && newTask?.key === key &&
        Date.parse(oldTask.receivedAt) > Date.parse(newTask.receivedAt)) return;
  }
  const tmp = path.join(dir, key + '.' + crypto.randomUUID() + '.tmp');
  fs.writeFileSync(tmp, JSON.stringify({job:id}), {flag:'wx'});
  fs.renameSync(tmp,target);
}
function safeReason(reason) {
  const s = typeof reason === 'string' ? reason.replace(/[\r\n\t]+/g,' ').replace(/[<>]/g, '').replace(/@/g,'＠').trim() : '';
  return s ? s.slice(0,300) : '素材信息不足，请补充后再次 @机器人';
}
module.exports = {senderKey, isRevision, chooseContext, loadPrevious, savePrevious, safeReason, quotedJob};
