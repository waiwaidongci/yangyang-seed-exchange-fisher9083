# 社区种子交换会纸签物料验收

梅堤社区居民种子交换会的四人入口验收台的纯后端工作流。验收员记录外层纸签、纸袋印刷与封口情况，复盘哪些字段能区分包装放行与返写纸签。过去每个摊位都测全套，背景较深的纸签容易被误判，跨摊复用的字段也缺少对照。向入口验收台发布经留出摊位检验的字段、判别方向和按现场工具工位预算安排的测量卡。

## 本机启动

```bash
cp .env.example .env
python3 -c 'import pathlib,secrets; p=pathlib.Path(".env"); s=p.read_text(); p.write_text(s.replace("replace-with-a-random-string-of-32-or-more-characters",secrets.token_hex(32))); p.chmod(0o600)'
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18302/healthz
curl --fail http://127.0.0.1:18302/api/workflow
```

直接访问 API 使用端口 19302，通过网关使用 18302，PostgreSQL 映射至 17802。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `meidi-exchange-paper-labels-a17.json` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-seed-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/exchange-packaging-checks` 定位 `meidi-exchange-paper-labels-a17.json`。自有批次通过 `POST /api/exchange-packaging-checks` 以名称和 JSON 行导入。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。该结果的 `handoff.review_ids` 列出待复核项。
5. 审核员检查 Fisher 单变量判别评分 指标 `holdout_balanced_accuracy`。门槛为 ≥ 0.75，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18302/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-seed-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 容量约束交接

审批通过后，`GET /api/runs/{id}/release/label-checklist?capacity=5` 生成本班次计划。
容量接受 0–500 的整数。容量为 0 时交接项为空，同时保留本批的需求摘要。下游可用返回的输入 SHA-256 定位源批次。
计划只在整张卡集于每个原留出摊位都把平衡准确率带到原门槛 ≥ 0.75 时才出卡；只在一处合并计算达标不算数。

## 领卡后的更正与放行

领出测量卡后晚到的更正会改写历史验收结论。`GET /api/runs/{id}/labels` 读取当前状态，其余动作都以追加事件的方式记录确认先后：

| 动作 | 路由 | 说明 |
|---|---|---|
| 更正 | `POST /api/runs/{id}/labels/corrections` | `observation_id`、`verdict`；同一测项以最后确认的更正为准 |
| 领卡 | `POST /api/runs/{id}/labels/checkout` | `capacity`；整张卡集一次性领出，工具块照扣，同一工具不重备 |
| 放行 | `POST /api/runs/{id}/labels/releases` | `observation_ids`；纸签过整套卡才放行，未过卡或被停用的界线拒收 |
| 审批新卡 | `POST /api/runs/{id}/labels/approval` | 新卡按最新更正重验，获批才启用 |
| 交人工 | `POST /api/runs/{id}/labels/handoff` | 余下工具时间凑不出达标卡时转人工 |

- **不重划分摊位**：更正只在原训练摊位上重算界线，留出摊位保持首次运行时的切分。
- **整套卡放行**：一张纸签要通过卡集中每一张卡，且卡集须在每个原留出摊位都把平衡准确率带到门槛。
- **按确认先后**：更正、领卡与放行并发时按确认时间排序重放，先确认的放行保留原判。
- **旧界线停用**：更正使已领卡集不再达标时，未放行的纸签停用旧界线；已放行的保留原判。
- **工具时间照扣**：已用工具块不退还，同一工具只准备一次，读数按测项复用，再领新卡只计新增工具。
- **界线可回读**：每次放行都记录当时的卡集、方向与名义界线，`retained[].boundary` 与当前 `boundaries` 均可回读。
- **整改路径**：状态为 `pending_approval` 时，审核员审批后才启用新卡；若 `manual`，则移交人工。

数据只记录普通交换会的纸签、封口和纸袋物料历史验收动作。留出摊位不参与 Fisher 排名和阈值。每项 Fisher 分数为类别间加权平方和除以类别内平方和，类内方差为零且组均值不同单独标记为训练集完全分离，输出空分数。组中心的中点只提供纸签复测名义界线。领先字段的判别方向、名义界线和字段排序均由训练摊位确定，再检查完全留出的摊位平衡准确率和 AUC。

容量单位是一次工具准备时间块。两张需要同一把划线尺的测量卡可以共用一次工具准备，入选卡也不得多于本班可办理的容量。组合从通过摊位检验的候选字段里，以留出平衡准确率超出 0.5 的合计收益排序，并结算各工具准备块数。输出纸签复测动作、待人工复查字段和本班省略字段。

样本来自十二个模拟摊位。颜色对比、剩余可写宽度与马克笔晕染不同程度地影响历史验收。可核对组内/组间平方和、摊位隔离、恒定字段和共享工具只结算一次。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `desk` | 类别字符串 |
| `verdict` | 类别字符串 |
| `label_contrast` | 0–100 |
| `label_blank_mm` | 0–70 |
| `closure_overlap_mm` | 0–30 |
| `marker_smear_mm` | 0–25 |
| `paper_gsm` | 50–210 |
| `bag_width_mm` | 30–190 |

调优字段为 `recommended_fields`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。`revision.py` 负责更正后的重算、整套卡放行、工具块结算与事件重放。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。`002_label_events.sql` 保存更正、领卡、放行、审批与交人工的确认事件。
- `backend/tests/` 覆盖重放语义、并发确认先后、工具复用与 HTTP 契约（列举、领卡、放行、审批、交人工）。

本地开发使用 Python 3.11.2，容器构建时验证补丁版本。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
