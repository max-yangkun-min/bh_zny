# 盒子上的 PostgreSQL 部署

单实例容器 PG，给 blade-hub（及后续 ba/bo/bos）共用。SQLite 仍是默认，不配
`BLADE_HUB_DATABASE_URL` 就完全走原来的 sqlite 文件，本目录只在切 PG 时才需要。

## 起库

```bash
cd deploy/postgres
echo "POSTGRES_PASSWORD=$(openssl rand -hex 16)" > .env   # 生成强密码
docker compose -f docker-compose.pg.yml up -d
docker compose -f docker-compose.pg.yml ps                # 等 healthy
```

## 让 blade-hub 走 PG

给 blade-hub 进程/容器配一个环境变量即可（schema 由它启动时 `alembic upgrade head` 自动建）：

```bash
BLADE_HUB_DATABASE_URL=postgresql://blade:<上面的密码>@127.0.0.1:5432/blade
```

- 值支持 `postgresql://...`（应用侧自动补 `+asyncpg`，Alembic 迁移用 `psycopg` 同步驱动）。
- 配了它：auth + resources 都落这个 PG 库；SQLite 专属的「数据代号/降级/裸 sqlite3 legacy 迁移」整套跳过。
- 留空：一切照旧走 `data/auth.db` + `data/resources.db`，存量盒子零改动。

## 迁移怎么跑

- **应用自动**：blade-hub 启动（`init_db`）在非 sqlite 下自动 `alembic upgrade head`。
- **手动**（排查/预迁移）：
  ```bash
  BLADE_HUB_DATABASE_URL=postgresql://blade:<pw>@127.0.0.1:5432/blade \
    uv run alembic upgrade head
  ```

## 参数与扩容

- compose 里的 `shared_buffers/work_mem/max_connections` 是 **512MB 内存盒子**的保守值，按盒子实际内存上调。
- **摁住连接数**是 PG 在小盒子上的第一纪律（每连接≈一个进程）。后端进程数 ≈ uvicorn worker 数 × 应用 `pool_size`。
- 多服务（ba/bh/bos）共用这台 PG、连接数上去后，在应用与 PG 之间加一个 **PgBouncer**（~几 MB）做连接池汇聚。
- 需要横向分片时再谈 Citus / 分布式，当前单节点即可（YAGNI）。

## 数据安全

- 数据在命名卷 `blade_pg_data`，容器重启/升级不丢。**不要**把数据目录放进容器可写层。
- 备份：`docker exec blade-postgres pg_dump -U blade blade > backup.sql`。
