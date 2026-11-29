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
