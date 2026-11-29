# SQLite 恢复完整性检查

恢复业务数据后，在启动应用前执行独立检查。不需要 GPU、Docker 或第三方 Python 包。

```bash
python3 -m scripts.sqlite_verify --stopped ./recovered-data/executions.sqlite3
```

按实际恢复目录和应用配置显式传入全部预期数据库路径，可一次检查多个文件。不存在的数据库、空文件、非 SQLite 文件和符号链接均返回失败；不会自动创建数据库。工具将每个数据库及存在的 WAL/rollback journal 复制到独立临时目录，不复制可重建的 SHM，允许 SQLite 在副本上恢复后执行 `PRAGMA integrity_check(1)`。每个数据库及其日志合计上限 20 GiB，一次最多 64 个数据库，临时目录需要足够磁盘空间。所有写入进程必须已经停止，`--stopped` 是人工确认而非进程检测。检查结束清理副本，不修改恢复目录中的原始数据库或 WAL。

JSON 中的 SQLITE_INTEGRITY_OK 表示指定文件的 SQLite 结构检查通过，不证明备份包含全部应有记录、业务引用完整、日志完整性或应用版本兼容。SQLite 可能忽略不完整 WAL 尾部，仍需要核对业务记录、素材和版本；application_recovery_verified 始终为 false。失败返回非零退出码，不启动服务。

测试：`uv run --locked python -m pytest -q tests/test_sqlite_verify.py`。
