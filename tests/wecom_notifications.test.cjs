'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const {acknowledge, finishReply} = require('../scripts/wecom_bridge/notifications.cjs');

test('收到任务和完成结果使用同一条引用回复，并包含全部图片', async () => {
  const calls=[];
  const client={replyStream:async (...args) => {calls.push(args);}};
  const frame={headers:{req_id:'original-request'}};
  const state=await acknowledge(client,frame,false);
  const a=Buffer.from('picture-a'),b=Buffer.from('picture-b');
  await finishReply(client,state,'处理完成，成品图片如下',[{bytes:a},{bytes:b}]);
  assert.equal(calls.length,2);
  assert.equal(calls[0][0],frame); assert.equal(calls[1][0],frame);
  assert.equal(calls[0][1],calls[1][1]);
  assert.equal(calls[0][3],false); assert.equal(calls[1][3],true);
  assert.equal(calls[1][4].length,2);
  assert.equal(calls[1][4][0].image.md5,crypto.createHash('md5').update(a).digest('hex'));
  assert.equal(calls[1][4][1].image.base64,b.toString('base64'));
  await assert.rejects(() => finishReply(client,state,'repeat'),/不可用/);
});

test('等待队列和核对问题使用同一条引用回复',async()=>{
  const calls=[];const client={replyStream:async(...args)=>calls.push(args)};
  const state=await acknowledge(client,{headers:{req_id:'r'}},true);
  await finishReply(client,state,'素材需核对，请补充');
  assert.equal(calls[0][2],'已收到，任务正在排队');
  assert.equal(calls[1][2],'素材需核对，请补充');
  assert.equal(calls[1][4],undefined);
});
