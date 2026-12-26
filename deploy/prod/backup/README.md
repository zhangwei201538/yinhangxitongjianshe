# 生产备份与隔离恢复演练

本目录提供主机侧完整恢复集：PostgreSQL custom dump、`uploads`、SSH 录像、合规归档与 Redis `/data`。脚本不保存口令、不修改应用 `.env`，也不在开发机执行生产动作。

## 组件

| 文件 | 作用 |
| --- | --- |
| `nightly_backup.py` | 从实际 rendered Compose 解析六宿主、worker、scheduler（以及显式兼容单体），停齐写入者；由 one-off helper 快照数据库和源表行数，归档全部卷，校验后原子发布 |
| `restore_drill.py` | 选择最新或 `--backup-id` 指定的已提交集合，在临时数据库和临时卷中恢复，核对行数、审计链、成员 SHA-256 与代表性文件读取，最后清理 |
| `container_restore.py` | 镜像内 snapshot/restore helper；凭据只经私有 env-file 和 `PGPASSWORD` 传递 |
| `backup_lib.py` | 无 Docker/数据库依赖的轮转、保留、联合摘要与状态合并函数 |
| `aether-*.service` / `aether-*.timer` | 每日备份与每周演练；timer 不使用 `Requires=`，启动 timer 不会隐式启动 oneshot |
| `install_backup_timer.sh` | 安装并启用 timer；不会立即执行备份或恢复，两个任务共用同一把主机锁 |

## 完整恢复集与一致性

- 写入者全部确认停止后才读取数据库或卷，`finally` 只恢复原先运行的容器。故障、部分输出或校验失败不会发布新集合，也不会推进 `last_success_at`。
- 数据库由专用 helper 写入受限 staging，执行 `pg_restore --list` 并记录 `source_table_counts.json`。卷由只读 `--volumes-from` helper 归档；snapshot/restore helper 仅因宿主 staging/临时卷写权限使用 one-off root，长期应用进程仍是非 root。
- `manifest.json` 使用 `schema_version=2`，包含数据库及四类卷的独立 SHA-256、联合 `payload_sha256`、源表行数，以及每个 tar 普通文件的相对路径和 SHA-256。数据库+uploads 的旧 `pair_sha256` 仍保留用于兼容。
- 所有文件 `fsync` 后写入 manifest，再以同文件系统 rename 发布到 `sets/<backup_id>/`。默认保留 14 份，当前集合和状态标记指向的最近成功集合不会被轮转删除。
- 恢复集默认明文且目录为 root-only；备份盘和异地副本应使用独立密钥加密。数据库口令不进入 argv、日志或状态标记。

## 状态标记

`<uploads-root>/backup_state.json` 的 `schema_version=1` 标记保持向后兼容：

- `last_success_at` 只在完整恢复集发布后推进；失败仅更新 `last_attempt_at`、`last_status=failed` 和脱敏错误。
- 新集合的 `files` 包含全部 payload 条目，`size_bytes` 和 `sha256` 对应联合恢复集；旧 `database`/`uploads` 字段仍可读取。旧集合缺少 `files` 时按旧 database+uploads 对解释，不能冒充 schema-2 全卷恢复证据。
- `last_restore` 独立于备份新鲜度；恢复演练只更新该字段，不改最近成功备份。

## 使用

```bash
# 纯只读计划：不调用 Docker、不创建目录、不写 marker
python3 deploy/prod/backup/nightly_backup.py --dry-run \
  --backup-root /var/backups/aether-ops --keep 14
python3 deploy/prod/backup/restore_drill.py --dry-run \
  --backup-root /var/backups/aether-ops

# 生产维护窗口内由运维显式执行
python3 deploy/prod/backup/nightly_backup.py \
  --backup-root /var/backups/aether-ops \
  --compose-file /opt/aether-ops/docker-compose.yml
python3 deploy/prod/backup/restore_drill.py \
  --backup-root /var/backups/aether-ops \
  --backup-id 20261224T030000Z
```

`BACKUP_API_CONTAINER` 默认 `aether-infra-ops`，只用于解析镜像、网络、挂载及私有数据库配置，不依赖 `aether-api`。可用 `BACKUP_UPLOADS_ROOT` 显式覆盖 marker 根目录。数据库角色需要 `CREATEDB` 供演练创建/删除唯一临时库。

Timer 的安装/启动不属于仓库测试动作。生产如需启用，先完成下方迁移与一次手工备份/隔离演练，再安装 timer。

## 既有容器层数据迁移

直接把空命名卷挂到重建后的容器会遮住旧可写层，必须先盘点再切换：

1. **盘点与冻结变更**：记录六个宿主、旧 API/worker/scheduler 的镜像、挂载和写路径；执行 `docker inspect` 确认 uploads、`/app/data/recordings/ssh`、`/app/data/compliance_archives` 与 Redis `/data` 当前落在容器层还是卷。登记文件数、字节数、相对路径冲突和负责人。
2. **先备份**：在低峰停齐所有写入者。为每个来源容器创建独立导出目录，使用 `docker cp` 或只读 one-off helper 导出原目录；数据库先执行 custom dump 并通过 `pg_restore --list`，不要先重建容器。
3. **按来源导出并校验**：每个导出文件保留来源容器、原绝对路径和 SHA-256 清单；在导出副本和源容器上分别复算。禁止以“文件存在”代替字节级一致性。
4. **处理重名**：相对路径相同且 SHA-256 相同只保留一份；同路径不同字节不得覆盖，保留各来源版本并交由业务所有者选择合并或改名。任何无法确认的文件都进入人工处置清单，不静默丢弃。
5. **切卷**：把确认后的内容导入对应命名卷并核对权限、相对路径、文件数和 SHA-256，再创建使用新卷的容器。随后验证六宿主交叉读写、容器 force-recreate 后哈希不变，以及 Redis 重启后的排队任务恢复。
6. **回滚与退役**：保留原容器层导出和旧容器直到完整恢复演练通过。旧目录只读封存，确认回滚窗口结束后才按变更流程清理。

## 恢复演练证据

演练只把选定备份集只读挂载到 one-off helper，创建 `aether_restore_verify_<stamp>_<random>` 临时数据库和每类独立临时卷：

1. `pg_restore` 直接消费选定 `database.dump`，不重新 dump 当前库；逐表行数必须与该集合 manifest 一致。
2. 恢复库审计哈希链必须通过。
3. 每类卷恢复后，所有普通文件相对路径与 SHA-256 必须与成员清单一致；打开代表性文件执行下载式读取。
4. `finally` 删除本次临时数据库和临时卷。清理失败同样判失败并写 `last_restore.result=failed`。

SQLite 并发结果不能替代 PostgreSQL 证据；真实 CI/生产验收必须保留 rendered Compose、备份日志、恢复结果与临时资源清理记录。

## 失败处置

- 先确认原先运行的写入者已恢复，再查 `last_status/last_error` 和 staging；不得手工修改 marker 伪造成功。
- 备份失败时旧成功集合和 `last_success_at` 保持不变，未完成 `.inprogress-*` 不进入轮转。
- 恢复失败时检查是否遗留 `aether_restore_verify_*` 数据库或 `aether_restore_*` 卷，核对 `CREATEDB`、临时资源权限、行数、审计链和文件哈希。
- 生产恢复必须先停写，并恢复同一集合的数据库与全部卷；不能用“当前库还能 dump”代替恢复证据。
