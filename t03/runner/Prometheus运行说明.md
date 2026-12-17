# runner_prom.py 运行说明（交给 장양）

## 这个文件是什么

把原来的 `runner_v1.py` 从"读假 JSON"改成"读真实 Prometheus"。判定逻辑（中止优先、恢复门槛、MTTR）和你的 v1 完全一样，只是数据来源换成了集群里的 Prometheus。

脚本路径：`runner/runner_prom.py`

**状态说明【已核实】**：代码已写并通过语法检查，但作者本机没有 kind / Docker 环境，**没有在真实集群跑过**。第一次运行需要联调，属于正常情况，不是写错了。

---

## 前置条件

在 WSL / Linux 终端里：

```bash
pip3 install requests
```

集群要满足：
- kind 集群已起，Istio + Prometheus 已装
- Prometheus 在 `http://localhost:30090` 能访问
- k6 负载在实验窗口内持续发请求（Prometheus 没数据就什么也判不了）

---

## 第一步：确认 PromQL 能出值（必须先做）

规约第 116 行点名要 유흠 确认这一项。请 장양 执行下面两条命令，**把完整输出贴回给 유흠 判读**，不要自己判断"应该没问题"。

两条命令都是整块粘贴即可，不用改任何东西：

**① 错误率**

```bash
curl -sG 'http://localhost:30090/api/v1/query' --data-urlencode 'query=sum(rate(istio_requests_total{source_workload="istio-ingressgateway",destination_service_name="order",response_code!~"2.."}[15s])) / sum(rate(istio_requests_total{source_workload="istio-ingressgateway",destination_service_name="order"}[15s]))'
```

**② p95（毫秒）**

```bash
curl -sG 'http://localhost:30090/api/v1/query' --data-urlencode 'query=histogram_quantile(0.95, sum by (le) (rate(istio_request_duration_milliseconds_bucket{source_workload="istio-ingressgateway",destination_service_name="order"}[15s])))'
```

**期望结果**：`"status":"success"`，并且 `result` 数组里至少有一个值（不是空 `[]`）。

如果 `result` 是空的：先确认 k6 正在发请求、指标名是否一致，再重跑一次。**这一步没通过就不要跑第二步。**

---

## 第二步：拿到实验开始时间 T0

在实验正式开始前，执行：

```bash
date +%s
```

会得到一个 10 位数字，例如 `1765700000`。这个数字就是 T0，记下来。

**重要**：脚本查的是 `[T0, T0+300秒]` 这个窗口，所以 T0 必须是你真正开始这一轮实验的时刻。

---

## 第三步：跑脚本

假设 T0 是 `1765700000`：

```bash
cd runner
python3 runner_prom.py 1765700000 A-off-1 a
```

三个参数依次是：

| 参数 | 含义 | 例子 |
|---|---|---|
| 1 | T0（上一步拿到的 Unix 秒） | `1765700000` |
| 2 | 回合名，按规约格式 | `A-off-1`、`B-on-3` |
| 3 | 场景：`a` = 杀 Pod，`b` = 延迟 2 秒 | `a` |

跑完会在 `results/` 下生成 `<回合名>.json`，例如 `results/A-off-1.json`。里面包含：

- `baseline_p95_ms`：基准线（按规约取 T0+30~60s 区间的中位数，不是平均）
- `mttr_s`：恢复时间；**没恢复就是 `null`，不会编数字**
- `result`：`복구 판정 통과` 或 `중단: 오류율 과다로 실험이 안전하게 중단됨`
- `deploy_info`：从集群的 `t03-deploy-info` ConfigMap 读（读不到会标注）

---

## 关于故障注入

脚本默认 **不自动执行 kubectl**（`AUTO_FAULT=0`），只会在终端打印该执行的命令。两种用法任选：

**用法 A（推荐，和你的 verify_on.sh 配合）**：장양 自己在 `T0+60s` 执行 `kubectl apply -f chaos/scenario-a-pod-kill.yaml`，在 `T0+180s` 执行 `kubectl delete`。脚本只负责观测和判定。

**用法 B（让脚本自动执行）**：

```bash
AUTO_FAULT=1 python3 runner_prom.py 1765700000 A-off-1 a
```

⚠️ **不管用哪种，故障必须在 T0+60 秒注入**。脚本的 MTTR 是按"注入时刻 = T0+60s"算的，注入时间偏了，MTTR 就会错。

---

## 出问题时贴什么给 유흠

1. 终端的**完整报错原文**（不要只截最后一行）
2. 第一步两条 curl 命令的输出（`result` 是否为空）
3. 如果脚本跑完但结果不对，贴生成的 `results/<回合名>.json`

---

## 已知会报错的两种情况（不是 bug）

- **"기준선 구간 데이터가 N개뿐입니다"**：T0+30~60s 区间采样点不足 3 个。检查 k6 是不是从 T0 就开始跑了。
- **"PromQL 결과가 비어 있습니다"**：Prometheus 里没有对应指标。回到第一步重新确认 PromQL 出值。

这两种情况脚本都会明确报错退出，**不会生成假数据**。
