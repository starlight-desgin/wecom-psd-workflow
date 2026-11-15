'use strict';
const fs=require('node:fs'),path=require('node:path');
const {cleanMention}=require('./intake.cjs');
const {readState}=require('./runtime.cjs');

function statusCommand(body){
  if(body?.msgtype!=='text' || typeof body.text?.content!=='string')return null;
  const text=cleanMention(body.text.content).replace(/\s+/g,'').replace(/[，,。.!！?？:：]+$/g,'');
  if(!/(检查|查询|查看|状态|进度)/.test(text))return null;
  const match=/^(?:请|帮我|麻烦)?(?:(?:检查|查询|查看)(?:一下)?)?(?:任务(?:编号)?)?([a-f0-9]{8,64})(?:(?:的)?(?:检查|查询|查看|状态|进度)(?:一下)?)?$/i.exec(text);
  return match?match[1].toLowerCase():null;
}

const labels={preparing:'正在准备素材',queued:'正在排队',processing:'正在制作并检查图片',
  ready:'成品已检查并归档，等待发送',sending:'正在发送成品',completed:'已完成，成品已发送',
  needs_info:'等待补充素材',failed:'处理未完成，素材和已有结果已保留',
  timed_out:'制作超时，素材和已有结果已保留',delivery_failed:'成品发送失败，已有结果已保留',
  delivery_unknown:'发送回执待核查，已有结果已保留',queried:'状态查询已处理',
  cancelled:'管理员已取消，素材和已有结果已保留',superseded:'已有后续任务接替'};

function duration(ms){
  const seconds=Math.max(0,Math.floor(ms/1000));
  return seconds<60?seconds+'秒':Math.floor(seconds/60)+'分'+seconds%60+'秒';
}

function jobStatusMessage(data,chatid,token,{now=Date.now()}={}){
  // Progress is visible within the original group, including to colleagues who
  // did not submit the task. Never expose its content, sender, paths or notes.
  if(!/^[a-f0-9]{8,64}$/.test(token||''))return '任务编号无效，请核对后再查询';
  const matches=fs.readdirSync(data,{withFileTypes:true})
    .filter(e=>e.isDirectory() && /^[a-f0-9]{64}$/.test(e.name) && e.name.startsWith(token))
    .map(e=>path.join(data,e.name)).filter(folder=>{
      try{return readState(folder,'task.json')?.chatid===chatid;}catch{return false;}
    });
  if(matches.length!==1)return '未找到该群的唯一任务，请核对完整任务编号后再查询';
  const folder=matches[0],state=readState(folder,'status.json',{}),run=readState(folder,'run.json',{});
  const lines=['任务 '+path.basename(folder).slice(0,8)+'：'+(labels[state.status]||'状态待核查')];
  if(state.status==='processing'){
    const start=Date.parse(run.startedAt),activity=Date.parse(state.lastActivityAt);
    if(Number.isFinite(start))lines.push('本次制作已运行 '+duration(now-start));
    if(Number.isFinite(activity) && now-activity>120000)lines.push('最近 '+duration(now-activity)+' 未收到新的制作进度');
  }
  if(state.status==='timed_out')lines.push('需要管理员检查本次任务');
  return lines.join('\n');
}
module.exports={statusCommand,jobStatusMessage};
