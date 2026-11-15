"""Save robot credentials encrypted for the current Windows account."""
import asyncio
import json
import os
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import dpapi
from scripts.wecom_connection_check import check

target = ROOT / 'data' / 'wecom_robot.dpapi'
window = tk.Tk()
window.title('配置朋友圈素材机器人')
window.geometry('520x200')
tk.Label(window, text='Bot ID').pack(anchor='w', padx=20, pady=(12, 0))
bot = tk.Entry(window, width=64)
bot.pack(padx=20)
tk.Label(window, text='Secret（输入不显示）').pack(anchor='w', padx=20, pady=(8, 0))
secret = tk.Entry(window, width=64, show='•')
secret.pack(padx=20)
status = tk.StringVar(value='验证通过后仅加密保存在本机当前 Windows 账户')
tk.Label(window, textvariable=status).pack(pady=8)

def submit():
    bot_id, key = bot.get().strip(), secret.get().strip()
    if not bot_id or not key:
        messagebox.showerror('配置失败', '请填写 Bot ID 和 Secret')
        return
    button.config(state='disabled')
    status.set('正在验证，请稍候…')
    def work():
        try:
            valid = asyncio.run(check(bot_id, key))
            if not valid:
                raise ValueError('认证失败，请核对信息和网络')
            encrypted = dpapi(json.dumps({'bot_id': bot_id, 'secret': key}).encode('utf-8'))
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_suffix('.tmp')
            temporary.write_bytes(encrypted)
            os.replace(temporary, target)
        except Exception:
            window.after(0, lambda: (status.set('验证失败，请核对信息和网络'), button.config(state='normal')))
        else:
            window.after(0, lambda: (messagebox.showinfo('配置完成', '验证成功，已加密保存'), window.destroy()))
    threading.Thread(target=work, daemon=True).start()

button = tk.Button(window, text='验证并保存', command=submit)
button.pack()
window.mainloop()
