'use strict';

function orderedMaterials(items, files) {
  let index = 0;
  const sequence = [];
  for (const item of items) {
    if (item.msgtype === 'text') sequence.push({type:'text',text:item.text?.content || ''});
    else if (item.msgtype === 'image') {
      if (!item.image?.url || !files[index]) throw Error('图片信息不完整');
      sequence.push({type:'image',path:files[index++]});
    }
  }
  if (index !== files.length) throw Error('图文数量不一致');
  return sequence;
}
module.exports = {orderedMaterials};
