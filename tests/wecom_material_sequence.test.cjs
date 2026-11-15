'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {orderedMaterials} = require('../scripts/wecom_bridge/material_sequence.cjs');

test('保留管理前后文字与对应图片的排列顺序', () => {
  const items=[{msgtype:'text',text:{content:'管理前'}},{msgtype:'image',image:{url:'a'}},
    {msgtype:'text',text:{content:'管理后'}},{msgtype:'image',image:{url:'b'}}];
  assert.deepEqual(orderedMaterials(items,['before.png','after.jpg']),[
    {type:'text',text:'管理前'},{type:'image',path:'before.png'},
    {type:'text',text:'管理后'},{type:'image',path:'after.jpg'}]);
});
test('缺少图片或数量不一致时不静默错配', () => {
  assert.throws(() => orderedMaterials([{msgtype:'image',image:{}}],[]),/图片信息不完整/);
  assert.throws(() => orderedMaterials([],['unexpected.jpg']),/图文数量不一致/);
});
