'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {generateReqId} = require('@wecom/aibot-node-sdk');
const {cleanMention} = require('./intake.cjs');
const {senderKey} = require('./conversations.cjs');
const {atomicJson, readJson} = require('./runtime.cjs');

const actions = new Map([
  ['菜单','menu'], ['管理菜单','menu'], ['管理员菜单','menu'], ['文字菜单','help'],
  ['机器人状态','status'], ['当前队列','queue'], ['最近任务','recent'],
  ['暂停接单','pause'], ['恢复接单','resume']
]);
const jobActions = new Map([['取消任务','cancel'], ['重试任务','retry'], ['补发成品','resend'], ['补发任务','resend']]);
const stages = {preparing:'准备素材',queued:'排队中',processing:'制作中',ready:'待发送',sending:'发送中',
  completed:'已完成',failed:'失败',timed_out:'超时',needs_info:'待补充',cancelled:'已取消',
  delivery_failed:'发送失败',delivery_unknown:'回执待核查',superseded:'已被接替'};
const jobHelp = '群里 @素材处理 后发送「取消任务 编号」「重试任务 编号」或「补发成品 编号」。补发会把整套已验收图片再发到本群。';
const textMenu = [
  '素材处理管理菜单', '在本群 @素材处理 后发送以下口令',
  '机器人状态　查看接单状态和当前任务', '当前队列　按入队顺序查看任务编号', '最近任务　查看最近六项制作记录',
  '检查任务 编号　查看单项进度', '暂停接单 / 恢复接单　控制新任务，已接任务继续处理',
  '取消任务 编号　停止尚未发送的任务', '重试任务 编号　用原素材继续失败、超时或已取消的任务',
  '补发成品 编号　把已验收图片补发到本群'
].join('\n');
const digest = value => crypto.createHash('sha256').update(value).digest('hex');

function adminCommand(body) {
  if (body?.msgtype !== 'text' || typeof body.text?.content !== 'string' || body.text.content.length > 256) return null;
  const text = cleanMention(body.text.content).replace(/[。！？!?]+$/u,'').trim();
  if (/[\r\n]/.test(text)) return null;
  if (actions.has(text)) return {action:actions.get(text)};
  const match = /^(取消任务|重试任务|补发成品|补发任务)\s*([a-f0-9]{8,64})$/i.exec(text);
  if (match) return {action:jobActions.get(match[1]), token:match[2].toLowerCase()};
  const invalid = /^(取消任务|重试任务|补发成品|补发任务)(?:[ \t]+\S+|[a-f0-9]+)?$/i.exec(text);
  return invalid ? {action:'usage', verb:invalid[1]} : null;
}

// Management authority comes only from the broker's records, outside the model's workspace.
function groupJobs(control, group, prefix = '', ids = null) {
  const names = ids ?? fs.readdirSync(control,{withFileTypes:true}).filter(item=>item.isDirectory()).map(item=>item.name);
  const jobs = [];
  for (const id of names) {
    if (!/^[a-f0-9]{64}$/.test(id) || !id.startsWith(prefix)) continue;
    try {
      const record = path.join(control,id);
      const task = readJson(path.join(record,'task.json'));
      if (task?.version !== 2 || task.id !== id || task.chatid !== group ||
          typeof task.sender !== 'string' || !task.sender || task.key !== senderKey(group,task.sender)) continue;
      const state = readJson(path.join(record,'status.json'));
      if (state && state.status !== 'queried') jobs.push({task,state});
    } catch { /* An incomplete record cannot be used as a management target. */ }
  }
  return jobs;
}

function displayId(job, matches) {
  const id = job.task.id;
  let length = 8;
  while (length < id.length && matches.some(other=>other.task.id!==id && other.task.id.startsWith(id.slice(0,length)))) length++;
  return id.slice(0,length);
}

class AdminMenu {
  constructor({control, binding, activity, manageJob, log, onIntakeChange}) {
    this.control = control;
    this.group = binding?.chatid;
    this.owner = binding?.adminUserId;
    this.activity = activity;
    this.manageJob = manageJob;
    this.log = log;
    this.onIntakeChange = onIntakeChange;
    this.directory = path.join(control,'_admin',digest(this.group || 'unbound'));
    this.intakeFile = path.join(this.directory,'intake.json');
    this.requests = path.join(this.directory,'requests');
    try { this.paused = readJson(this.intakeFile)?.paused === true; }
    catch { this.paused = true; this.log('接单状态需核查'); }
  }

  isOwner(userid) { return typeof this.owner === 'string' && !!this.owner && userid === this.owner; }
  handled(id) { return fs.existsSync(path.join(this.requests,id)); }

  claim(id, action, sender) {
    fs.mkdirSync(this.requests,{recursive:true});
    const dir = path.join(this.requests,id);
    try { fs.mkdirSync(dir); } catch (error) { if (error.code==='EEXIST') return null; throw error; }
    const record = {action, sender, chatid:this.group, receivedAt:new Date().toISOString()};
    atomicJson(path.join(dir,'command.json'),record);
    return dir;
  }

  view(action) {
    const {connected, activeJob, activeJobs = activeJob ? [activeJob] : [], ids} = this.activity();
    const intake = this.paused ? '已暂停接单' : '正在接单';
    const activeSet = new Set(activeJobs);
    const waiting = ids.filter(id=>!activeSet.has(id)).length;
    const summary = [connected?'在线':'连接中',intake,'等待 '+waiting+' 项'].join(' · ');
    if (action==='menu') return {title:'素材处理管理菜单', description:summary, body:jobHelp, rows:[]};
    if (action==='status') return {title:'机器人状态',description:summary,
      body:activeJobs.length?'当前正在处理任务 '+activeJobs.map(id=>id.slice(0,8)).join('、'):'当前没有正在制作的任务',rows:[]};
    if (action==='pause' || action==='resume') {
      const paused = action==='pause';
      fs.mkdirSync(this.directory,{recursive:true});
      atomicJson(this.intakeFile,{paused,updatedAt:new Date().toISOString()});
      this.paused = paused;
      this.onIntakeChange?.();
      return {title:paused?'已暂停接单':'已恢复接单',description:'',
        body:paused?'已接任务继续处理。发送「恢复接单」可重新接收新素材。':'群成员可以继续提交素材。',rows:[]};
    }
    const recent = action==='recent';
    let jobs = groupJobs(this.control,this.group,'',recent?null:ids);
    if (recent) jobs = jobs.sort((a,b)=>Date.parse(b.task.receivedAt)-Date.parse(a.task.receivedAt)).slice(0,6);
    const rows = jobs.map(job=>{
      const time = new Date(job.task.receivedAt);
      const stamp = Number.isFinite(time.getTime()) ? new Date(time.getTime()+8*3600000).toISOString().slice(5,16).replace('T',' ') : '';
      return {keyname:stages[job.state.status]||'待核查',value:[displayId(job,jobs),stamp].filter(Boolean).join('　')};
    });
    let body = recent?'按收到素材的时间排列':'按入队顺序排列';
    if (!rows.length) body = recent?'暂无制作记录':'当前队列为空';
    return {title:recent?'最近任务':'当前队列',description:summary,body,rows};
  }

  card(taskId, view) {
    const buttons = [['机器人状态','status'],['当前队列','queue'],['最近任务','recent'],
      this.paused?['恢复接单','resume']:['暂停接单','pause']];
    return {card_type:'button_interaction',task_id:taskId,
      main_title:{title:view.title,desc:view.description},
      sub_title_text:view.rows.length>6?'前六项如下。发送「当前队列」可查看全部。':view.body,
      ...(view.rows.length ? {horizontal_content_list:view.rows.slice(0,6)} : {}),
      button_list:buttons.map(([text,key])=>({text,key:'material_admin_'+key,style:1}))};
  }

  text(view) {
    return [view.title,view.description,view.body,...view.rows.map(row=>row.value+'　'+row.keyname)].filter(Boolean).join('\n');
  }

  async handleText(client, frame, id, command) {
    const body = frame.body;
    if (body.chattype!=='group' || body.chatid!==this.group) return;
    const dir = this.claim(id,command.action,body.from.userid);
    if (!dir) return;
    const receipt = path.join(dir,'command.json');
    const record = fields => atomicJson(receipt,{...readJson(receipt),...fields});
    const stream = generateReqId('stream');
    const reply = async (message,finish=true)=>{
      await client.replyStream(frame,stream,message,finish);
      if (finish) record({reply:'text',repliedAt:new Date().toISOString()});
    };
    if (command.action==='intakePaused') {
      await reply('当前已暂停接单，恢复后请重新发送素材。'); return;
    }
    if (!this.isOwner(body.from.userid)) {
      await reply('管理菜单仅供本群管理员操作。查看任务进度可发送「检查任务 编号」。'); return;
    }
    if (command.action==='menu') {
      try { await client.replyTemplateCard(frame,this.card('matadmin_'+id,this.view('menu'))); }
      catch { await reply(textMenu); return; }
      record({reply:'card',repliedAt:new Date().toISOString()});
      return;
    }
    if (command.action==='help') { await reply(textMenu); return; }
    if (command.action==='usage') { await reply('请在「'+command.verb+'」后填写任务编号，可在「最近任务」中查看。'); return; }
    if (!command.token) { await reply(this.text(this.view(command.action))); return; }
    const matches = groupJobs(this.control,this.group,command.token);
    if (matches.length!==1) {
      const message = matches.length ? '编号匹配多项，请使用较长编号　'+matches.map(job=>displayId(job,matches)).join('　') : '本群没有找到该任务，请核对编号。';
      await reply(message); return;
    }
    record({target:matches[0].task.id});
    if (command.action==='resend' || command.action==='retry')
      await reply('正在核对任务 '+command.token,false).catch(()=>{});
    let message;
    try { message = await this.manageJob(command.action,matches[0],dir); }
    catch { this.log('管理操作需核查',id); message='本次操作未完成，请查询任务状态。素材和回执已保留。'; }
    await reply(message);
  }

  async handleCard(client,frame,botId) {
    const body = frame.body || {}, event = body.event || {};
    if (body.msgtype!=='event' || event.eventtype!=='template_card_event' || !botId || body.aibotid!==botId ||
        !this.isOwner(body.from?.userid) || body.chatid!==this.group ||
        (body.chattype && body.chattype!=='group') || typeof body.msgid!=='string' || !body.msgid || body.msgid.length>256) return;
    // Raw WeCom callbacks nest the button data. Some SDK versions expose it flat.
    const detail = event.template_card_event ?? event;
    const issued = /^matadmin_([a-f0-9]{64})$/.exec(detail.task_id || '');
    const button = /^material_admin_(status|queue|recent|pause|resume)$/.exec(detail.event_key || '');
    if (!issued || !button) return;
    const source = readJson(path.join(this.requests,issued[1],'command.json'));
    if (source?.action!=='menu' || source.sender!==this.owner || source.chatid!==this.group) return;
    if (!this.claim(digest('card\n'+body.msgid),button[1],body.from.userid)) return;
    const view = this.view(button[1]);
    try { await client.updateTemplateCard(frame,this.card(detail.task_id,view),[this.owner]); }
    catch {
      // The action already ran. Reply with its result without applying it again.
      await client.sendMessage(this.group,{msgtype:'markdown',markdown:{content:this.text(view)+'\n群里也可 @素材处理 文字菜单'}});
    }
  }
}

module.exports = {AdminMenu,adminCommand};
