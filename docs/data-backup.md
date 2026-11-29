# 离线业务数据归档与恢复

新增标准库工具 `scripts.data_backup`。适用于已停止所有写入进程的本地业务数据目录，或由操作员从停止状态的 Docker 数据卷导出的目录。不自动停止容器、不直接挂载 Docker 卷、不覆盖现有归档或恢复目录。

```bash
# 确认已停止所有数据写入，包括 SQLite/素材写入进程
python3 -m scripts.posterctl stop
# 从已导出的数据目录生成归档；归档必须位于数据目录外
python3 -m scripts.data_backup backup ./exported-data ./poster-backup.tar.gz --stopped
# 恢复到不存在的新目录，不修改原始数据
python3 -m scripts.data_backup restore ./poster-backup.tar.gz ./recovered-data
```

输出归档 SHA-256、条目数量及原始字节总数；迁移时通过独立可信渠道获取原始 SHA-256，恢复命令增加 `--sha256 <原始摘要>`，不一致时拒绝创建恢复目录。未传入该参数时只计算摘要，不代表来源已核验。归档包含目录内业务文件，包括 SQLite WAL/SHM（如存在）、海报素材及本地记录；不包含目录外配置、GPU/OCR 模型缓存或自定义外部数据路径。归档未加密，可能包含敏感业务数据，勿上传到 Git。恢复拒绝路径穿越、链接、特殊文件、重复条目及超过 100000 条目或 20 GiB 的归档，失败清理本次创建的目录。文件与目录以当前用户的私有权限恢复，不保留原 UID/GID。备份需要可信、静止的本地文件系统，`--stopped` 是操作员确认，不是自动检测。

恢复后仍须核对 SQLite 完整性、应用版本及素材引用，再由操作员将数据导入新卷并设置 UID 10001 的访问权限。此工具不负责在线一致性快照、增量备份、自动卷迁移或覆盖现有生产数据。

离线测试：`uv run --locked python -m pytest -q tests/test_data_backup.py`。

## Compose 数据卷自动导出

```bash
python3 -m scripts.posterctl stop
python3 -m scripts.volume_backup ./poster-backup.tar.gz --stopped
```

固定使用本仓库的 poster-agent Compose 项目，要求已存在且处于 exited 状态的 poster 容器、标准 poster-agent_poster-data 命名卷和没有其他运行中的卷使用者。通过 docker cp 导出到私有临时目录，再复用离线归档与 SHA-256 逻辑。导出前后检查容器状态；不自动停止服务、不覆盖已有归档、不删除卷。仅适用于可信 Linux 本机 Docker；操作期间禁止并发启动容器或外部数据写入，状态检查并不是跨进程锁。需要足够的临时磁盘空间。实际 Docker 卷导出仍需集成验证；本轮只增加模拟 Docker 测试，恢复到新卷仍由操作员负责。

### Docker 备份集成测试

新增 [Volume backup smoke](../.github/workflows/volume-backup-smoke.yml) 工作流，在独立 GitHub-hosted Linux runner 使用合成文件和真实 SQLite 测试库，验证运行中容器拒绝备份、停机命名卷导出、摘要校验、恢复至新目录、SQLite 完整性及数据查询、原应用重启后原始数据仍存在。只使用 default 镜像，不需要 GPU、不下载 OCR 模型。工作流仅在明确 Ready for review、ci:backup 标签或手动触发时运行；清理卷仅用于一次性 CI 环境。通过之前不宣称实际卷导出已验证，且该检查不包含恢复到新 Docker 命名卷。


## 恢复到全新 Docker 数据卷

先在目标 Linux 主机使用本项目 Compose 构建本地应用镜像（`docker compose build poster`）。从可信渠道获取备份摘要，然后执行：

```bash
python3 -m scripts.volume_restore ./poster-backup.tar.gz poster-recovery-migration \
    --sha256 "$EXPECTED_SHA256"
```

只允许 `poster-recovery-` 前缀且尚不存在的卷；拒绝现有卷与原业务卷。先复用归档恢复及摘要检查，再创建带本次操作标识的独立卷，通过禁止网络、禁止拉取镜像的临时容器导入。恢复目录只读挂载，卷内容必须为空；业务文件归属 UID/GID 10001，文件权限 0600、目录权限 0700。要求可信本机 Docker 和本地 `poster-agent-poster` 镜像。操作期间禁止其他进程挂载或写入该卷，不支持远程 Docker 守护进程。失败时保留可能部分写入的新卷供检查，不自动删除或重试。不会启动服务、切换 Compose 挂载、覆盖现有卷或证明业务恢复成功。切换前需人工确认 SQLite、业务记录及版本兼容性。

集成测试额外验证新卷内合成数据可由 UID 10001 读取、重复恢复被拒绝，并确认原始应用数据仍存在；待新工作流实际运行通过后才能宣称新卷恢复经过真实 Docker 验证。


## 统一运维入口

```bash
python3 -m scripts.posterctl stop
python3 -m scripts.posterctl backup ./poster-backup.tar.gz --stopped
python3 -m scripts.posterctl restore ./poster-backup.tar.gz poster-recovery-migration --sha256 "$EXPECTED_SHA256"
```

这两个命令直接复用已有的数据卷备份和恢复模块，不重复实现归档逻辑。恢复只进入新卷，不自动切换服务、不覆盖原卷；仍需完成迁移验证后再由操作员切换。原独立命令继续可用。


## 恢复卷应用启动预检

```bash
python3 -m scripts.recovery_smoke poster-recovery-migration
```

要求恢复卷带有恢复工具创建的操作标识、没有容器挂载，且本机已构建 poster-agent-poster 镜像。将恢复卷只读挂载到临时容器，复制数据到容器自身的 /app/data 后以 UID 10001 启动真实应用，检查 /health 和首页；网络禁用、不发布端口、不拉取镜像、不发起模型请求。退出后临时容器删除，原恢复卷及现有业务卷均不修改。需要足够容器可写层磁盘空间；恢复卷检查期间不得并发挂载或写入。仅证明恢复数据可复制且应用基本启动，不能替代实际业务记录、素材引用、数据库和模型功能的验证。未自动切换业务卷，生产迁移仍需人工确认。新增 Docker CI 步骤待执行确认。


## CPU 恢复应用切换与回滚

先检查恢复卷数据库、业务记录与隔离启动，再显式停止原项目并启动独立恢复项目：

```bash
python3 -m scripts.recovery_smoke poster-recovery-migration
python3 -m scripts.posterctl stop
python3 -m scripts.recovery_cutover start poster-recovery-migration --confirm
```

恢复项目固定为 poster-agent-recovery，仅启动本机已构建的 poster-agent-poster 应用镜像，使用原端口 8000 的 loopback 监听，不继承原 Compose 的模型、凭据或 OCR 缓存配置。恢复卷须存在且带操作标识，原应用必须已停止，拒绝其他容器挂载与不同恢复卷切换。恢复应用会写入新卷；此流程不是完整生产迁移。不得并发执行运维命令或启动原应用，不支持远程 Docker。

回滚：

```bash
python3 -m scripts.recovery_cutover stop poster-recovery-migration --confirm
python3 -m scripts.posterctl start
```

回滚不会合并恢复期间的新数据，也不会删除新旧数据卷。原项目的 posterctl backup 仍只支持原业务卷；恢复项目可使用下文显式卷备份命令，正式接管及模型服务迁移尚未实现。若启动失败，检查恢复项目容器状态，必要时先停止恢复项目，再启动原项目；不要在未确认停止前启动两套应用。集成测试将检查真实恢复项目启动、数据读取、恢复卷独立写入、停止及原项目重启；待实际执行通过后才宣称切换验证成功。


## 恢复项目再次备份

切换后新产生的数据仍保存在恢复卷。回滚前或计划迁移时，停止恢复应用并显式选择该卷：

```bash
python3 -m scripts.recovery_cutover stop poster-recovery-migration --confirm
python3 -m scripts.volume_backup ./recovery-backup.tar.gz --stopped \
    --recovery-volume poster-recovery-migration
```

工具验证恢复卷的名称、操作标识、恢复项目容器及实际挂载，拒绝活动写入容器，复制前后复查停止状态。默认备份命令仍仅面向原项目；不会自动选择卷或合并两套业务数据。归档可使用已有摘要校验、SQLite 检查与新卷恢复流程；要求可信本机 Docker、串行运维和全部写入停止，不提供跨进程锁。新增真实 CI 步骤覆盖切换后的新增文件再次归档与恢复，待执行确认。
