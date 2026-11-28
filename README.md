# Zen-WebDAV-For-MusicFree

Zen-WebDAV-For-MusicFree 是为 MusicFree 提供 WebDAV 备份合并的独立自托管服务。把同一个地址填入各设备的 WebDAV 设置，手动上传后，服务将新歌单和新曲目加入统一备份。网页可查看曲库、新建或改名歌单，以及在选中歌单中添加、编辑和删除曲目。

| 入口 | 用途 |
| --- | --- |
| `/` | 管理页，使用管理账号 |
| `/dav/` | 客户端 WebDAV 基址，使用单独的 WebDAV 账号 |
| `/health` | 服务存活检查 |

管理页和 WebDAV 使用同一个导入入口，接受包含顶层 `musicSheets` 的旧备份，以及标记为 `musicfree-backup`、歌单位于 `sections.musicSheets` 的 v2 备份。服务保留上传原件，合并歌单和曲目。「下载备份」仍以顶层 `musicSheets` 导出统一结果，安卓新版的实际恢复行为需用真机核对。每个歌单用来源平台和曲目 ID 的组合去重，同名歌曲仍可来自不同来源，数字 ID 和内容相同的字符串 ID 视为同一条。

## 使用

1. 在各设备上传现有歌单，特别是桌面端本地还有更新时。
2. 在网页核对统一结果。添加歌曲需要填写插件所用的来源平台名和曲目 ID。
3. 移动端选「合并同名歌单」恢复。该模式会保留本地已有曲目和同名副本，也可能按本地规则重排。网页删除和歌曲编辑会立即写入云端结果。若手机已经保存旧记录，需在手机上手动清理后再恢复。
4. 桌面端从统一备份更新现有曲库时，先上传并核对本地改动，然后选「覆盖」。覆盖模式会清除之前的普通歌单并重新建立。

网页删除只影响当前歌单，旧设备再次上传时会跳过该曲目。网页重新添加同一曲目可以解除删除标记。歌单改名后，旧名称会保留作为服务端识别依据。插件由各设备各自管理。

### 歌名清洗

在管理页打开「歌名清洗」，可对照原歌名、建议和处理依据。算法优先提取书名号内的歌名，有多组时优先选与「主题曲」「片尾曲」等提示词直接相邻的一组。其余建议包括整理空白、移除文件扩展名和常见音质标签，以及与歌手字段完全匹配的前缀。可调整建议名，逐条通过，或一次通过勾选项。「勾选全部匹配项」会勾选当前搜索匹配的所有页。批量操作完成后会生成一个可回滚的备份版本。

## Docker 部署

需要 Docker 和 Docker Compose。将 `.env.example` 复制成 `.env`，分别填写管理与 WebDAV 的账号、密码，再运行：

```sh
docker compose up -d --build
```

默认管理页在 `http://127.0.0.1:18443/`。对外访问请先配置可信 HTTPS。可以保留回环绑定并使用反向代理，也可以挂载证书目录 `tls/`，在 `.env` 中填写容器内的 `TLS_CERT`、`TLS_KEY` 路径，然后配置 `BIND_ADDRESS` 和 `HOST_PORT` 直接提供 HTTPS。若管理页地址是 `https://music.example.com/`，MusicFree 中填写的 WebDAV 地址就是 `https://music.example.com/dav/`。

使用 Let's Encrypt 公网 IP 证书时，先配置一个可通过该 IP 的 HTTP 80 端口访问的 ACME webroot。把其宿主机路径设为 `ACME_WEBROOT`。用 Certbot 生成证书，将证书与续期配置存到 `tls/letsencrypt/`，验签后用 `docker compose -f compose.yaml -f compose.ip-tls.yaml up -d --build` 启动服务和续期容器。ACME webroot 在签发与续期容器内均挂载为 `/challenge`。服务会载入续期后的证书。

## 历史和迁移

通过 `docker compose exec musicfree python storage.py <操作>` 执行管理命令。

| 操作 | 用途 |
| --- | --- |
| `history` | 查看发布版本、最近上传及合并冲突 |
| `verify` | 核对 SQLite 完整性、SHA-256 和发布内容 |
| `export <版本号> --output /data/backup.json` | 导出某个发布版本 |
| `raw <SHA-256> --output /data/original.json` | 导出上传原件 |
| `rollback <版本号>` | 发布指定旧快照，并暂停上传及网页修改 |
| `resume` | 核对回滚结果和旧设备数据后恢复写入 |
| `prune <保留版本数>` | 手动删除较旧发布版本和不再被引用的原件 |

SQLite 在 `data/`。迁移时先停止服务，然后复制该目录和部署配置，启动后运行 `verify`。默认不自动清理历史。

## 许可证

[MIT](LICENSE)。本项目独立实现服务端的 WebDAV 兼容与备份合并，不包含 MusicFree 客户端或插件代码。
