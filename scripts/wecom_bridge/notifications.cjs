'use strict';
const {generateReqId} = require('@wecom/aibot-node-sdk');
const crypto = require('node:crypto');

function mention(userid) {
  if (typeof userid !== 'string' || !/^[\w.\-@]+$/.test(userid) || userid === '@all') return '';
  return userid;
}

async function acknowledge(client, frame, waiting, jobId) {
  const state = {frame, streamId:generateReqId('stream'), started:Date.now(), open:true};
  const label=jobId?'（任务 '+jobId.slice(0,8)+'）':'';
  await client.replyStream(frame, state.streamId, (waiting ? '已收到，任务正在排队' : '已收到，开始处理')+label, false);
  return state;
}

async function finishReply(client, state, message, files = []) {
  if (!state?.open) throw Error('原消息引用回复不可用');
  if (files.length > 10) throw Error('引用回复最多支持 10 张图片');
  const items = files.map(({bytes}) => ({msgtype:'image',image:{base64:bytes.toString('base64'),md5:crypto.createHash('md5').update(bytes).digest('hex')}}));
  await client.replyStream(state.frame, state.streamId, message, true, items.length ? items : undefined);
  state.open = false;
}

async function notify(client, chatid, userid, message) {
  const at = mention(userid);
  // The intelligent-bot markdown channel displayed <@userid> literally in a real group.
  // Identify the sender without claiming that an actual mention notification was sent.
  const content = at ? `发送人（账号 ${at}）：${message}` : message;
  await client.sendMessage(chatid, {msgtype:'markdown', markdown:{content}});
  return false;
}

module.exports = {mention, acknowledge, finishReply, notify};
