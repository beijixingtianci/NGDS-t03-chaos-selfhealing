# Team 03 · 基于 Chaos Engineering 的自愈微服务平台

[韩文版 README](README.md)

《下一代分布式系统》课程团队项目（2026 学年第二学期）。

向支付服务注入故障（Pod 终止 / 响应延迟 2 秒），在相同负载下对比自动恢复功能 OFF 与 ON，用 **MTTR · 错误率 · p95** 三个指标量化系统韧性。

## 1. 项目介绍

在基于微服务的分布式系统中，Pod 终止、网络延迟这类故障是常态；由于服务间存在依赖，一个故障可能连锁扩散到整个系统。很多系统对故障采取事后、人工的应对方式，即使配置了冗余和自动恢复，也很难验证这些配置在真实故障中是否真的按预期工作。

本项目通过**有计划地注入故障的混沌工程（Chaos Engineering）**，验证系统的自动恢复能力，并用数值证明其韧性。实验对象是由订单（`order`）和支付（`payment`）两个服务组成的简易下单系统，PostgreSQL 不在故障注入范围内。

核心（MVP）范围：

- 在**相同故障、相同负载**下，对恢复功能 **OFF / ON** 各重复测量 3 次以上
- 证明在**恢复功能 ON** 下，场景 A 的最大错误率和 MTTR、场景 B 的 p95 和最大错误率均得到改善

## 2. 成员与分工

| 姓名 | 学号 | 角色 | 负责内容 |
|---|---|---|---|
| **刘一然**（유일연，队长） | 202313536 | 基础设施 · 部署 | kind 多节点集群搭建、订单/支付服务开发与容器化（ECR）、Deployment/Service/Probe 配置、k6 负载场景 |
| **刘歆**（유흠） | 202313537 | 实验 · 分析 | Chaos Mesh 故障场景（PodChaos·NetworkChaos）、实验 runner 与中止条件、Prometheus 指标采集、MTTR 判定与韧性报告 |
| **张阳**（장양） | 202313538 | 恢复机制 | 多副本分布式部署、Istio 超时·重试·熔断、订单服务降级（fallback）、Grafana 仪表盘 |

详细分工路径见 [`팀_인터페이스_규약.md`](t03/팀_인터페이스_규약.md) 第 7 节。

## 3. 技术栈

| 类别 | 技术 |
|---|---|
| 集群 | Docker、kind v0.30.0（Kubernetes 1.34），1 控制节点 + 3 工作节点 |
| 服务网格 | Istio 1.31.4（超时、重试、outlierDetection） |
| 故障注入 | Chaos Mesh 2.8.9（PodChaos、NetworkChaos） |
| 观测 | Prometheus（5 秒采集）、Grafana |
| 负载 | k6 v1.0.0（每秒 50 次固定到达率） |
| 应用 | Python FastAPI、PostgreSQL（单实例） |
| 云（扩展） | Amazon ECR、AWS EKS |

## 4. 实验设计

**配置对比** —— OFF 为 `k8s/base`，ON 为 `k8s/overlays/on` 的 4 个补丁文件。

| 项目 | OFF | ON |
|---|---|---|
| 支付副本数 | 1 | 3（每个 worker 一个） |
| 支付探针 | 无 | readiness + liveness |
| 订单→支付重试 | 0 次 | 2 次（仅连接失败·503） |
| 订单→支付超时 | 无 | 1 秒 |
| 熔断器 | 无 | outlierDetection |
| 订单降级 | `false` | `true`（返回 202 PAYMENT_PENDING） |

**故障场景**

- **A · PodChaos**（`chaos/scenario-a-pod-kill.yaml`）：终止 1 个支付 Pod（`action: pod-kill`，`mode: one`）。OFF 只有 1 个，全部终止；ON 剩 2 个继续接住请求。
- **B · NetworkChaos**（`chaos/scenario-b-delay.yaml`）：支付响应延迟 2 秒（`action: delay`，`target: order`，`duration: 120s`）。因为 `direction: to` + `target: order`，只拖慢发往订单的响应，不影响健康检查探针。

**时间线**（k6 启动 = T0，共 5 分钟）—— T0+30~60s 测基准线，**T0+60s 注入故障**，T0+300s 结束。错误率超过 30% 持续 1 分钟则立即解除故障（安全中止）。

**指标定义** —— 成功为 2xx（201、202），其余为错误（含 5xx 和 `response_code="0"`）。

- 基准线 p95 = T0+30~60s 区间 p95 的中位数
- 恢复时刻 = 「错误率 ≤ 1% **且** p95 ≤ 基准线 × 1.2」连续保持 30 秒的**起始时刻**
- MTTR = 恢复时刻 − 故障注入时刻（未恢复时记为「미복구」，不编造数值）

## 5. 文档索引

| 文档 | 内容 |
|---|---|
| [`팀_인터페이스_규약.md`](t03/팀_인터페이스_규약.md) | 名称、端口、API、OFF/ON 定义、实验时间线、指标、分工。**动手前必读** |
| [`기술_난점_및_결정.md`](t03/기술_난점_및_결정.md) | 基础设施的设计决策与陷阱、验证状态 |
| 本 README | 项目概览与本地运行方法 |

## 6. 目录结构

```
cluster/        kind 配置（1+3 节点）、setup.sh（一键安装平台）、teardown.sh
services/       order · payment（FastAPI）、测试
k8s/base/       公共清单 = 恢复功能 OFF
k8s/overlays/   off(=base)、on(=base + 4 个恢复功能补丁)
scripts/        build_images · deploy · smoke · push_ecr · ecr_secret
load/           k6 负载脚本（每秒 50 次固定到达率）
chaos/          两个故障场景（scenario-a-pod-kill、scenario-b-delay）  ← 유흠
runner/         实验 runner、中止条件、MTTR 计算、Prometheus 查询      ← 유흠
results/        每轮报告、k6 摘要与 CSV                              ← 유흠
dashboards/     Grafana 仪表盘 JSON                                   ← 장양
```

## 7. 运行方法

Windows 下使用 **WSL2(Ubuntu) + Docker Desktop**（Settings → Resources → WSL integration 打开）。以下命令均在 WSL 终端执行。

### 准备

| 工具 | 版本 | 备注 |
|---|---|---|
| Docker | Desktop 最新版 | **分配内存 12GB 以上**（Istio·Prometheus·Chaos Mesh + 4 个节点） |
| kind | v0.30.0 | |
| kubectl | 1.33 以上 | |
| helm | 3.x | 安装 Chaos Mesh |
| k6 | v1.0.0 以上 | 生成负载 |
| python3, git, curl | | |
| aws CLI v2 | | 仅使用 ECR 时需要（`aws configure`） |

```bash
# kind
curl -Lo ./kind https://kind.sigs.k8s.io/dl/v0.30.0/kind-linux-amd64 && chmod +x kind && sudo mv kind /usr/local/bin/
# kubectl
curl -LO https://dl.k8s.io/release/v1.34.0/bin/linux/amd64/kubectl && chmod +x kubectl && sudo mv kubectl /usr/local/bin/
# helm
curl -fsSL https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash
# k6
curl -sSL https://github.com/grafana/k6/releases/download/v1.0.0/k6-v1.0.0-linux-amd64.tar.gz | tar xz \
  && sudo mv k6-v1.0.0-linux-amd64/k6 /usr/local/bin/
```

### 执行顺序

```bash
./cluster/setup.sh            # ① 集群 + Istio + Prometheus(5秒) + Grafana + Chaos Mesh（首次 10~15 分钟）
./scripts/build_images.sh     # ② 构建镜像并载入 kind（标签 = git 提交哈希）
./scripts/deploy.sh off       # ③ 按 OFF 部署（ON 用 ./scripts/deploy.sh on）
./scripts/smoke.sh            # ④ 下单 5 笔 → 201，确认 Prometheus 指标
k6 run -e DURATION=1m load/order_load.js    # ⑤ 负载测试（默认每秒 50 次）
```

重复测量之间：`RESTART=1 ./scripts/deploy.sh off`（配置相同，只重建 Pod）。

用 ECR 镜像部署（最终实验·演示）：

```bash
export AWS_REGION=ap-northeast-2
./scripts/push_ecr.sh                     # 上传 ECR + 创建 pull secret
IMAGE_SOURCE=ecr ./scripts/deploy.sh on
./scripts/ecr_secret.sh                   # 令牌 12 小时过期，次日实验前更新
```

访问地址：订单 API `http://localhost:30080` · Prometheus `http://localhost:30090` · Grafana `http://localhost:30030`

### 正常检查清单

- [ ] `kubectl get nodes` → 4 个节点全部 `Ready`
- [ ] `kubectl -n shop get pods` → order·payment 为 `READY 2/2`（应用 + sidecar），postgres `1/1`
- [ ] `./scripts/deploy.sh on` 后 payment 的 3 个 Pod 分布在不同 worker
- [ ] `./scripts/smoke.sh` → `OK`
- [ ] Prometheus → Status → Configuration 中有 `scrape_interval: 5s`
- [ ] `kubectl -n chaos-mesh get pods` → 全部 `Running`

### 本地测试（无需集群）

```bash
cd services
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q                       # 19 个测试
```

### 故障排查

| 现象 | 原因 · 解决 |
|---|---|
| `setup.sh` 提示端口 30080 被占用 | 其他程序占用端口。关闭后重试，或 `./cluster/teardown.sh` 后重跑 |
| Pod `Pending` | Docker 内存不足，调高分配量 |
| `ImagePullBackOff` | 未运行 `build_images.sh`，或新建集群后未重新载入镜像 → 重跑 |
| 使用 ECR 时出现 401 | ECR 令牌过期 → `./scripts/ecr_secret.sh` |
| Pod 只有 `1/1` | sidecar 未注入。确认 `istio-injection=enabled` 后 `RESTART=1 ./scripts/deploy.sh <mode>` |
| Prometheus 无指标 | 请求后需 5~15 秒。持续没有则检查 sidecar |
| `chaos-daemon` CrashLoopBackOff | containerd socket 路径问题，确认是用 `setup.sh` 安装的 |

## 8. 验证状态

- 服务单元测试 **19 个通过**；k6 脚本在本地服务执行（正常、支付延迟 2 秒、支付失败降级 on/off）
- OFF/ON 清单渲染与 schema 校验通过（Kubernetes 1.34 + Istio CRD，24 个资源）
- 期末实验：**自动执行 12 轮（场景 2 × 配置 2 × 各 3 次），12 轮全部通过恢复判定，未恢复 0 次，实时中止 0 次**
- kind 集群上的实际运行需在本机确认 —— 检查清单见 `기술_난점_및_결정.md` 最后一节

## 参考文献

- A. Basiri et al., "Chaos Engineering," *IEEE Software*, 33(3), 2016.
- V. Heorhiadi et al., "Gremlin: Systematic Resilience Testing of Microservices," *IEEE ICDCS*, 2016.
- Chaos Mesh https://chaos-mesh.org · Istio https://istio.io · kind https://kind.sigs.k8s.io · k6 https://k6.io
