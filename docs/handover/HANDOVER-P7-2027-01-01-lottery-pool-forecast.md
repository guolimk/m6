# 命中码候选池预测（lottery-pool-forecast）交接文档

| 项 | 值 |
|---|---|
| 阶段 | `P7`（算法流水线 P0–P7 中，在线迭代阶段为当前最新；项目无独立里程碑代号，取自 `references/design.md`） |
| 功能域 | `lottery-pool-forecast` |
| 文档日期 | `2027-01-01` |
| 文档目的 | 让零上下文的接手者读完即可接手：**继续运行/迭代预测流水线、回填真值、复核模型质量升降** |
| 基线 | **非 git 仓库**（`git rev-parse` → `fatal: 不是 git 仓库`）。以 2027-01-01 工作区快照为准 |
| 适用代码 | `tools/pool_forecast.py`、`sh/run.sh`、`sh/run_round.sh`、`tools/run*.sh`、`logs/`、`.trae/skills/lottery-pool-forecast/` |
| 配套文档 | `.trae/skills/lottery-pool-forecast/SKILL.md`、`.trae/skills/lottery-pool-forecast/references/design.md` |
| 凭据 | 无（纯本地离线计算，无网络/账号/密钥） |

> 阅读建议：§0–§2 建立全景；要跑要改看 §3–§7；要复核与排期看 §9–§11。
> 标注约定：✅ = 本次用命令实测确认过；未标注 = 代码阅读或文档来源。

---

## 0. 交接速览（TL;DR）

- **一句话**：从历史「杀码」排名数据里，用**走查（walk-forward）+ 保形校准**，预测某期**最可能开奖的最小候选号码池**（1–49 选池），并按四个档位（精简2 / 推荐5 / 保守10 / 保底15 码）输出。
- **三条主链路**：
  1. 预测：`sh sh/run.sh predict -p 268-277 -v 258-267` → 训练截断到 267 期 → 四档位号码 → 同步落到 `logs/258-267/268-277.log`。
  2. 核验/回流：`sh sh/run.sh verify|reflow -p 258-267` → 用真实开奖回验命中、重校准池码量、给归因。
  3. 版本对比：`sh sh/run.sh compare -p 258-267` → 各版本并排、命中红色高亮。
- **最重要的 5 个文件**：
  - [pool_forecast.py](file:///Users/leon/ai/auto/opencode-sdk/m6/tools/pool_forecast.py) — 引擎本体（1001 行，纯 Python 无依赖），所有算法与 10 个子命令。
  - [run.sh](file:///Users/leon/ai/auto/opencode-sdk/m6/sh/run.sh) — **唯一推荐入口**：自动解析数据、拼训练历史、版本锁定、锁定输出落盘。
  - [run_round.sh](file:///Users/leon/ai/auto/opencode-sdk/m6/sh/run_round.sh) — 整轮编排（预测→核验→回流→追踪）。
  - [period_hl.conf](file:///Users/leon/ai/auto/opencode-sdk/m6/logs/period_hl.conf) — 基线真值标签（208–257，50 期）。
  - [258-267.conf](file:///Users/leon/ai/auto/opencode-sdk/m6/logs/258-267.conf) — 当前唯一已回填真值的新批次（10 期）。
- **三条不能违反的约束**（违反即出错结论）：
  1. **绝不用被预测期及其之后的标签**训练/校准（泄漏）；`verify` 已内置走查。
  2. **排序变准 ⇒ 同覆盖码量自动变小**；不要为了「码少」去直接调 k，要改的是排序质量。
  3. **conf 文件必须含真实 `期号:码` 行**才算「有真值」；纯注释模板会被当成无真值（见 §10）。
- **当前状态**：算法与工具链**可用、已自洽**；数据侧**只有 258–267 批次有真实开奖**，其余批次 conf 是待填模板。

---

## 1. 背景与业务逻辑

### 1.1 项目来源与仓库位置

- 独立小工程，位于 `/Users/leon/ai/auto/opencode-sdk/m6`，**非 git 仓库**（无 `.git`）。改动请自行备份或用外部版本管理。
- 纯本地离线：无网络调用、无数据库、无服务进程。全部是「读文件 → 算 → 打印/写文件」。
- 目录：`tools/`(引擎+旧封装)、`sh/`(新薄入口)、`logs/`(数据)、`.trae/skills/lottery-pool-forecast/`(技能说明)。空目录 `open/`、`pool_predictor/`、`results/`、`.screenshots/.tmp/` 与本业务无关，可忽略。

### 1.2 问题定义与语义

- 数据源是 9 种「杀码」方法，每种对 1–49 给出一个**名次排序**。语义：**名次越靠前 = 越该被杀 = 越不可能开奖**。
- 因此命中码（开奖号）倾向落在**名次靠后**（"少被杀"）的一端。`ztotal` 是最强的单一方法。
- 目标：给定历史，输出**包含下期开奖号的最小号码池**，并按 目标覆盖率 分档。

### 1.3 方法论分层（P0–P7，见 design.md）

| 层 | 名称 | 作用 |
|---|---|---|
| P0 | Parse | 读标签（`A-B.conf` / 基线 `period_hl.conf`）与 49 码排名（`.yaml` 训练 / `.log` 待测），转成 `{码:名次}` |
| P1 | Features | 每 (期,码) 在每方法下的**归一化名次**特征 |
| P2 | Signal | 逐方法：命中码名次均值/中位、保留半区比例、与"是否命中"的互信息 |
| P3 | Scoring | 点式逻辑回归（类平衡 + L2），`select` 用贪心前向选择去冗余 |
| P4 | Calibration | 走查命中名次的经验分位数 → 目标覆盖率所需的**最小池码量 k** |
| P5 | Adaptive | 在线漂移控制：近 W 期覆盖不足则扩 k、富余则收 k |
| P6 | Backtest | 滚动原点走查，只用 t 之前的数据评估 t |
| P7 | Online | 真值回流 → 重验 → 重校准 → 退化时回滚 |

### 1.4 北极星与核心指标

- **覆盖-码量前沿**：`覆盖率 C(k) = P(命中码名次 ≤ k)`。目标是在给定覆盖率下让 k 尽量小（码量↓），或在给定 k 下让覆盖率尽量高（命中↑）。
- 二者是**同一根杠杆的两端**：`k = C⁻¹(目标覆盖率)`。排序越准 → 同覆盖 k 越小 × 同 k 覆盖越高。

### 1.5 边界与红线

- **无泄漏**：训练/校准只用 `< 被预测期` 的标签。`predict` 对目标批内逐期用 `[q for q in periods if q < p]`；`verify`/`reflow` 全程走查。
- **不做跨期查表作弊**：不得把被预测期的真实值喂进特征或校准。

---

## 2. 需求与范围

### 2.1 本期范围 / 非目标

| 层 | 本期做 | 明确不做 |
|---|---|---|
| 预测 | 四档位号码池、覆盖参考、版本锁定 | 不承诺单期中奖；不做金额/投注 |
| 核验 | 命中判定、命中名次、P7 回滚判定 | 不自动下单 |
| 回流 | 重训、重校准、失败→成功归因 | 不自动改默认配方参数（仅给建议） |
| 版本 | `-v A-B` 标签锁定 + 结果落盘 + compare 并排 | 不做算法口径分支（见 §4.4） |

### 2.2 命令与执行入口

| 入口 | 定位 | 说明 |
|---|---|---|
| `sh sh/run.sh <cmd> -p A-B [-v C-D]` | **推荐** | 自动找特征/标签、拼训练历史、版本锁定、锁定输出落盘 |
| `sh sh/run_round.sh -p A-B` | 整轮编排 | 预测→(有真值)核验→回流→追踪；无真值则生成模板 |
| `tools/run*.sh` | 早期薄封装 | 兼容层，默认参数**硬编码**（见 §2.4 漂移 3）；新工作用 `sh/run.sh` |
| `python3 tools/pool_forecast.py <cmd>` | 引擎直调 | 见 §8 命令表 |

`sh/run.sh` 子命令：`predict | verify | reflow | trace | compare | preflow | round`。
引擎另有：`diagnose | backtest | select | adaptive`（分析/调参用，`sh/run.sh` 未包装）。

### 2.3 业务规则（实现态）

| 规则 | 实现位置 |
|---|---|
| 小池（k<15）用 `LR(ztotal,total)`，大池（k≥15）用 `Fused(w=0.5)` | [pool_forecast.py](file:///Users/leon/ai/auto/opencode-sdk/m6/tools/pool_forecast.py#L254-L277)（predict）、`_tier_meta` L704 |
| 档位 k = `2,5,10,15`（精简/推荐/保守/保底） | `--tiers` 默认 L981；`TIERS` 环境变量 |
| 版本锁定：训练标签硬截断到 `-v B` | [run.sh](file:///Users/leon/ai/auto/opencode-sdk/m6/sh/run.sh#L100-L101) `add_hist` |
| 缺省 `-v` = 最新含真实标签的批次 | [run.sh](file:///Users/leon/ai/auto/opencode-sdk/m6/sh/run.sh#L48-L58) `resolve_version` |
| predict 输出同步落到 `logs/<版本>/<目标>.log` | [run.sh](file:///Users/leon/ai/auto/opencode-sdk/m6/sh/run.sh#L136-L151) |
| compare 自动扫描 `logs/*/` 下已锁定该目标的版本并排 | [run.sh](file:///Users/leon/ai/auto/opencode-sdk/m6/sh/run.sh#L157-L171) |
| 档位内号码按**模型优先级**（分数降序）显示，非升序 | predict L277 / verify L664 / trace L885（均已去掉 `sorted()`） |

### 2.4 ⚠️ 文档与实现的差异（漂移清单）

| 项 | 文档/旧入口说 | 代码是（事实） | 影响 |
|---|---|---|---|
| 运行目录 | `SKILL.md` 写 “Run it from `tools/`”，示例 `python3 pool_forecast.py diagnose` | 现状统一入口是 `sh/run.sh`（顶层 `sh/`） | 按 skill 直跑会漏掉自动拼历史/版本锁定 |
| 相对路径 | skill 示例 `--log ../logs/258-267.log` | `sh/run.sh` 用绝对路径 + 自动解析 | 复制 skill 命令需自行改路径 |
| 默认回流集 | `tools/run.sh` 硬编码 `PREV_FEATS=logs/258-267.yaml` / `PREV_LABELS=logs/258-267.conf` | `sh/run.sh` 按「结束期 < 目标起始」动态拼接所有批次 | 两套入口结果可能不同；**以 `sh/run.sh` 为准** |
| conf 真值 | 文件名像「已开奖」 | 仅 `period_hl.conf`(50) 与 `258-267.conf`(10) 含真实行；其余 `278-287/288-297/298-307/308-315/346-355/356-365/368-377.conf` 均为 `real_labels=0` 的**纯注释模板** | 误当有真值 → verify/reflow 空跑或报错 |
| 顶层路径 | 用户口述 `sh/sun.sh`（笔误） | 实为 [sh/run.sh](file:///Users/leon/ai/auto/opencode-sdk/m6/sh/run.sh) | 纯笔误，无需处理 |

---

## 3. 功能地图（实现态）

| 功能 | 命令 | 是否读真值 | 是否写文件 |
|---|---|---|---|
| 信号诊断 + 覆盖前沿 | `python3 tools/pool_forecast.py diagnose` | 是（基线） | 否 |
| 诚实走查回测 | `... backtest` | 是（基线） | 否 |
| 贪心去冗余选方法 | `... select --budget 15` | 是（基线） | 否 |
| 自适应池演示 | `... adaptive` | 是（基线） | 否 |
| **四档位预测** | `sh sh/run.sh predict -p A-B [-v C-D]` | 否（只用历史） | **写 `logs/<版本>/A-B.log`** |
| **核验** | `sh sh/run.sh verify -p A-B [-v C-D]` | 是（目标 conf） | 否（退出码 0/1） |
| **回流重训+归因** | `sh sh/run.sh reflow -p A-B` | 是 | 否 |
| 单期/区间追踪 | `sh sh/run.sh trace -p A-B [--period P]` | 是 | 否 |
| **版本并排** | `sh sh/run.sh compare -p A-B` | 是（若目标 conf 有真值则高亮） | 否 |
| 预置模板 | `sh sh/run.sh preflow -p A-B` | 否 | 写 `A-B.conf` + `A-B.yaml` 骨架 |

---

## 4. 核心逻辑与不变量（最有价值的一章）

### 4.1 保形校准：k 不是自由参数

- `calibrate_k`([L161](file:///Users/leon/ai/auto/opencode-sdk/m6/tools/pool_forecast.py#L161-L169))：把走查得到的「命中码名次」列表排序，取经验分位数，得到达到目标覆盖率的**最小** k。
- 不变量：**k 由「名次分布」决定，不能直接调**。想「同覆盖更少码」= 让命中码名次整体前移（排序变准）。
- 为什么这样设计：避免过拟合——把 k 当作对排序质量的度量，而不是可随意拧的旋钮。

### 4.2 打分：点式逻辑回归 + 名次空间融合

- `train_logistic`([L368](file:///Users/leon/ai/auto/opencode-sdk/m6/tools/pool_forecast.py#L368-L393))：每期 1 正例(命中) / 48 负例；类平衡权重 `pw=(N-npos)/npos`；L2 正则；书生梯度下降 60 epoch。
- `_fuse_seq`([L411](file:///Users/leon/ai/auto/opencode-sdk/m6/tools/pool_forecast.py#L411-L418))：`score = w*rank_LR + (1-w)*rank_ztotal`（**名次空间**融合，w 默认 0.5）。小池偏 LR（w 高），大池用融合对冲模型风险。
- 模型**无持久化状态**：每次命令现场训练；「回流」改变的唯一东西是**训练用到哪些标签**。

### 4.3 走查与漂移控制

- `wf_records`/`_score_live`：滚动原点，用 `<t` 的已知标签给 t 打分（无泄漏）。
- `online_adaptive`([L589](file:///Users/leon/ai/auto/opencode-sdk/m6/tools/pool_forecast.py#L589-L604))：近 W 期覆盖 < 目标 → k+1；> 目标+slack → k−1。
- P7 回滚判定([L676-L685](file:///Users/leon/ai/auto/opencode-sdk/m6/tools/pool_forecast.py#L676-L685))：Fused 覆盖 < 90%−margin，或 ztotal 反超 Fused → 触发回滚（`verify` 退出码 1）。

### 4.4 版本锁定 `-v A-B`（关键概念澄清）

- `-v` = **标签/数据快照锁定**，**不是**算法口径分支。算法完全不变（同样的 LR、融合、档位 k）。
- 唯一作用：把训练用的标签**硬截断到 B 期**（`add_hist` 中 `[ "$3" -le "$VERSION_B" ] || return 0`）。
- 价值：不同版本对**同一目标**重算 → 可 A/B 对比「整体预测质量是提升还是下降」。
- predict 输出同步写入 `logs/<版本>/<目标>.log`，抬头含 `LOCKED VERSION=` 与截断期。

### 4.5 幂等与可复现

- 相同输入（特征 + conf + `-v` + 参数）→ 相同输出。无随机性（无采样、无随机初始化）。
- 想复现某次预测：用其落盘的 `logs/<版本>/<目标>.log` 抬头里的 `-v` 与 `EXTRA` 参数重跑。

---

## 5. 调用链

### 5.1 predict（预测）
```
用户: sh sh/run.sh predict -p 268-277 -v 258-267
  → 解析 -p/-v；resolve_version 取缺省版本(或校验 -v 中横线格式)
  → 定位目标特征 logs/268-277.yaml|.log
  → add_hist 拼历史：所有 结束期<=267 且 <268 的批次(period_hl + 258-267)
  → 写锁定抬头到 logs/258-267/268-277.log
  → python3 pool_forecast.py predict --train <hist> --conf <hist> --log <目标>
      → parse → merge_feats → build_feature_cache
      → 四档位: k<15 用 _score_live(("lr",[...]))，k>=15 用 ("fused",w)
      → 打印(号码按分数降序) + 追加进 OUT 文件
  → cat 落盘文件；退出码 = python 退出码
```

### 5.2 verify（核验）
```
sh sh/run.sh verify -p 258-267 [-v 258-267]
  → need_feats + need_conf(目标 conf 必须存在且有真值)
  → 打印 [版本] VERIFY VERSION=... (训练截断<=B期)
  → python3 pool_forecast.py verify --conf <hist> --train <hist> --log <目标特征> --new-labels <目标conf>
      → 候选对照(ztotal/LR/Fused 在线逐期名次) → dual 配方逐期命中 → 自适应池 → P7 回滚判定
  → 退出码 0(正常) / 1(触发回滚) / 2(参数或数据缺失)
```

### 5.3 reflow（回流重训 + 归因）
```
sh sh/run.sh reflow -p 258-267
  → _load_pools: pool=base(208-257) [+prev], all=pool+new(258-267)
  → 冻结(只用 pool 期) vs 在线(批内 <t 已知) 逐期四档位命中对比
  → 档位汇总、失败→成功归因(命中码名次 rf→ro, ztotal/LR 名次)
  → 回流重训结果: 参考覆盖率(走查, 含新样本) 前→后
  → 重校准: 目标50/80/90% → 所需最小池码量 前→后
```
**实测输出（2027-01-01，✅）**：精简 50%→50%、推荐 60%→60%、保守 70%→70%、保底 90%→90%；无翻转；重校准 目标90%: 16码→16码。

### 5.4 compare（版本并排）
```
sh sh/run.sh compare -p A-B
  → 扫描 logs/*/ 中已存在 A-B.log 的版本目录
  → 无 → 报错 rc=2("先跑 predict -p A-B -v <版本>")
  → python3 pool_forecast.py compare ... --versions "<v1 v2 ...>"
      → 每目标期逐版本重算 LR/Fused 序列
      → 建议行(前 n-1 档, 去重) + 保底行；命中真值 → ANSI 红色高亮
```
**实测输出（✅）**：`-p 258-267` 期258 → `建议(10码): 14 46 | 23 41 22 | 21 33 16 5 9 |`，其中 `46` 红色（该期真值 46）。

### 5.5 round（整轮编排）
```
sh sh/run_round.sh -p A-B
  → [1/4] 预测
  → 若 conf 含真值(^数字:) 且 起始>208: [2/4] verify [3/4] reflow [4/4] trace
  → 若 conf 含真值但目标即最早批次: 预测 + trace
  → 若 conf 是纯注释模板: preflow 生成模板 + 提示回填
```

---

## 6. 数据与文件模型

### 6.1 数据文件（`logs/`）

| 文件 | 含义 | 当前状态 |
|---|---|---|
| `period_hl.conf` | 基线真值 `期:命中码`（208–257，50 期） | ✅ 50 条真实 |
| `208-257.yaml` | 基线训练特征（9 方法 × 49 码排名） | 完整 |
| `258-267.conf` | 新批次真值 | ✅ 10 条真实 |
| `258-267.yaml` / `.log` | 特征 | 完整 |
| `268-277.yaml`、`278-287.*`、`288-297.*`、`298-307.*`、`308-315.*`、`346-355.*`、`356-365.*`、`368-377.*` | 后续批次特征/标签 | 特征有、**conf 为模板(real_labels=0)** |
| `logs/258-267/<目标>.log` | **版本锁定输出**（8 份） | ✅ 含 `LOCKED VERSION` 抬头 |

### 6.2 格式

- **conf**：每行 `期号:命中码`（`#` 注释、空行忽略）。
- **yaml**：正则匹配 `"<期>_stats/cal/alllest/<方法>.sh|杀|号码":` 后跟 `dimValue: "n,n,..."`（49 个）。
- **log**：行首 49 个号码，行尾 `(\d+)_stats/cal/alllest/<方法>(杀)`。
- 解析器 `parse_features`：含 `dimValue` → 按 yaml，否则按 log。两种格式互通。

### 6.3 版本目录结构

```
logs/
├── period_hl.conf               # 基线真值
├── 208-257.yaml                 # 基线特征
├── 258-267.conf/.yaml           # 新批次(真值+特征)
├── 268-277.yaml ...             # 后续批次特征
└── 258-267/                     # ← 版本目录(版本号 = reflow 截止期)
    ├── 258-267.log
    ├── 268-277.log
    ├── 278-287.log
    └── ... (356-365.log)
```

---

## 7. 代码与文件地图

| 文件 | 职责 |
|---|---|
| [tools/pool_forecast.py](file:///Users/leon/ai/auto/opencode-sdk/m6/tools/pool_forecast.py) | 引擎：P0 解析→P7 迭代，10 个子命令 |
| [sh/run.sh](file:///Users/leon/ai/auto/opencode-sdk/m6/sh/run.sh) | **主入口**：路径解析、历史拼接、版本锁定、落盘 |
| [sh/run_round.sh](file:///Users/leon/ai/auto/opencode-sdk/m6/sh/run_round.sh) | 整轮编排 |
| [tools/run.sh](file:///Users/leon/ai/auto/opencode-sdk/m6/tools/run.sh) 等 5 个 | 旧薄封装（兼容层，默认参数硬编码） |
| [.trae/skills/lottery-pool-forecast/SKILL.md](file:///Users/leon/ai/auto/opencode-sdk/m6/.trae/skills/lottery-pool-forecast/SKILL.md) | 技能说明（含漂移，见 §2.4） |
| [references/design.md](file:///Users/leon/ai/auto/opencode-sdk/m6/.trae/skills/lottery-pool-forecast/references/design.md) | 方法论与 258–267 验证结果 |

### 「你想改 X → 先看 Y → 小心 Z」

| 想改 | 先看 | 小心 |
|---|---|---|
| 档位码量 | `--tiers` / `TIERS`（L981） | 改 k 不改排序，覆盖会失衡；k<15 与 ≥15 走不同模型分支 |
| 融合权重 | `--fuse-w` / `FUSE_W`（默认 0.5） | 调到 0.45 在 258–267 能 15 码 100%，但**会过拟合测试批**，默认保持 0.5 |
| 小池方法集 | `--method-list`（默认 `ztotal,total`）+ `select` | 换方法要重跑 `select` 去冗余 |
| 训练历史范围 | `sh/run.sh` 的 `add_hist`（L100） | 别让结束期 ≥ 目标起始的批次进历史（泄漏） |
| 默认参数 | 环境变量 `TIERS/FUSE_W/MIN_TRAIN` | `tools/run.sh` 另有硬编码默认，两套不一致 |
| 显示格式 | predict L277 / verify L664 / trace L885 / compare `_compact_block` | 保持「分数降序」，勿加回 `sorted()` |

---

## 8. 依赖与环境

- **运行时**：Python 3（实测 3.12）+ POSIX `sh`。**无第三方依赖**（无 numpy/sklearn/scipy）。
- **环境变量（全部可选，仅覆盖默认参数，无密钥）**：`TIERS`、`FUSE_W`、`MIN_TRAIN`，以及旧入口的 `BASE_FEATS/BASE_LABELS/PREV_FEATS/PREV_LABELS`。
- **常用命令表**：

```bash
# 预测（缺省 -v 自动取最新有真值批次 = 258-267）
sh sh/run.sh predict -p 268-277 -v 258-267

# 核验 / 回流 / 追踪
sh sh/run.sh verify  -p 258-267
sh sh/run.sh reflow  -p 258-267
sh sh/run.sh trace   -p 258-267

# 版本并排（需先对该目标做过分版本 predict）
sh sh/run.sh compare -p 258-267

# 预置后续批次模板 / 整轮
sh sh/run.sh preflow -p 368-377
sh sh/run_round.sh -p 258-267

# 引擎直调（分析类）
python3 tools/pool_forecast.py diagnose
python3 tools/pool_forecast.py backtest
python3 tools/pool_forecast.py select --budget 15
```

---

## 9. 测试与质量现状

- 无单测框架；以**命令实测**为验证手段。本次（2027-01-01）已实测：
  - ✅ `sh sh/run.sh reflow -p 258-267` → rc=0，输出见 §5.3。
  - ✅ `sh sh/run.sh compare -p 258-267` → rc=0，命中号红色高亮正常。
  - ✅ `sh sh/run.sh predict -p 268-277` 落盘 `logs/258-267/268-277.log`，抬头 `LOCKED VERSION=258-267`。
  - ✅ `python3 -m py_compile tools/pool_forecast.py` 通过。
  - ✅ conf 真值扫描：仅 `period_hl.conf`(50) 与 `258-267.conf`(10) 有真实行，其余为 0。
- 258–267 在线验证结果（design.md，训练于 208–257）：Fused@16 = **10/10 = 100%**；dual 精简 5/10 = 50%；冻结模型保守 8/10 = 80%（在线回流把它救回到 100%）。

---

## 10. 已知问题 / 技术债 / 风险

| 级别 | 现象 | 根因 | 影响 | 建议 |
|---|---|---|---|---|
| P1 | 除 258-267 外批次 conf 是纯注释模板（`real_labels=0`） | `preflow` 只生成 `# 期:?` | 对它们跑 verify/reflow 会空跑或 rc=2 | 开奖后按 §11.3 回填，再 verify/reflow |
| P1 | 非 git 仓库 | 目录未初始化 | 无历史回溯、误改不可恢复 | 建议 `git init` 并做基线提交 |
| P2 | `tools/run.sh` 与 `sh/run.sh` 默认回流集不一致 | 两套入口并存，前者硬编码 258-267 | 同一命令两入口结果可能不同 | 统一走 `sh/run.sh`；或删除旧封装 |
| P2 | `SKILL.md` 示例路径/运行目录与现状不符 | 文档未随入口演进更新 | 新手按 skill 直跑会踩坑 | 更新 skill 示例为 `sh sh/run.sh ...` |
| P2 | 样本量小（基线 50 期、新批 10 期） | 数据本身 | 结论方差大，易「调参拟合测试批」 | 每批开奖后回流重验；关注 duplic 翻转(↑/↓) |
| P2 | 最稳覆盖需 ~16 码，略超保底 15 码上限 | 校准默认 w=0.5 | 保底档偶有 1 期漏 | 保守场景可用 `--tiers 2,5,10,16` |

---

## 11. 接手后的第一步

### 11.1 跑起来（3 条命令，可复制）

```bash
cd /Users/leon/ai/auto/opencode-sdk/m6

# 1) 健康检查：诊断信号与覆盖前沿（不需真值）
python3 tools/pool_forecast.py diagnose

# 2) 冒烟：对当前唯一有真值批次做核验（应 rc=0）
sh sh/run.sh verify -p 258-267 ; echo "rc=$?"

# 3) 版本并排看预测质量（应 rc=0）
sh sh/run.sh compare -p 258-267
```

### 11.2 直观看「回流重训联动」——`sh sh/run.sh reflow -p 258-267` 操作指引

**目的**：直观看清「命中率 ↑ 与码量 ↓ 如何并进」——同一根杠杆（排序质量）的两端。

```bash
cd /Users/leon/ai/auto/opencode-sdk/m6
sh sh/run.sh reflow -p 258-267
```

**看哪几行（按重要性排序）**：

1. `== 重校准: 目标覆盖 -> 所需最小池码量(Fused) ==`
   - 形如 `目标90%: 16码 -> 16码`、`目标80%: 11码 -> 13码`。
   - **前 = 只有 208–257 训练时**达到目标覆盖所需码量；**后 = 加入 258–267 真值回流后**所需码量。
   - 「后 < 前」⇒ 排序变准，同覆盖更省码（码量↓）；「后 > 前」⇒ 本批漂移，需警惕。
2. `== 档位汇总 ==`：`冻结 x/10`（预测时视角）→ `在线 y/10`（回流后）逐档命中。
3. `== 失败→成功 归因 ==`：若有 `↑`，会打印命中码名次 `rf→ro` 及 `ztotal/LR` 名次变化——这是「回流把命中码补进该档位」的直接证据。
4. `== 回流重训结果: 参考覆盖率(走查, 含新样本) ==`：每档 覆盖率 前→后。

**本次基线读数（✅ 2027-01-01）**：四档位冻结=在线（无翻转），覆盖 50/60/70/90%；重校准 目标90% 稳定在 16 码；目标80% 由 11→13 码（本批样本使 80% 更保守）。

### 11.3 数据续接（把预测闭环起来）

```bash
# a) 为尚无真值的批次生成/补齐标签模板
sh sh/run.sh preflow -p 368-377

# b) 开奖后，编辑 logs/368-377.conf，把 "# 368:?" 改为 "368:<真实码>"（去掉行首 "# "）
#    注意：必须是真实 "期号:码" 行，纯注释会被判为无真值

# c) 回流 + 核验 + 追踪
sh sh/run.sh verify -p 368-377   # 需 368 之前已有更早批次真值
sh sh/run.sh reflow -p 368-377
sh sh/run.sh trace  -p 368-377
```

### 11.4 改东西之前先确认

- 确认改动**不放宽「无泄漏」约束**（§4.1）。
- 确认没有破坏「号码按分数降序显示」（§7 对照表）。
- 确认 `-v` 仍只是**标签截断**，不是算法分支（§4.4）。
- 双入口问题：新工作只用 `sh/run.sh`。

### 11.5 下一步路线（建议）

1. **补锁定**：对 `368-377` 等未锁定批次跑 `sh sh/run.sh predict -p A-B -v 258-267`，让 `compare` 覆盖全部批次。
2. **回填真值**：按 §11.3 逐批回填 conf，形成滚动回流。
3. **建版本基线**：建议 `git init` + 首次提交，之后每次回流/调参留痕（现无版本管理）。
4. **文档对齐**：把 `SKILL.md` 示例改为 `sh sh/run.sh ...`，消除 §2.4 漂移。

---

## 12. 术语表与文档索引

| 术语 | 含义 |
|---|---|
| 命中码 | 该期真实开奖号（1–49） |
| 杀码名次 | 某方法对某号码的排名，越小越"该杀" |
| 池 / 档位 | 候选号码集合；四档位 = 精简2 / 推荐5 / 保守10 / 保底15 码 |
| 覆盖-码量 | `C(k)=P(命中码名次≤k)`；保形校准求 `k=C⁻¹(目标覆盖)` |
| 走查 | walk-forward，只用 `<t` 数据评估 t（无泄漏） |
| 回流 | 新批次真值并入训练集 → 重训/重校准 |
| 版本 `-v A-B` | **标签快照锁定到 B 期**（非算法分支） |
| Fused(w) | 名次空间融合 `w*rank_LR+(1-w)*rank_ztotal` |

| 文档 | 位置 | 用途 |
|---|---|---|
| 本交接文档 | `docs/handover/HANDOVER-P7-2027-01-01-lottery-pool-forecast.md` | 全盘接手 |
| SKILL.md | `.trae/skills/lottery-pool-forecast/SKILL.md` | 技能触发与速用（示例有漂移，见 §2.4） |
| design.md | `.trae/skills/lottery-pool-forecast/references/design.md` | 方法论与 258–267 验证 |

> 基于 2027-01-01 工作区快照编写；改动后请同步更新 §2.4（漂移）与 §10（风险）。

---

## 附录：给新 Agent / 新对话的「续接提示词」

把下面整段复制给新窗口即可零上下文接手：

```text
你在 /Users/leon/ai/auto/opencode-sdk/m6 接手一个「命中码候选池预测」小工程（非 git、纯 Python 无依赖）。
先读交接文档：docs/handover/HANDOVER-P7-2027-01-01-lottery-pool-forecast.md，
再读引擎 tools/pool_forecast.py 与入口 sh/run.sh（唯一推荐入口）、sh/run_round.sh。

背景：从历史「杀码」名次数据，用走查+保形校准，预测某期最可能开奖的最小号码池，
四档位 = 精简2/推荐5/保守10/保底15；小池用 LR(ztotal,total)，大池用 Fused(w=0.5)。
铁律：绝不用被预测期及其之后的标签训练/校准（无泄漏）。

请按顺序做，每步跑完贴关键输出：
1) python3 tools/pool_forecast.py diagnose
2) sh sh/run.sh verify  -p 258-267
3) sh sh/run.sh compare -p 258-267
4) 重点：sh sh/run.sh reflow -p 258-267 —— 解释「重校准: 目标覆盖->所需最小池码量」前→后、
   「档位汇总 冻结->在线」、「失败→成功 归因」，说明命中率↑与码量↓为何是同一杠杆（k=分位数校准）。

然后给我：当前唯一有真值批次是 258-267（其余 conf 是待填模板）的续接计划：
- 对 368-377 等未锁定批次补 predict -v 258-267 以让 compare 覆盖全部；
- 按 §11.3 回填真值 → verify/reflow/trace 的滚动回流流程；
- 指出文档里仍存在的漂移（SKILL.md 示例路径、tools/run.sh 与 sh/run.sh 默认不一致）。

约束：不要放宽无泄漏；不要为「码少」直接改 k；-v 只是标签截断不是算法分支；
新工作只用 sh/run.sh。不确定就先跑命令取证，再下结论。
```
