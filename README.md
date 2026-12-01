# 白籽烘房·香草失水率上线约束

基础设施 / 数据库 · PostgreSQL NOT VALID 分阶段约束验证 · 小型纯后端服务

白籽烘房 6 人称量组记录香草在低温干燥前后的重量。旧称存在少量反录和读数误差，班长要在仍接收新数据时给数据库加质量界限。历史记录需要逐条留痕更正，整个班次不能因一行坏数据停摆。质量岗接收分阶段验证和能否划入正式账簿的交接记录。

## 模块

1. 香草称重历史清册
2. 新入账约束试写
3. 历史修订与逐阶段验证
4. 质量岗上线交接

## 核心机制

真实 PostgreSQL 临时表添加 CHECK NOT VALID，试写检查新记录，再逐步修订并尝试 VALIDATE CONSTRAINT。Python 用精确整数重算失水界限及失败清单。

界限目录在真实 PostgreSQL 表上以 GiST 排他约束保证「同品种生效时段不重叠」，接受订单与发布界限共用咨询锁，保证每批托盘只按接受瞬间已发布的版本选界限。

模拟单张称重账簿；失水百分比条件按每千分整数处理。每项试验的数据库对象随会话结束清理，证据保留。

## 启动

```bash
cp .env.example .env
docker compose up --build -d --wait
docker compose exec -T backend python -m scripts.seed_demo
```

API 网关 `http://127.0.0.1:18276`。直接后端端口为 `19276`，数据库端口为 `17776`。
查看 `/health`、`/api/profile` 和 `/openapi.json`。各端口默认仅监听本地回环地址。

| 服务 | 职责 |
|---|---|
| gateway | NGINX API 反向代理 |
| backend | Python 3.11、FastAPI、Pydantic、SQLAlchemy |
| worker | SQL 持久队列、业务执行和运行证据 |
| db | PostgreSQL 16 / 输入、任务、证据和审计 |
| redis | Worker 心跳与依赖健康 |

## 演示权限

三个账户共用本地演示密码 `Xuzhe-lab-2026`。关闭 `SEED_DEMO` 后启动时跳过演示种子。
如需接入其他客户端，使用实际配置覆盖示例签名密钥及数据库口令。

| 账户 | 能力 |
|---|---|
| `viewer@demo.local` | 读取输入、任务和下载已完成证据 |
| `operator@demo.local` | 读取并提交输入和执行任务 |
| `admin@demo.local` | 以上权限及读取审计记录 |

## 失水界限目录与托盘试跑

烘房按托盘的**香草品种**和**称重时间**选失水界限。界限按品种的生效时段（半开区间
`[start_ms, end_ms)`，`end_ms` 为空表示长期有效）发布；同一品种在同一份目录内生效时段不得重叠。

- **发布界限**：`POST /api/limits`，请求体 `{"label","note","base_seq","segments":[…]}`。
  `base_seq` 省略时以最新已发布目录为底稿，补订后的整份目录按新序号冻结。
  一份补订可涉及多个品种；只要有一处重叠，整份补订都退回（HTTP 409，返回 `conflicts`），
  已发布目录保持不变并继续生效。数据库用 GiST 排他约束 `limit_segments_no_overlap` 兜底。
- **发布与试跑同时提交**：接受订单（`POST /api/batches`）与发布界限共用同一把咨询锁，
  订单总是在接受瞬间冻结当时已发布的目录序号（`pinned_limits_seq`），不会看到后来的版本。
- **托盘找不到界限**：试跑时只要一张托盘在所选目录中找不到品种与称重时间对应的界限，整批退回，
  任何一张都不采纳入账（运行失败、不产生证据、不产生交接单）；订单本身仍按接受时的目录保存，
  待补订后可以复核另出结果。
- **原单重跑**：`POST /api/runs/{id}/rerun` 沿用该单当初冻结的界限，不新增输入批次、不新增交接单。
- **按补订后界限复核**：`POST /api/runs/{id}/recheck` 以提交复核时的最新目录重算同一批托盘，
  另出结果并另记一份交接单（`basis=recheck`），原结果不变。原试跑因缺界限整批退回时也可复核。

托盘订单载荷（与旧的单表 CHECK 剧本共用 `POST /api/batches`，按字段自动区分）：

```json
{
  "label": "早班托盘",
  "data": {
    "trays": [
      {"code": "T-1", "cultivar": "紫苏", "weighed_at_ms": 5400000, "in_grams": 1000, "out_grams": 900},
      {"code": "T-2", "cultivar": "薄荷", "weighed_at_ms": 5400000, "in_grams": 1200, "out_grams": 800}
    ]
  }
}
```

## 业务交班剧本

1. 访问 `http://127.0.0.1:18276/health`，确认数据库与 worker 就绪。
2. POST `/api/auth/login` 取得操作员 JWT。随后的鉴权请求使用 `Authorization: Bearer <access_token>`。
3. GET `/api/limits` 查看已发布的界限目录；需要补订时 POST `/api/limits`。
4. POST `/api/batches` 保存这次交班快照：托盘订单冻结当前目录，旧式 CHECK 载荷沿用原剧本。
   请求示例如下（旧式单表 CHECK 样本）。
5. POST `/api/runs` 携带 `{"input_id":"<新批次 ID>"}` 创建后台执行。
6. GET `/api/runs/{id}` 直到状态为 `succeeded`。托盘订单返回每张托盘选中的界限与是否合规；
   旧式样本先记录 H-1、H-3 的历史越界，试写 N-1 和 N-2，再复核补正后约束已生效并导出上线记录。
7. 需要重跑原单用 `POST /api/runs/{id}/rerun`；补订后复核用 `POST /api/runs/{id}/recheck`。
8. GET `/api/runs/{id}/export` 下载 JSON。管理员可以从 `/api/audit` 查到创建、排队和完成记录。

```json
{
  "label": "交班验证",
  "data": {
    "minimum_loss_per_mille": 100,
    "maximum_loss_per_mille": 400,
    "history": [
      {
        "code": "H-1",
        "in_grams": 1000,
        "out_grams": 950
      },
      {
        "code": "H-2",
        "in_grams": 1200,
        "out_grams": 800
      },
      {
        "code": "H-3",
        "in_grams": 1000,
        "out_grams": 500
      }
    ],
    "arrivals": [
      {
        "code": "N-1",
        "in_grams": 1500,
        "out_grams": 1350
      },
      {
        "code": "N-2",
        "in_grams": 1000,
        "out_grams": 1001
      }
    ],
    "repairs": [
      {
        "code": "H-1",
        "in_grams": 1000,
        "out_grams": 900
      },
      {
        "code": "H-3",
        "in_grams": 1000,
        "out_grams": 600
      }
    ]
  }
}
```

## 目录与配置

- `backend/src/domain/` 包含业务规格、输入、样本和机制实现；`limits.py` 与 `trays.py` 实现界限目录选择与托盘规则。
- `backend/src/routes/`、`services/`、`repositories/` 对应接口、执行和存取；`limits.py` 对应界限发布与查询。
- `backend/src/models.py` 定义用户、批次、任务、运行证据、审计、界限目录（`limit_versions`/`limit_segments`）与交接单（`handoffs`）。
- `backend/src/constants.py` 和 OpenAPI 定义角色与运行状态。任务状态依次为 queued、running、succeeded 或 failed。
- `backend/tests/` 覆盖按品种与时间选界限、整份补订退回、接受时冻结版本、整批退回、重跑与复核。运行 `pytest backend/tests`（需可连接的 PostgreSQL）。- `.env.example` 包含回环端口、数据库驱动、Redis 地址、JWT 与 seed 配置。`DB_HOST`/`DB_SERVICE_PORT` 可覆盖数据库地址（默认 `db:5432`）。
- 开发时可以用 `docker compose up -d --build backend worker` 单独迭代 Python 服务。BI 或其他下游可读取导出的 JSON。
- 停止并清除本次演示数据使用 `docker compose down -v --remove-orphans`。

## 许可证

本批项目使用 MIT License，见 LICENSE。
