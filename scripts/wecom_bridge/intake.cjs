'use strict';
function messageItems(message) {
  if (!message) return [];
  if (message.msgtype === 'mixed') {
    if (!Array.isArray(message.mixed?.msg_item)) throw Error('INVALID_MATERIALS');
    return message.mixed.msg_item;
  }
  if (message.msgtype === 'text') return [{msgtype:'text',text:message.text}];
  if (message.msgtype === 'image') return [{msgtype:'image',image:message.image}];
  throw Error('UNSUPPORTED_TYPE');
}
function cleanMention(text) {
  return text.replace(/@素材处理/g,'').replace(/<@[^>]+>/g,'').trim();
}
function collectMaterials(body) {
  // Preserve the quoted material before the current correction. Never query an
  // unrelated person's history or silently borrow another sender's last job.
  const quoted = body.quote ? messageItems(body.quote) : [];
  const current = messageItems(body);
  const items = [...quoted, ...current];
  if (items.length > 50) throw Error('TOO_MANY_MATERIALS');
  let count=0, textLength=0;
  for (const item of items) {
    if (item.msgtype === 'image') {
      if (typeof item.image?.url !== 'string' || item.image.url.length > 16000) throw Error('INVALID_MATERIALS');
      count++;
    } else if (item.msgtype === 'text' && typeof item.text?.content === 'string') {
      textLength += item.text.content.length;
    } else throw Error('UNSUPPORTED_TYPE');
  }
  if (count > 8) throw Error('TOO_MANY_IMAGES');
  if (textLength > 8000) throw Error('TEXT_TOO_LONG');
  const quoteText=quoted.filter(x=>x.msgtype==='text').map(x=>x.text.content).join('\n');
  const currentText=current.filter(x=>x.msgtype==='text').map(x=>x.text.content).join('\n');
  return {items, currentText, quoteText, hasQuote:quoted.length>0, quoteItems:quoted.length,
    request: (quoteText ? '【引用素材】\n'+quoteText+'\n【本次要求】\n' : '') + currentText,
    empty:count===0 && !cleanMention(quoteText+'\n'+currentText),
    pictures:items.filter(x=>x.msgtype==='image').map(x=>x.image)};
}
module.exports={messageItems,cleanMention,collectMaterials};
