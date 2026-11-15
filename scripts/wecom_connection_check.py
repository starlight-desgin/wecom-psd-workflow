"""Interactive, temporary authentication check; does not read or send chat messages."""
import asyncio
import getpass
import sys

from aibot import WSClient, WSClientOptions


class QuietLogger:
    def debug(self, *args): pass
    def info(self, *args): pass
    def warn(self, *args): pass
    def error(self, *args): pass


async def check(bot_id, secret):
    result = asyncio.Event()
    state = {"authenticated": False}
    client = WSClient(WSClientOptions(bot_id=bot_id, secret=secret,
                                     max_reconnect_attempts=0, logger=QuietLogger()))

    @client.on('authenticated')
    def authenticated():
        state['authenticated'] = True
        result.set()

    @client.on('error')
    def error(_):
        result.set()

    try:
        await client.connect()
        await asyncio.wait_for(result.wait(), timeout=20)
        return state['authenticated']
    finally:
        client.disconnect()


def main():
    print('仅测试连接认证，不接收或发送群消息；输入不会写入文件。')
    bot_id = input('Bot ID: ').strip()
    secret = getpass.getpass('Secret（输入时不显示）: ').strip()
    if not bot_id or not secret:
        print('缺少 Bot ID 或 Secret。')
        return 1
    try:
        ok = asyncio.run(check(bot_id, secret))
    except (Exception, KeyboardInterrupt):
        ok = False
    print('认证成功。' if ok else '认证未成功，请检查密钥、网络和机器人配置。')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
