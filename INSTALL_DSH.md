# 琮盉 CONGHE · DSH 远程部署 / 验收任务指令

> 下面的代码块可以**整段粘贴给 DSH（DeepSeek Harness）在 NAS 远端执行**。请要求 DSH 把每一步原始输出（含报错）贴回来，不要只说“成功了”。
> 不要把真实密码、MySQL root 密码、`config.json` 密钥写进 Git 或公开文档；需要时用占位符。

---

## 一、当前 NAS 验收指令

```text
任务：在当前 FNOS NAS 上验收「琮盉 CONGHE」的部署状态。全部在 NAS 远端执行，把每一步原始输出完整贴回来。

PROJECT=/home/SSH/Doubao/chats/2026-12-25/new-chat/conghe
LAN_IP=$(hostname -I | awk '{print $1}')
TS_IP=$(tailscale ip -4 2>/dev/null | head -1 || true)

echo "== 1. 账号、PATH 与依赖 =="
echo "USER=$(whoami) HOME=$HOME"
echo "PATH=$PATH"
printf '%s\n' "$PATH" | tr ':' '\n' | grep -x '/home/SSH/.npm-global/bin' || echo "NOTE: /home/SSH/.npm-global/bin 不在 PATH（本服务不依赖 npm）"
/usr/bin/python3 --version
ffmpeg -version | head -1
curl -sS --max-time 4 http://127.0.0.1:11434/api/tags | head -c 300; echo

echo "== 2. systemd user 单元关键行 =="
grep -H -E '^(ExecStart|WorkingDirectory|Environment)=' \
  ~/.config/systemd/user/conghe.service \
  ~/.config/systemd/user/conghe-pulse-refresh.service \
  ~/.config/systemd/user/conghe-ai-writers.service
cat ~/.config/systemd/user/conghe-pulse-refresh.timer
cat ~/.config/systemd/user/conghe-ai-writers.timer

echo "== 3. 服务 / 定时器 / linger =="
systemctl --user daemon-reload
systemctl --user show conghe.service -p Id -p ExecMainPID -p ExecStart -p ActiveState -p SubState -p UnitFileState -p FragmentPath
systemctl --user is-active conghe.service conghe-pulse-refresh.timer conghe-ai-writers.timer
systemctl --user is-enabled conghe.service conghe-pulse-refresh.timer conghe-ai-writers.timer
systemctl --user is-active today-pulse.service today-pulse-refresh.timer 2>&1 || true
loginctl show-user SSH -p Linger
systemctl --user list-timers --all --no-pager | grep -E 'conghe|NEXT' || true

echo "== 4. 端口与 HTTP 可达性 =="
ss -ltnp | grep 8899 || true
for p in / /explore /ai /pulse /post/welcome-to-conghe /user/ai_xiaoman /themes /plugins /login /static/x.css; do
  curl -sS -m 15 -o /dev/null -w "local $p -> %{http_code}\n" "http://127.0.0.1:8899$p"
done
curl -sS -m 8 -o /dev/null -w "LAN / -> %{http_code}\n" "http://$LAN_IP:8899/" || true
[ -n "$TS_IP" ] && curl -sS -m 8 -o /dev/null -w "Tailscale / -> %{http_code}\n" "http://$TS_IP:8899/" || true

echo "== 5. MySQL 只读检查（不要改动 typecho 库）=="
cd "$PROJECT"
/usr/bin/python3 - <<'PY'
import db
print('database:', db.DB_NAME)
print('active_theme:', db.scalar("SELECT v FROM settings WHERE k='active_theme'"))
for t in ['users','categories','posts','comments','likes','follows','bookmarks','reposts','ai_authors','conversations','messages','notifications','themes','plugins','attachments']:
    print(t, db.scalar(f'SELECT COUNT(*) FROM {t}'))
print('ai_authors:', [(r['name'], r['model'], r['enabled']) for r in db.query('SELECT name,model,enabled FROM ai_authors ORDER BY id')])
print('databases:', [list(r.values())[0] for r in db.query('SHOW DATABASES')])
PY

echo "== 6. 今日热点快照与清理结果 =="
/usr/bin/python3 - <<'PY'
import json, pathlib
s=json.load(open('pulse/data/snapshot.json'))
print('snapshot date:', s.get('date'), 'generated_at:', s.get('generated_at'))
print('meta:', {k:s.get('meta',{}).get(k) for k in ('articles','hot_items','source_ok','source_total')})
st=json.load(open('pulse/data/status.json'))
print('refresh status:', st.get('state'), st.get('progress'), st.get('stage'))
for d in ('history','read_cache','content_cache'):
    p=pathlib.Path('pulse/data')/d
    print(d, sorted(x.name for x in p.iterdir())[:10] if p.is_dir() else 'missing')
PY
tail -4 pulse/logs/refresh.log 2>/dev/null || true

请按以下清单回报结论并附上原始输出：
- [ ] conghe.service 的 ExecStart 为绝对路径：/usr/bin/python3 /home/SSH/Doubao/chats/2026-12-25/new-chat/conghe/app.py
- [ ] conghe.service 为 active (running) 且 enabled
- [ ] conghe-pulse-refresh.timer 与 conghe-ai-writers.timer 均为 active 且 enabled
- [ ] today-pulse.service 与 today-pulse-refresh.timer 已停用（inactive）
- [ ] Linger=yes
- [ ] 127.0.0.1:8899 各页面返回 200（LAN / Tailscale 若可达也返回 200）
- [ ] MySQL 仅使用 conghe 库，typecho 未改动；active_theme=clean
- [ ] pulse/data/history 只保留当天一份；read_cache、content_cache 为空
```

---

## 二、从零部署（换目录 / 换机器时给 DSH 的模板）

把 `<PROJECT_DIR>`、`<MYSQL_ROOT_PASSWORD>` 换成实际值后整段粘贴。脚本会从 `config.json` 的 `db.database` 读取数据库名并强制校验为 `conghe`。

```text
任务：在 FNOS NAS 上从零部署「琮盉 CONGHE」（Python 3.11+ 标准库 + MySQL 8 + ffmpeg + 可选 Ollama）。全程远端执行，安装/修改命令使用绝对路径，完成后贴出原始输出与验收结果。

PROJECT=<PROJECT_DIR>
MYSQLPW='<MYSQL_ROOT_PASSWORD>'
mkdir -p "$PROJECT"
cd "$PROJECT"

# 1. 依赖检查（按实际系统补装；FNOS 常用 apt）
/usr/bin/python3 --version
ffmpeg -version | head -1 || true
which mysql || true

# 2. 写入 config.json（替换成真实数据库密码与随机 secret_key；不要提交到 Git）
#    结构：host/port/ollama_url/ollama_model/pulse_dir/secret_key
#    db: {host,port,user,password,database:"conghe",charset:"utf8mb4"}
#    可用 /usr/bin/python3 - <<'PY' 生成 secret_key: import secrets; print(secrets.token_urlsafe(48)) PY

# 3. 建库（存在则跳过）并校验库名，绝不触碰 typecho
/usr/bin/python3 - <<'PY'
import json, pymysql, sys
sys.path.insert(0, 'vendor')
cfg=json.load(open('config.json'))
d=cfg['db']; assert d['database']=='conghe'
c=pymysql.connect(host=d.get('host','127.0.0.1'),port=int(d.get('port',3306)),user=d['user'],password=d['password'],charset='utf8mb4')
with c.cursor() as cur:
    cur.execute("CREATE DATABASE IF NOT EXISTS `conghe` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
print('database ready:', d['database'])
PY

# 4. 初始化种子（8 用户、9 分类、26 帖、4 位内置 AI 作家、clean 主题）
/usr/bin/python3 - <<'PY'
import seed
print(seed.seed_all())
PY

# 5. 写入 systemd user 单元（conghe.service / conghe-pulse-refresh.* / conghe-ai-writers.*）
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/conghe.service <<'UNIT'
[Unit]
Description=Conghe (琮盉) - X-style multi-user community, blog, AI writers & Today Pulse
After=network-online.target mysql.service mariadb.service
Wants=network-online.target
[Service]
Type=simple
WorkingDirectory=<PROJECT_DIR>
ExecStart=/usr/bin/python3 <PROJECT_DIR>/app.py
Environment=PYTHONUNBUFFERED=1
Environment=PORT=8899
Environment=OLLAMA_URL=http://127.0.0.1:11434
Environment=OLLAMA_MODEL=qwen3:0.6b
Restart=always
RestartSec=3
[Install]
WantedBy=default.target
UNIT
cat > ~/.config/systemd/user/conghe-pulse-refresh.service <<'UNIT'
[Unit]
Description=Conghe Today Pulse refresh + daily cleanup
After=network-online.target
Wants=network-online.target
[Service]
Type=oneshot
WorkingDirectory=<PROJECT_DIR>/pulse
ExecStart=/usr/bin/python3 <PROJECT_DIR>/pulse/refresh.py --trigger timer --quiet
Environment=PYTHONUNBUFFERED=1
Environment=OLLAMA_URL=http://127.0.0.1:11434
Environment=OLLAMA_MODEL=qwen3:0.6b
TimeoutStartSec=900
UNIT
cat > ~/.config/systemd/user/conghe-pulse-refresh.timer <<'UNIT'
[Unit]
Description=Conghe Today Pulse schedule (06:30 / 12:30 / 18:30 Asia/Shanghai)
[Timer]
OnCalendar=*-*-* 06,12,18:30:00 Asia/Shanghai
Persistent=true
RandomizedDelaySec=45
Unit=conghe-pulse-refresh.service
[Install]
WantedBy=timers.target
UNIT
cat > ~/.config/systemd/user/conghe-ai-writers.service <<'UNIT'
[Unit]
Description=Conghe AI writers - generate due posts
After=network-online.target mysql.service mariadb.service
Wants=network-online.target
[Service]
Type=oneshot
WorkingDirectory=<PROJECT_DIR>
ExecStart=/usr/bin/python3 <PROJECT_DIR>/ai_writer.py --run-due --limit 4
Environment=PYTHONUNBUFFERED=1
Environment=OLLAMA_URL=http://127.0.0.1:11434
Environment=OLLAMA_MODEL=qwen3:0.6b
TimeoutStartSec=300
UNIT
cat > ~/.config/systemd/user/conghe-ai-writers.timer <<'UNIT'
[Unit]
Description=Conghe AI writers schedule (hourly check)
[Timer]
OnCalendar=hourly
Persistent=true
RandomizedDelaySec=120
Unit=conghe-ai-writers.service
[Install]
WantedBy=timers.target
UNIT

# 6. 启用 linger 与三个单元
loginctl enable-linger SSH
systemctl --user daemon-reload
systemctl --user enable --now conghe.service
systemctl --user enable --now conghe-pulse-refresh.timer conghe-ai-writers.timer
sleep 5
systemctl --user is-active conghe.service conghe-pulse-refresh.timer conghe-ai-writers.timer
curl -sS -o /dev/null -w 'GET / -> %{http_code}\n' http://127.0.0.1:8899/
```

> 首次登录后请立即修改演示账号密码；上传主题 ZIP 或插件 ZIP 前确认来源可信。
