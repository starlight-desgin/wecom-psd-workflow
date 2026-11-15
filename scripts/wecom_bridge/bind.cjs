// One-time test-group identification. Does not respond or start any jobs.
const fs = require('node:fs');
const path = require('node:path');
const { WSClient } = require('@wecom/aibot-node-sdk');

const root = path.resolve(__dirname, '../..');
const binding = path.join(root, 'data', 'wecom_test_group.json');
let input = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', chunk => input += chunk);
process.stdin.on('end', () => {
  const credentials = JSON.parse(input);
  input = '';
  const client = new WSClient({ botId: credentials.bot_id, secret: credentials.secret,
    logger: {debug(){}, info(){}, warn(){}, error(){}} });
  client.on('authenticated', () => console.log('监听已连接，等待测试群绑定消息。'));
  client.on('error', () => console.error('企微连接失败，请检查网络或配置。'));
  client.on('message', frame => {
    const b = frame.body || {};
    if (b.chattype !== 'group' || !b.chatid || b.msgtype !== 'text') return;
    const content = String(b.text?.content || '').trim();
    if (!content.includes('绑定朋友圈素材测试群')) return;
    if (fs.existsSync(binding)) { console.error('已有群绑定，未覆盖。'); return; }
    fs.writeFileSync(binding, JSON.stringify({chatid: b.chatid}, null, 2), {flag: 'wx'});
    console.log('已收到绑定消息并记录群标识。');
    client.disconnect();
    process.exit(0);
  });
  client.connect();
});
