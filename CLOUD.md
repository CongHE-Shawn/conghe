# 琮盉云端备份与服务器地址

本仓库是琮盉服务端（`/vol1/1000/conghe/server`）的云端备份，同时提供客户端自动发现服务器地址的文件：

- 服务器地址发现文件：`server-address.json`
- Raw 地址：`https://api.github.com/repos/CongHE-Shawn/conghe/contents/server-address.json?ref=main`
- 当前默认连接方式：NAS 公网 IPv6 直连 `http://[IPv6]:8899`（不再使用 Tailscale）
- 安卓客户端：`releases/files/Conghe-v2.1.apk`
- 电脑客户端：`releases/files/CongheDesktop.jar`、`releases/files/CongheDesktop-v1.1.0-windows.zip`

NAS 上的 `deploy/conghe-ipv6-watch.py` 会在 IPv6 地址变化时自动更新本仓库的 `server-address.json`（通过 GitHub Contents API），客户端连不上默认地址时会自动读取该文件并切换到最新地址。

> 注意：`config.json`、`deploy/ddns.json`、`uploads/`、`logs/`、`backups/`、`.state/` 等敏感或本机文件已通过 `.gitignore` 排除，不会上传到仓库。
