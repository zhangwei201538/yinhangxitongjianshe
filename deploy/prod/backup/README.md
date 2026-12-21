# 生产定时备份与恢复演练（D-50）

本目录只负责主机侧的**成对备份**（PostgreSQL 自定义格式 + 完整 `uploads` 卷）与**每周恢复演练**。它不保存数据库口令，不修改应用 `.env`，也不在仓库开发机执行生产动作。

## 文件

| 文件 | 作用 |
| --- | --- |
| `nightly_backup.sh` / `nightly_backup.py` | 停写 → `pg_dump --format=custom` + uploads `tar` → 校验/哈希 → 原子提交备份集 → 轮转 → 恢复原写入进程 → 合并状态标记 |
| `weekly_restore_drill.sh` / `restore_drill.py` | 校验最新完整备份集，在 `aether-api` 容器内创建唯一临时库，调用 `backend/scripts/backup_db.py --verify --verify-url`，校验行数与审计链后清理临时库/dump，更新 `last_restore` |
| `backup_lib.py` | 无 Docker/数据库依赖的纯函数：轮转、stale staging 清理计划、标记解析、保留策略、状态合并、UTC/hash 工具 |
| `aether-backup.service` / `aether-backup.timer` | 每日夜间备份（`OnCalendar=daily`、`Persistent=true`、`OnFailure`） |
| `aether-restore-drill.service` / `aether-restore-drill.timer` | 每周恢复演练（`OnCalendar=weekly`） |
| `aether-backup-failure@.service` | 备份/演练失败时由 `OnFailure` 触发，通过 `logger` 写 err 级日志，可在 journal 中一并查看 |
| `install_backup_timer.sh` | 安装运行时、单元和环境模板，重载 systemd 并启用两个 timer；只安装，不立即运行备份 |

## 安全边界与成对一致性

- 夜间脚本先逐个检查 `aether-api`、`aether-celery-worker`、`aether-scheduler` 的状态，只停止原先在运行的容器；全部确认 `State.Running=false` 后才开始 dump/tar。`finally` 和 `SIGTERM`/`SIGINT` 处理会恢复原先运行的容器。只有原先运行的容器才会被再次启动。
- 数据库通过 `docker exec aether-db sh -eu -c ...` 在容器内执行 `pg_dump --format=custom --no-owner --no-privileges`。`PGPASSWORD` 从数据库容器自带的 `POSTGRES_PASSWORD` 环境读取，密码不出现在主机 argv、日志或状态标记中。dump stdout 直接写入权限受限的 staging 文件。
- uploads 通过同一应用镜像的只读辅助容器 `docker run --rm --volumes-from aether-api:ro --workdir /app/data/uploads --entrypoint tar IMAGE --create --file=- --numeric-owner -- .` 归档。整个卷（含 `packages/`、`architecture/`、已有状态标记等）保留原目录结构和权限，不原地改文件名。该归档与数据库导出都发生在同一停写窗口内。
- 两个文件写完并 `fsync` 后校验：dump 有 `PGDMP` 头并通过 `pg_restore --list`，tar 可由主机 Python `tarfile` 顺序读取；再计算各自 SHA-256 和成对摘要。三个文件放入 `.inprogress-*` staging，最后同一文件系统内 `rename` 到 `sets/<backup_id>/`，避免未完成文件被当作已提交备份。
- 成功或失败后都尝试把状态原子写入 uploads 根（`0644`，供应用容器 uid 10001 读取）。失败时保留上一次成功的 `last_success_at`、大小/校验和及最近演练结果，只更新 `last_attempt_at` / `last_status=failed` / `last_error`。`SIGKILL`、主机掉电无法运行清理：备份集仍在 staging，写入进程可能保持停止；按失败处置手动检查并 `docker start` 原运行容器。
- 备份集默认明文，包含数据库业务数据和上传内容，根目录为 root-only；建议对备份盘启用 LUKS/主机磁盘加密，异地副本使用独立密钥的加密对象存储（如 `age`/受管 KMS），并在恢复演练中验证解密。加密密钥不放在备份同盘或 uploads 卷；`.env`/数据库口令另行加密保管，不纳入公开备份。

## 状态标记契约（D-51 读取）

文件：`<uploads-root>/backup_state.json`，`schema_version=1`。

```json
{
  "schema_version": 1,
  "last_success_at": "2026-12-21T03:00:00Z",
  "last_attempt_at": "2026-12-21T02:59:52Z",
  "last_status": "success",
  "size_bytes": 123456,
  "sha256": "<64 lowercase hex>",
  "backup_id": "20261221T025952Z",
  "database": {"file": "database.dump", "size_bytes": 4567, "sha256": "..."},
  "uploads": {"file": "uploads.tar", "size_bytes": 118889, "sha256": "..."},
  "last_restore": {"result": "not_run", "checked_at": "2026-12-21T03:00:00Z", "reason": "尚未执行恢复演练"},
  "last_error": null,
  "updated_at": "2026-12-21T03:00:00Z"
}
```

- `last_success_at` 只在成对备份已提交后更新，格式为 UTC ISO 带 `Z`；D-51 仅基于该字段判断 >25h。首次失败时该字段为 `null`，不会伪造成功时间。
- `size_bytes` 是 `database.dump` + `uploads.tar` 字节总数。顶层 `sha256` = `SHA256("<database.sha256>\n<uploads.sha256>\n")`（ASCII/UTF-8），同时绑定两份文件；`database` / `uploads` 保留各自大小、校验和及文件元数据。
- `last_restore.result` 为 `ok` / `failed` / `not_run`（解析器也接受 `skipped`）；`checked_at` 为 UTC 带 `Z`；`reason` 脱敏。最近一次恢复演练结果由夜间备份原样保留，演练只替换 `last_restore`，不改备份新鲜度字段。
- 复用函数位于 [backup_lib.py](backup_lib.py)：`parse_backup_state(raw)` 严格校验并返回 dict（坏文件抛 `BackupStateError`）；`load_backup_state(path)` 缺失/损坏/不可读返回 `None`；`merge_backup_record`、`merge_restore_result` 为纯合并函数。

## 用法

无副作用的 dry-run（不创建目录、不获取锁、不调用 Docker、不写 marker）：

```bash
python3 deploy/prod/backup/nightly_backup.py --dry-run \
  --backup-root /var/backups/aether-ops --keep 14 \
  [--uploads-root /var/lib/docker/volumes/<volume>/_data]
python3 deploy/prod/backup/restore_drill.py --dry-run \
  --backup-root /var/backups/aether-ops [--uploads-root <uploads-root>]
# shell wrappers 原样转发参数：
bash deploy/prod/backup/nightly_backup.sh --dry-run
bash deploy/prod/backup/weekly_restore_drill.sh --dry-run
```

生产主机安装（需要 root；本次仓库任务不执行此步）：

```bash
sudo bash deploy/prod/backup/install_backup_timer.sh
# 预览：bash .../install_backup_timer.sh --dry-run
# 只安装不启用：sudo bash .../install_backup_timer.sh --no-enable
# 手工触发一次：systemctl start aether-backup.service
# 每周演练：systemctl start aether-restore-drill.service
```

安装位置：运行时在 `/usr/local/lib/aether-backup`，单元在 `/etc/systemd/system`，可选配置在 `/etc/aether/backup.env`（首次安装时仅在不存在时生成，`0600`，不含口令）。可用环境覆盖：`BACKUP_ROOT`（默认 `/var/backups/aether-ops`）、`BACKUP_KEEP`（默认且必须 ≥1 的整数，默认 14）、`BACKUP_STAGING_MAX_AGE_SECONDS`（默认 86400）、可选 `BACKUP_UPLOADS_ROOT`（默认由 `docker inspect aether-api` 的 `/app/data/uploads` 挂载源解析）、`BACKUP_DB_CONTAINER`、`BACKUP_API_CONTAINER`、`BACKUP_DOCKER`、`BACKUP_RESTORE_TIMEOUT_SECONDS`。`BACKUP_PYTHON` 可指定主机 Python 解释器（夜间脚本仅用标准库；容器内演练使用镜像自带依赖）。

## 轮转、清理与保留策略

- 提交目录为 `<BACKUP_ROOT>/sets/YYYYMMDDTHHMMSSZ/`。`plan_rotation(existing_ids, keep, protected_ids=...)` 仅接受规范时间戳；按目录名 UTC 时间倒序，保留最新 `keep` 份，旧于保留窗口的完整集合进入 `delete`。非规范目录（如手写/未知文件）永不被清理；当前新集合和状态标记中最近成功集合受保护。
- `plan_staging_cleanup(entries, now, max_age_seconds)` 只挑选直接位于 `BACKUP_ROOT` 下、名称以 `.inprogress-` 开头、不是符号链接且 mtime 严格早于 `now - max_age` 的目录；每次新备份开头按实际目录执行清理，默认 24 小时。失败/中断遗留的 staging 不影响正式集合轮转。
- 真实删除前再次检查规范 ID、目录非符号链接、父目录等于 `sets/` 的解析路径；删除失败只记 warning，不把已提交的当前备份标为失败。
- 备份根目录与 `sets/` 权限为 `0700`（进程 `umask 077`），独立于 `/opt/aether-ops`，避免部署切换源码时误删。实际异地复制/加密由主机运维或外部存储策略承担，仓库脚本不会把明文备份发到网络。

## 每周恢复演练

1. 主机脚本先核对最新已提交集合的 `manifest.json`、两文件大小、各自 SHA-256 和成对摘要；最新集合缺失/不完整/校验和不符则本次演练失败。
2. 在已运行的 `aether-api` 容器内执行内嵌脚本：从容器 `OPS_DATABASE_URL` 读取连接信息，仅把密码放进子进程环境 `PGPASSWORD`；用 `CREATE DATABASE "aether_restore_verify_<stamp>_<随机>"` 建唯一临时库。
3. 通过 `python -m backend.scripts.backup_db --source-url <去密 URL> --output /tmp/... --verify --verify-url <去密临时库 URL> --force` 调用既有模块。它执行一次新的 custom-format `pg_dump`、`pg_restore --clean --if-exists --exit-on-error` 到该临时库，比较全部表行数并验证恢复库审计哈希链。即演练验证的是**当前备份链路的可恢复性**；最新夜间集合另由步骤 1 做完整性与摘要校验。
4. `finally` 中只对本次成功创建的临时库执行 `DROP DATABASE ... WITH (FORCE)`，并删除生成的临时 dump；清理失败也判 `failed`。结果脱敏后 atomic merge 到 `last_restore`，不更新 `last_success_at`。
5. 依赖容器数据库角色具备 `CREATEDB`（Compose 初始 `POSTGRES_USER` 为超级用户）；自定义受限角色需单独授予建/删临时库权限，不能跳过校验。演练期间会产生一次在线 dump 的数据库读取负载，建议放在低峰窗口。

## 失败处置

1. `systemctl status aether-backup.service`、`journalctl -u aether-backup.service -u aether-backup-failure@aether-backup.service.service --since today` 看脱敏错误；`OnFailure` 的 `logger` 行也进入 journal。每周演练对应 `aether-restore-drill.service`。
2. 若备份失败：先确认 `docker ps -a` 中原本运行的 `aether-api`、`aether-celery-worker`、`aether-scheduler` 已运行；未恢复时核对容器状态后 `docker start <name>`，再看应用健康检查。查看 `backup_state.json` 的 `last_status`/`last_error`，保持旧 `last_success_at` 未被推进。
3. 检查磁盘、Docker、`pg_restore --list`、tar 卷权限和锁（`/var/backups/aether-ops/.backup.lock`）；不要手工改 `backup_state.json` 伪装成功。清理超过 24h 的 `.inprogress-*` 前确认无脚本运行（可用 `flock` 状态与进程列表）。
4. 恢复演练失败：确认无遗留 `aether_restore_verify_*` 临时库与 `/tmp/aether_restore_drill_*.dump`，检查数据库可达、角色 `CREATEDB`、行数/审计链错误；修复后手工 `systemctl start aether-restore-drill.service`，成功前 `last_restore.result` 保持 `failed`。
5. 只有确认最新正式集合可用且演练通过后才执行生产恢复；恢复生产时遵守 `docs/OPERATIONS.md` §6.3：先停写、先恢复同一集合的 uploads 卷，再恢复同集合数据库，最后验证下载/架构图/审计。
