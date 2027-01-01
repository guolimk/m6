#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
命中码候选池预测引擎 —— 基线版 (P0 解析 / P1 特征 / P2 信号检验 / P4 保形校准 / P6 走查回测)

设计要点:
  - "杀码"语义: 排名越靠前 = 越该被杀(越不可能开奖)。命中码偏向"少被杀"的一端。
  - 保形校准: 用历史命中码的"打分明次"分位数, 求满足目标覆盖率的最小池码量 k。
  - 走查回测(walk-forward): 只用 t 之前的数据定权重, 预测 t, 给出诚实的覆盖-码量曲线。
  - 自适应双模: 精简模式(小池) / 保守模式(高覆盖大池)。

用法:
  python3 pool_forecast.py diagnose                       # 训练期信号诊断 + 覆盖-码量前沿
  python3 pool_forecast.py backtest                       # 走查回测(诚实评估)
  python3 pool_forecast.py predict --log ../logs/258-267.log --start 258 --end 267
"""
import re
import sys
import math
import argparse
import statistics as st
from collections import defaultdict, deque
from pathlib import Path

N = 49
HERE = Path(__file__).resolve().parent
LOGS = HERE.parent / "logs"

# ---------------------------------------------------------------- P0 解析
def parse_conf(path):
    """period_hl.conf -> {期号: 命中码}"""
    labels = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        p, v = s.split(":")
        labels[int(p)] = int(v)
    return labels


def parse_yaml(path):
    """208-257.yaml -> {期号: {方法: [按名次排列的49码]}}"""
    text = Path(path).read_text(encoding="utf-8")
    blocks = re.findall(
        r'"(\d+)_stats/cal/alllest/([^."]+)\.sh\|杀\|号码":\s*\n\s*dimValue:\s*"([^"]+)"',
        text,
    )
    feats = defaultdict(dict)
    for p, m, dv in blocks:
        feats[int(p)][m] = [int(x) for x in dv.split(",")]
    return feats


def parse_log(path):
    """258-267.log -> {期号: {方法: [按名次排列的49码]}}"""
    feats = defaultdict(dict)
    tag_re = re.compile(r"(\d+)_stats/cal/alllest/([^\s(]+)\(杀\)\s*$")
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    for ln in lines:
        m = tag_re.search(ln.strip())
        if not m:
            continue
        period = int(m.group(1))
        method = m.group(2)
        nums = [int(x) for x in ln.strip()[: m.start()].split()]
        if len(nums) != N:
            continue
        feats[period][method] = nums
    return feats


def parse_features(path):
    """自动识别特征文件格式: 含 dimValue 视为 yaml, 否则视为 log。两种格式均可。"""
    text = Path(path).read_text(encoding="utf-8")
    return parse_yaml(path) if "dimValue" in text else parse_log(path)


# ---------------------------------------------------------------- P1 特征
def rankmap(nums):
    """按名次序列 -> {码: 名次(1..49)}"""
    return {n: i + 1 for i, n in enumerate(nums)}


def methods_of(feats):
    return sorted({m for d in feats.values() for m in d})


# ---------------------------------------------------------------- P2 信号检验
def method_stats(feats, labels, periods):
    """逐方法: 命中码名次分布 + 与"是否命中"的互信息(MI, 2x2)。"""
    out = {}
    for m in methods_of(feats):
        wr = [rankmap(feats[p][m])[labels[p]] for p in periods]
        # MI(rank>24.5 ; is_winner) 基于全 (期,码) 组合
        a = b = c = d = 0
        for p in periods:
            rm = rankmap(feats[p][m])
            y = labels[p]
            for n in range(1, N + 1):
                hi = rm[n] > 24.5
                win = (n == y)
                if hi and win: a += 1
                elif hi and not win: b += 1
                elif (not hi) and win: c += 1
                else: d += 1
        tot = a + b + c + d
        def L(x, t): return 0.0 if x == 0 or t == 0 else x * math.log(x / t)
        ph = (a + b) / tot; pw = (a + c) / tot
        mi = 0.0
        if a: mi += L(a, tot * ph * pw)
        if b: mi += L(b, tot * ph * (1 - pw))
        if c: mi += L(c, tot * (1 - ph) * pw)
        if d: mi += L(d, tot * (1 - ph) * (1 - pw))
        mi /= tot
        out[m] = {
            "mean_rank": st.mean(wr),
            "median_rank": st.median(wr),
            "kept_half_ratio": sum(1 for x in wr if x > 24.5) / len(wr),
            "mi": mi,
        }
    return out


def fit_weights(feats, labels, periods, mode="mi"):
    """用训练期估计方法权重(>0)。mode: mi | reliability | uniform"""
    ms = methods_of(feats)
    stats = method_stats(feats, labels, periods)
    if mode == "uniform":
        return {m: 1.0 for m in ms}
    if mode == "reliability":
        return {m: max(0.05, (stats[m]["mean_rank"] - 24.5) / 24.5) for m in ms}
    # mi: 归一到均值1, 再保底
    mis = {m: stats[m]["mi"] for m in ms}
    mu = st.mean(mis.values()) or 1.0
    return {m: max(0.05, mis[m] / mu) for m in ms}


# ---------------------------------------------------------------- P3 打分
def score_period(row, weights, mode="weighted"):
    """row: {方法: [名次序列]} -> {码: 分数(越大越可能开)}"""
    ms = [m for m in row if row[m]]
    if mode == "ztotal":
        r = rankmap(row["ztotal"])
        return {n: float(r[n]) for n in r}
    s = {n: 0.0 for n in range(1, N + 1)}
    for m in ms:
        w = weights.get(m, 1.0)
        r = rankmap(row[m])
        for n in range(1, N + 1):
            s[n] += w * r[n]
    return s


def ordered(score):
    """按分数从高到低 -> 码的排序列表"""
    return sorted(range(1, N + 1), key=lambda n: -score[n])


# ---------------------------------------------------------------- P4 校准
def calibrate_k(score_ranks, targets):
    """给定一批"命中码的打分名次", 求每个目标覆盖率所需的最小池码量 k。"""
    res = {}
    for t in targets:
        k = 1
        while k <= N and sum(1 for r in score_ranks if r <= k) / len(score_ranks) < t:
            k += 1
        res[t] = k
    return res


# ---------------------------------------------------------------- P6 走查回测
def walk_forward(feats, labels, mode="weighted", weight_mode="mi", min_train=25):
    """滚动原点: 只用 t 之前数据定权重, 预测 t, 记录命中码打分名次。"""
    periods = sorted(p for p in feats if p in labels)
    recs = []  # (期号, 命中码打分明次, 池大小=名次)
    for i, t in enumerate(periods):
        train = periods[:i]
        if len(train) < min_train:
            continue
        w = fit_weights(feats, labels, train, weight_mode)
        sc = score_period(feats[t], w, mode)
        r = ordered(sc).index(labels[t]) + 1
        recs.append((t, r))
    return recs


# ---------------------------------------------------------------- 报告
def report_frontier(recs, title):
    ranks = [r for _, r in recs]
    print(f"\n== {title}  (n={len(recs)} 期) ==")
    print("  池码量 k : " + "  ".join(f"{k:>4d}" for k in (1, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25, 30, 40)))
    cov = [sum(1 for r in ranks if r <= k) / len(ranks) for k in (1, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25, 30, 40)]
    print("  覆盖率   : " + "  ".join(f"{c:>4.0%}" for c in cov))
    print(f"  平均打分明次: {st.mean(ranks):.1f}  中位: {st.median(ranks):.0f}")
    return ranks


def cmd_diagnose(args):
    labels = parse_conf(args.conf)
    train = parse_features(args.train)
    periods = sorted(p for p in train if p in labels)
    print(f"训练期: {periods[0]}-{periods[-1]}  共 {len(periods)} 期  方法: {methods_of(train)}")

    print("\n== P2 逐方法信号 (kept_half_ratio=命中码落在'少被杀'半区比例, 随机=50%) ==")
    stats = method_stats(train, labels, periods)
    for m in sorted(stats, key=lambda x: -stats[x]["mi"]):
        s = stats[m]
        print(f"  {m:10s} 平均名次{s['mean_rank']:5.1f}  半区占比{s['kept_half_ratio']:4.0%}  MI={s['mi']:.4f}")

    for wm in ("uniform", "reliability", "mi"):
        recs = [(p, ordered(score_period(train[p], fit_weights(train, labels, periods, wm), "weighted")).index(labels[p]) + 1) for p in periods]
        report_frontier(recs, f"全样本 加权(mode={wm})")
    recs = [(p, ordered(score_period(train[p], {}, "ztotal")).index(labels[p]) + 1) for p in periods]
    rank_zt = report_frontier(recs, "全样本 单方法 ztotal")


def cmd_backtest(args):
    labels = parse_conf(args.conf)
    train = parse_features(args.train)
    for mode, wm in (("ztotal", "uniform"), ("weighted", "mi"), ("weighted", "reliability")):
        recs = walk_forward(train, labels, mode, wm, args.min_train)
        tag = "ztotal" if mode == "ztotal" else f"weighted({wm})"
        report_frontier(recs, f"走查回测 {tag}")


def cmd_predict(args):
    train = parse_features(args.train)
    labels = parse_conf(args.conf)
    # 在线迭代: 把已回流的新期(特征+标签)并入训练集, 再预测未来期
    if args.extra_train:
        train = merge_feats(train, parse_features(args.extra_train))
    if args.extra_labels:
        labels = {**labels, **parse_conf(args.extra_labels)}
    periods = sorted(p for p in train if p in labels)
    test = parse_features(args.log)
    if not test:
        print(f"待测特征为空: {args.log}", file=sys.stderr)
        return 2
    if args.start is None:
        args.start = min(test)
    if args.end is None:
        args.end = max(test)
    allf = merge_feats(train, test)
    cache = build_feature_cache(train)
    cache_all = build_feature_cache(allf)
    mlist = [m.strip() for m in args.method_list.split(",")] if args.method_list else ["ztotal", "total"]

    def seq_for(p, spec):
        know = [q for q in periods if q < p]     # 只用 <p 的已知期; 无更早批次时对自身走查(无泄漏)
        return _score_live(allf, labels, cache_all, p, know, spec)[0] if know else None

    # 四档位: 精简(2) 推荐(5) 保守(10) 保底(15)。小池用 LR(命中密度高), 大池用融合(覆盖更稳)。
    spec_lr, spec_fu = ("lr", mlist), ("fused", args.fuse_w)
    tiers = [int(x) for x in args.tiers.split(",")]
    names = {2: "精简", 5: "推荐", 10: "保守", 15: "保底"}
    ranks_lr = [r for _, r in wf_records(train, labels, cache, spec_lr, args.min_train)]
    ranks_fu = [r for _, r in wf_records(train, labels, cache, spec_fu, args.min_train)]
    def cov(ranks, k): return sum(1 for r in ranks if r <= k) / len(ranks)
    ref = "  ".join(f"{names.get(k, str(k))}{k}码="
                   f"{cov(ranks_lr if k < 15 else ranks_fu, k):.0%}" for k in tiers)
    print(f"四档位模型: 小池=LR({','.join(mlist)}), 大池=Fused(w={args.fuse_w})  (基线走查 n={len(ranks_lr)})")
    print(f"  参考覆盖率: {ref}")

    print(f"\n待测期 {args.start}-{args.end} 四档位预测:")
    for p in range(args.start, args.end + 1):
        if p not in test:
            continue
        seq_lr = seq_for(p, spec_lr)
        seq_fu = seq_for(p, spec_fu)
        if seq_lr is None:
            print(f"  期{p}: 无更早已知期, 跳过(该批最早期)")
            continue
        print(f"  期{p}:")
        for k in tiers:
            seq = seq_fu if k >= 15 else seq_lr
            print(f"    {names.get(k, str(k)):>2s}({k:2d}码): {' '.join(f'{n:2d}' for n in seq[:k])}")


# ================================================================ compare 版本并排
RED = "\033[31m"
RST = "\033[0m"


def _hl(n, y):
    """号码单元格(宽2); 若等于真值则红色高亮。"""
    s = f"{n:2d}"
    return f"{RED}{s}{RST}" if (y is not None and n == y) else s


def _compact_block(vname, v_end, seq_lr, seq_fu, tiers, y):
    """建议行=前 n-1 档(取 LR 序列, 后档去重) | 保底行=末档(取融合序列)。"""
    head, last = tiers[:-1], tiers[-1]
    seen, segs = set(), []
    for k in head:
        seg = []
        for n in seq_lr[:k]:
            if n not in seen:
                seen.add(n)
                seg.append(n)
        segs.append(seg)
    seg_txt = " | ".join(" ".join(_hl(n, y) for n in seg) for seg in segs)
    return "\n".join([
        f"    ▸ 版本 {vname} (训练≤{v_end}期)",
        f"    建议({head[-1]}码): {seg_txt} | ",
        f"    保底({last}码): " + " ".join(_hl(n, y) for n in seq_fu[:last]),
    ])


def cmd_compare(args):
    """各版本并排: 对同一目标逐版本重算四档位, 两行紧凑显示并高亮真实命中。"""
    base_labels = parse_conf(args.conf)
    base_feats = parse_features(args.train)
    test_feats = parse_features(args.log)
    if not test_feats:
        print(f"待测特征为空: {args.log}", file=sys.stderr)
        return 2
    all_feats = merge_feats(base_feats, test_feats)
    all_labels = dict(base_labels)
    gt = {}
    if args.new_labels and Path(args.new_labels).exists():
        try:
            gt = parse_conf(args.new_labels)
        except Exception:
            gt = {}
    versions = [v for v in (args.versions or "").replace(",", " ").split() if v]
    if not versions:
        print("未指定版本(--versions)", file=sys.stderr)
        return 2
    versions.sort(key=lambda v: int(v.split("-")[1]))
    if args.start is None:
        args.start = min(test_feats)
    if args.end is None:
        args.end = max(test_feats)
    cache_all = build_feature_cache(all_feats)
    mlist = [m.strip() for m in args.method_list.split(",")] if args.method_list else ["ztotal", "total"]
    spec_lr, spec_fu = ("lr", mlist), ("fused", args.fuse_w)
    tiers = [int(x) for x in args.tiers.split(",")]

    print(f"版本并排对比  目标 {args.start}-{args.end}   版本: {', '.join(versions)}")
    for p in range(args.start, args.end + 1):
        if p not in test_feats:
            continue
        print(f"  期{p}:")
        for v in versions:
            v_end = int(v.split("-")[1])
            known = [q for q in all_labels if q < p and q <= v_end]
            if not known:
                print(f"    ▸ 版本 {v}: 无可用训练期(<={v_end}), 跳过")
                continue
            seq_lr = _score_live(all_feats, all_labels, cache_all, p, known, spec_lr)[0]
            seq_fu = _score_live(all_feats, all_labels, cache_all, p, known, spec_fu)[0]
            print(_compact_block(v, v_end, seq_lr, seq_fu, tiers, gt.get(p)))
    return 0


# ================================================================ P3 打分层
# 去冗余 + 学习式加权: 归一化名次特征 -> 逻辑回归(点式, 类平衡, L2), 走查中与 ztotal 基线 PK, 不胜则自动回退。
def build_feature_cache(feats):
    """{期: {码: {方法: 归一化名次}}}  一次算好, 供 LR 复用"""
    cache = {}
    for p, row in feats.items():
        rms = {m: rankmap(row[m]) for m in row}
        cache[p] = {n: {m: rms[m][n] / N for m in row} for n in range(1, N + 1)}
    return cache


def train_logistic(cache, labels, periods, mlist, epochs=60, lr=0.4, l2=0.02):
    X, y = [], []
    for p in periods:
        for n in range(1, N + 1):
            X.append([cache[p][n][m] for m in mlist])
            y.append(1.0 if n == labels[p] else 0.0)
    d = len(mlist)
    mean = [st.mean([x[j] for x in X]) for j in range(d)]
    std = [(st.pstdev([x[j] for x in X]) or 1.0) for j in range(d)]
    Z = [[(x[j] - mean[j]) / std[j] for j in range(d)] for x in X]
    npos = sum(y); pw = ((len(y) - npos) / npos) if npos else 1.0   # 类平衡
    th = [0.0] * (d + 1)                                            # 末位=偏置
    m = len(Z)
    for _ in range(epochs):
        g = [0.0] * (d + 1)
        for zi, yi in zip(Z, y):
            s = th[d] + sum(th[j] * zi[j] for j in range(d))
            p = 1 / (1 + math.exp(-max(-30.0, min(30.0, s))))
            err = (p - yi) * (pw if yi > 0.5 else 1.0)
            for j in range(d):
                g[j] += err * zi[j]
            g[d] += err
        for j in range(d):
            th[j] -= lr * (g[j] / m + l2 * th[j])
        th[d] -= lr * (g[d] / m)
    return {"theta": th, "mean": mean, "std": std, "mlist": mlist}


def lr_score(featrow, model):
    """featrow: {码: {方法: 归一化名次}}"""
    th, mean, std, mlist = model["theta"], model["mean"], model["std"], model["mlist"]
    d = len(mlist)
    out = {}
    for n in range(1, N + 1):
        z = [(featrow[n][m] - mean[j]) / std[j] for j, m in enumerate(mlist)]
        out[n] = th[d] + sum(th[j] * z[j] for j in range(d))
    return out


# 融合(portfolio)配方: 名次空间混合 LR 与 ztotal, 兼顾"小池命中"与"高覆盖"两种诉求
FUSED_MLIST = ["ztotal", "total"]


def _fuse_seq(feats, labels, cache, t, train, w):
    """w=LR 权重 (0=纯 ztotal, 1=纯 LR)。返回升序序列(越靠前越可能开)。"""
    slr = ordered(lr_score(cache[t], train_logistic(cache, labels, train, FUSED_MLIST)))
    sz = ordered(score_period(feats[t], {}, "ztotal"))
    rlr = {n: i + 1 for i, n in enumerate(slr)}
    rz = {n: i + 1 for i, n in enumerate(sz)}
    s = {n: w * rlr[n] + (1 - w) * rz[n] for n in range(1, N + 1)}
    return sorted(range(1, N + 1), key=lambda n: s[n])


def wf_records(feats, labels, cache, spec, min_train):
    """通用走查: spec=('ztotal',None)|('weighted',模式)|('lr',方法列表)|('fused',w)。返回 [(期,命中码名次)]"""
    periods = sorted(p for p in feats if p in labels)
    kind, param = spec
    recs = []
    for i, t in enumerate(periods):
        train = periods[:i]
        if len(train) < min_train:
            continue
        if kind == "ztotal":
            seq = ordered(score_period(feats[t], {}, "ztotal"))
        elif kind == "weighted":
            seq = ordered(score_period(feats[t], fit_weights(feats, labels, train, param), "weighted"))
        elif kind == "fused":
            seq = _fuse_seq(feats, labels, cache, t, train, float(param))
        else:
            seq = ordered(lr_score(cache[t], train_logistic(cache, labels, train, param)))
        recs.append((t, seq.index(labels[t]) + 1))
    return recs


def select_methods(feats, labels, cache, min_train=25, budget=15, max_pick=5):
    """贪心前向选择: 以走查 @budget 覆盖率为目标, 去冗余。返回 (选中方法, 选择过程)"""
    cand = methods_of(feats)
    chosen, trace = [], []
    best = -1.0
    while len(chosen) < max_pick and len(chosen) < len(cand):
        trial = None
        for m in cand:
            if m in chosen:
                continue
            recs = wf_records(feats, labels, cache, ("lr", chosen + [m]), min_train)
            cov = sum(1 for _, r in recs if r <= budget) / len(recs)
            if trial is None or cov > trial[1]:
                trial = (m, cov)
        if trial is None or trial[1] <= best + 1e-9:
            break
        chosen.append(trial[0]); best = trial[1]
        trace.append((list(chosen), trial[1]))
    return chosen, trace


def cmd_select(args):
    labels = parse_conf(args.conf)
    train = parse_features(args.train)
    cache = build_feature_cache(train)
    print(f"贪心去冗余选择 (目标=走查@{args.budget}覆盖, min_train={args.min_train}):")
    chosen, trace = select_methods(train, labels, cache, args.min_train, args.budget)
    for sub, cov in trace:
        print(f"  + {sub[-1]:10s} -> 选中 {sub}  走查@{args.budget}={cov:.0%}")
    print(f"\n最终方法集: {chosen}")
    recs = wf_records(train, labels, cache, ("lr", chosen), args.min_train)
    report_frontier(recs, f"P3 LR(去冗余) 走查")
    zrecs = wf_records(train, labels, cache, ("ztotal", None), args.min_train)
    rz = report_frontier(zrecs, "基线 ztotal 走查")
    # 自动回退判定
    def cov_at(recs, k): return sum(1 for _, r in recs if r <= k) / len(recs)
    win = sum(1 for k in (5, 10, 15, 20) if cov_at(recs, k) > cov_at(zrecs, k))
    print(f"\n【自动回退判定】在 k=5/10/15/20 中 LR 优于 ztotal 的档位: {win}/4  -> "
          + ("采纳 LR" if win >= 2 else "回退 ztotal(基线更强)"))


# ================================================================ P5 自适应层
def wf_scores(feats, labels, cache, spec, min_train):
    """走查并产出每期 (期, 排序序列, 分数字典), 供自适应控制器使用"""
    periods = sorted(p for p in feats if p in labels)
    kind, param = spec
    for i, t in enumerate(periods):
        train = periods[:i]
        if len(train) < min_train:
            continue
        if kind == "ztotal":
            sc = score_period(feats[t], {}, "ztotal")
        elif kind == "weighted":
            sc = score_period(feats[t], fit_weights(feats, labels, train, param), "weighted")
        else:
            sc = lr_score(cache[t], train_logistic(cache, labels, train, param))
        yield t, ordered(sc), sc


def run_adaptive(feats, labels, spec, min_train, target=0.90, W=8, slack=0.05, margin_thr=0.0):
    """自适应池大小 + 漂移回滚。
    返回 (adaptive_recs, static_recs); 记录 (期, 采用池大小k, 命中码名次)。"""
    seqs = list(wf_scores(feats, labels, build_feature_cache(feats), spec, min_train))
    # 静态基线: 用前 W 期(同一模型)标定一个固定 k, 之后保持不变
    W0 = min(W, len(seqs))
    init_ranks = [seq.index(labels[t]) + 1 for t, seq, _ in seqs[:W0]]
    k_static = calibrate_k(init_ranks, [target])[target]
    static_recs = [(t, k_static, seq.index(labels[t]) + 1) for t, seq, _ in seqs]

    adaptive_recs = []
    recent = deque(maxlen=W)
    k = k_static
    for t, seq, sc in seqs:
        if len(recent) >= max(3, W // 2):                    # 漂移回滚控制器
            cov = sum(1 for r in recent if r <= k) / len(recent)
            if cov < target:
                k = min(N, k + 1)                            # 命中不足 -> 扩池
            elif cov > target + slack:
                k = max(1, k - 1)                            # 命中富余 -> 收池
        if margin_thr > 0 and k < N:                         # (可选)margin 不足 -> 扩 1 码
            gap = sc[seq[k - 1]] - sc[seq[k]]
            sd = st.pstdev(list(sc.values())) or 1.0
            if gap / sd < margin_thr:
                k = min(N, k + 1)
        winner_rank = seq.index(labels[t]) + 1
        adaptive_recs.append((t, k, winner_rank))
        recent.append(winner_rank)
    return adaptive_recs, static_recs


def cmd_adaptive(args):
    labels = parse_conf(args.conf)
    train = parse_features(args.train)
    if args.method_list:
        spec = ("lr", [m.strip() for m in args.method_list.split(",")])
        tag = f"LR({args.method_list})"
    else:
        spec, tag = ("ztotal", None), "ztotal"
    print(f"打分模型: {tag}")
    for target in (0.80, 0.90, 0.95):
        ad, sc = run_adaptive(train, labels, spec, args.min_train, target=target)
        def rep(recs):
            cov = sum(1 for _, k, r in recs if r <= k) / len(recs)
            size = st.mean([k for _, k, _ in recs])
            return cov, size
        ac, asz = rep(ad); scov, ssz = rep(sc)
        print(f"  目标覆盖={target:.0%}  静态k={sc[0][1]:2d}码: 覆盖{scov:.0%}/均码{ssz:4.1f}"
              f"   ->   自适应: 覆盖{ac:.0%}/均码{asz:4.1f}   (n={len(ad)})")
    ad, _ = run_adaptive(train, labels, spec, args.min_train, target=0.90)
    print("  自适应逐期(目标90%): " + "  ".join(f"{t}:k{k}{'✓' if r <= k else '✗'}" for t, k, r in ad))


# ================================================================ P7 在线迭代
# 真实开奖回流 -> 自动核验(命中/名次/覆盖) -> 更新(重训+重校准) -> 回滚(漂移/模型退化)
def merge_feats(*dicts):
    """合并多个 {期: {方法: [49码]}}"""
    out = {}
    for d in dicts:
        for p, row in d.items():
            out.setdefault(p, {}).update(row)
    return out


def _calib_k(all_feats, all_labels, base_periods, spec, min_train, target):
    """用基线期走查结果求目标覆盖所需池码量 k, 返回 (k, 走查名次列表)"""
    bf = {p: all_feats[p] for p in base_periods}
    ranks = [r for _, r in wf_records(bf, all_labels, build_feature_cache(bf), spec, min_train)]
    return calibrate_k(ranks, [target])[target], ranks


def _score_live(all_feats, all_labels, cache_all, t, known, spec):
    """用 <t 的已知标签对期 t 打分 -> (排序序列, 分数字典)。模拟真实实时预测。"""
    kind, param = spec
    if kind == "ztotal":
        sc = score_period(all_feats[t], {}, "ztotal")
        return ordered(sc), sc
    if kind == "weighted":
        sc = score_period(all_feats[t], fit_weights(all_feats, all_labels, known, param), "weighted")
        return ordered(sc), sc
    if kind == "fused":
        seq = _fuse_seq(all_feats, all_labels, cache_all, t, known, float(param))
        rsk = {n: -(i + 1) for i, n in enumerate(seq)}   # 名次越高分越高(仅供 margin 逻辑)
        return seq, rsk
    sc = lr_score(cache_all[t], train_logistic(cache_all, all_labels, known, param))
    return ordered(sc), sc


def online_adaptive(all_feats, all_labels, cache_all, test_periods, spec, k0, target, W, slack=0.05):
    """在线漂移控制: 逐期依据近 W 期覆盖反馈扩/收池。返回 [(期, 采用k, 命中码名次)]"""
    recs, recent = [], deque(maxlen=W)
    k = k0
    for t in sorted(test_periods):
        if len(recent) >= max(3, W // 2):
            c = sum(1 for r in recent if r <= k) / len(recent)
            if c < target:
                k = min(N, k + 1)
            elif c > target + slack:
                k = max(1, k - 1)
        known = sorted(p for p in all_labels if p < t)
        seq, _ = _score_live(all_feats, all_labels, cache_all, t, known, spec)
        r = seq.index(all_labels[t]) + 1
        recs.append((t, k, r)); recent.append(r)
    return recs


def cmd_verify(args):
    """P7 主流程: 候选对照 + 在线回流核验 + 调优配方(dual) + 自适应池 + 回滚判定"""
    base_labels = parse_conf(args.conf)
    new_labels = parse_conf(args.new_labels)
    base_feats = parse_features(args.train)
    test_feats = parse_features(args.log)
    all_feats = merge_feats(base_feats, test_feats)
    all_labels = {**base_labels, **new_labels}

    test_periods = sorted(p for p in new_labels if p in all_feats)
    if not test_periods:
        print("待测期为空(标签与特征不匹配)", file=sys.stderr)
        return 2
    first = test_periods[0]
    base_periods = sorted(p for p in base_labels if p < first)
    if not base_periods:
        print(f"基线期为空: {first} 之前没有更早批次, 无法在线核验。", file=sys.stderr)
        print("请对含更早批次的新区间运行, 例如: sh run.sh verify -p 258-267", file=sys.stderr)
        return 2
    cache_all = build_feature_cache(all_feats)
    n = len(test_periods)
    mlist = [m.strip() for m in args.method_list.split(",")]

    print(f"基线期={base_periods[0]}-{base_periods[-1]}({len(base_periods)}期)"
          f"   待测期={first}-{test_periods[-1]}({n}期)")

    # 候选对照: 在线逐期命中名次 (每期只用 <该期 的已开奖标签)
    lr_tag = f"LR({args.method_list})"
    fused_tag = f"Fused(w={args.fuse_w})"
    cands = {"ztotal": ("ztotal", None), lr_tag: ("lr", mlist), fused_tag: ("fused", args.fuse_w)}
    KS = [1, 2, 3, 5, 8, 10, 12, 15, 16, 20]
    print("\n== 候选对照: 在线逐期命中名次 (真实实时场景) ==")
    print(f"{'模型':>20s}" + "".join(f"{('k='+str(k)):>6s}" for k in KS))
    online = {}
    for name, spec in cands.items():
        ranks = []
        for t in test_periods:
            known = [p for p in all_labels if p < t]
            seq, _ = _score_live(all_feats, all_labels, cache_all, t, known, spec)
            ranks.append(seq.index(all_labels[t]) + 1)
        online[name] = ranks
        print(f"{name:>20s}" + "".join(f"{sum(1 for r in ranks if r <= k)/n:>6.0%}" for k in KS))
    for name, ranks in online.items():
        print(f"    {name:>18s} 逐期名次: {ranks}")

    # 调优配方(dual): 精简=LR(小池命中), 保守=Fused(高覆盖)
    spec_c, spec_s = ("lr", mlist), ("fused", args.fuse_w)
    kc = _calib_k(all_feats, all_labels, base_periods, spec_c, args.min_train, 0.50)[0]
    ks = _calib_k(all_feats, all_labels, base_periods, spec_s, args.min_train, 0.90)[0]
    print(f"\n== 调优配方(dual) 校准(基线走查) ==  精简=LR@{kc}码   保守=Fused(w={args.fuse_w})@{ks}码")
    hc = hs = 0
    for t in test_periods:
        known = [p for p in all_labels if p < t]
        sc = _score_live(all_feats, all_labels, cache_all, t, known, spec_c)[0][:kc]
        ss = _score_live(all_feats, all_labels, cache_all, t, known, spec_s)[0][:ks]
        y = all_labels[t]
        a = y in sc; b = y in ss; hc += a; hs += b
        print(f"  期{t} 真值{y:2d}  精简[{' '.join(f'{x:2d}' for x in sc)}]{'✓' if a else '✗'}"
              f"  保守[{' '.join(f'{x:2d}' for x in ss)}]{'✓' if b else '✗'}")
    print(f"  dual 汇总: 精简 {hc}/{n}={hc/n:.0%}   保守 {hs}/{n}={hs/n:.0%}")

    # 自适应池(在线漂移控制)
    ad = online_adaptive(all_feats, all_labels, cache_all, test_periods, spec_s, ks, target=0.90, W=args.window)
    acov = sum(1 for _, k, r in ad if r <= k) / len(ad)
    asz = st.mean([k for _, k, _ in ad])
    print(f"\n== 自适应池(Fused 在线漂移控制, 目标90%, W={args.window}) ==")
    print("  " + "  ".join(f"{t}:k{k}{'✓' if r <= k else '✗'}" for t, k, r in ad))
    print(f"  覆盖 {acov:.0%} / 均码 {asz:.1f}")

    # P7 回滚判定
    fr, zr, lr = online[fused_tag], online["ztotal"], online[lr_tag]
    cov_f = sum(1 for r in fr if r <= ks) / n
    acts = []
    if cov_f < 0.90 - args.margin:
        acts.append(f"Fused 保守覆盖 {cov_f:.0%} < 目标90%-{args.margin:.0%} -> 扩池/提高目标")
    if sum(1 for r in zr if r <= ks) > sum(1 for r in fr if r <= ks):
        acts.append("ztotal 保守优于 Fused -> 回退基线 ztotal")
    print("\n【P7 回滚判定】" + ("无异常, 维持当前配方" if not acts else "触发 -> " + "; ".join(acts)))
    return 0 if not acts else 1


def _load_pools(args):
    """加载 base/prev/new 三层数据, 返回 (pool_feats, pool_labels, all_feats, all_labels)。
    pool = base + prev (预测时可用的历史); all = pool + new (新批次真值回流后)。"""
    base_labels = parse_conf(args.conf)
    base_feats = parse_features(args.train)
    prev_labels = parse_conf(args.extra_labels) if args.extra_labels and Path(args.extra_labels).exists() else {}
    prev_feats = parse_features(args.extra_train) if args.extra_train and Path(args.extra_train).exists() else {}
    new_labels = parse_conf(args.new_labels) if args.new_labels and Path(args.new_labels).exists() else {}
    new_feats = parse_features(args.log) if args.log and Path(args.log).exists() else {}
    pool_feats = merge_feats(base_feats, prev_feats)
    pool_labels = {**base_labels, **prev_labels}
    all_feats = merge_feats(pool_feats, new_feats)
    all_labels = {**pool_labels, **new_labels}
    return pool_feats, pool_labels, all_feats, all_labels


def _tier_meta(args):
    mlist = [m.strip() for m in args.method_list.split(",")]
    tiers = [int(x) for x in args.tiers.split(",")]
    names = {2: "精简", 5: "推荐", 10: "保守", 15: "保底"}
    def spec_for(k): return ("fused", args.fuse_w) if k >= 15 else ("lr", mlist)
    return mlist, tiers, names, spec_for


def cmd_reflow(args):
    """P7 回流重训 + 回流重验: 对比'预测时(冻结)'与'回流后(在线)'的档位命中,
    展示失败→成功归因、重训后覆盖率/重校准变化与经验总结。"""
    pool_feats, pool_labels, all_feats, all_labels = _load_pools(args)
    cache_all = build_feature_cache(all_feats)
    mlist, tiers, names, spec_for = _tier_meta(args)

    new_periods = sorted(p for p in all_labels if p in all_feats and p not in pool_labels)
    pool_periods = sorted(p for p in pool_labels if p in pool_feats)
    if not new_periods:
        print("没有可回流的新批次真值 (检查 --new-labels 是否含新期)", file=sys.stderr)
        return 2
    n = len(new_periods)
    print(f"回流重训: 基线 {pool_periods[0]}-{pool_periods[-1]}({len(pool_periods)}期)"
          f"  +  新批次 {new_periods[0]}-{new_periods[-1]}({n}期)")

    def seqs(t, known):
        return {k: _score_live(all_feats, all_labels, cache_all, t, known, spec_for(k))[0] for k in tiers}

    frozen, online = {}, {}
    for t in new_periods:
        frozen[t] = seqs(t, pool_periods)                                  # 预测时: 仅历史已知
        online[t] = seqs(t, [p for p in all_labels if p < t])              # 回流后: 批内先前已开奖

    print("\n== 回流重验: 冻结(预测时) -> 在线(回流后)  [✓命中 ✗未命中 ↑失败→成功 ↓成功→失败] ==")
    print(f"{'期':>5s} {'真值':>4s}  " + "  ".join(f"{names.get(k,str(k))+str(k):>6s}" for k in tiers))
    up, dn, stat = [], [], {k: [0, 0] for k in tiers}                      # [冻结命中, 在线命中]
    for t in new_periods:
        y = all_labels[t]; cells = []
        for k in tiers:
            f = y in frozen[t][k][:k]; o = y in online[t][k][:k]
            stat[k][0] += f; stat[k][1] += o
            if o and not f:
                cells.append("↑"); up.append((t, k))
            elif f and not o:
                cells.append("↓"); dn.append((t, k))
            else:
                cells.append("✓" if o else "✗")
        print(f"{t:>5d} {y:>4d}  " + "  ".join(f"{c:>6s}" for c in cells))

    print("\n== 档位汇总 ==")
    for k in tiers:
        f, o = stat[k]
        print(f"  {names.get(k,str(k))}({k:2d}码)  冻结 {f}/{n}={f/n:4.0%}  ->  在线 {o}/{n}={o/n:4.0%}")

    print("\n== 失败→成功 归因 ==")
    if not up:
        print("  本批无翻转 (回流未改变任何档位的命中结论)")
    for t, k in up:
        y = all_labels[t]
        rf, ro = frozen[t][k].index(y) + 1, online[t][k].index(y) + 1
        zr = ordered(score_period(all_feats[t], {}, "ztotal")).index(y) + 1
        rl0 = ordered(lr_score(cache_all[t], train_logistic(cache_all, all_labels, pool_periods, mlist))).index(y) + 1
        rl1 = ordered(lr_score(cache_all[t], train_logistic(cache_all, all_labels, [p for p in all_labels if p < t], mlist))).index(y) + 1
        print(f"  期{t} {names.get(k,str(k))}({k}码): 命中码{y} 名次 {rf}→{ro}"
              f"  [ztotal={zr}, LR {rl0}→{rl1}] ← 回流把命中码补入该档位")
    if dn:
        print("  成功→失败 翻转:")
        for t, k in dn:
            y = all_labels[t]
            print(f"    期{t} {names.get(k,str(k))}({k}码): 命中码{y} 名次 "
                  f"{frozen[t][k].index(y)+1}→{online[t][k].index(y)+1} (回流后反而移出)")

    print("\n== 回流重训结果: 参考覆盖率(走查, 含新样本) ==")
    c_before, c_after = build_feature_cache(pool_feats), build_feature_cache(all_feats)
    for k in tiers:
        spec = spec_for(k)
        rb = [r for _, r in wf_records(pool_feats, pool_labels, c_before, spec, args.min_train)]
        ra = [r for _, r in wf_records(all_feats, all_labels, c_after, spec, args.min_train)]
        cb = sum(1 for r in rb if r <= k) / max(1, len(rb))
        ca = sum(1 for r in ra if r <= k) / max(1, len(ra))
        print(f"  {names.get(k,str(k))}({k:2d}码): 重训前 {cb:5.0%}  ->  重训后 {ca:5.0%}")

    print("\n== 重校准: 目标覆盖 -> 所需最小池码量(Fused) ==")
    allp = sorted(p for p in all_labels if p in all_feats)
    for tgt in (0.50, 0.80, 0.90):
        kb, _ = _calib_k(pool_feats, pool_labels, pool_periods, ("fused", args.fuse_w), args.min_train, tgt)
        ka, _ = _calib_k(all_feats, all_labels, allp, ("fused", args.fuse_w), args.min_train, tgt)
        print(f"  目标{tgt:.0%}: {kb}码 -> {ka}码")

    print("\n== 经验总结 & 调整建议 ==")
    print(f"  · 本批 {n} 期: 失败→成功 {len(up)} 处, 成功→失败 {len(dn)} 处。")
    if up:
        cnt = {}
        for _, k in up:
            cnt[k] = cnt.get(k, 0) + 1
        top = sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))
        print("  · 受益档位: " + ", ".join(f"{names.get(k,str(k))}({k}码)×{c}" for k, c in top))
        print("  · 归因: 回流把'命中码名次'整体前移(见上方 LR 名次变化), 靠后样本被补进更大档位; 通常对 保守/保底 增益更明显。")
    if dn:
        print("  · 注意: 存在 成功→失败 翻转, 说明小样本漂移明显, 该批结论不宜直接固化。")
    print("  · 建议: 每批开奖后立即回流重训+重验; 若某档位持续失败, 按'重校准'放大该档位 k; "
          "若 成功→失败 增多, 触发 P7 回滚核查(verify 退出码非 0)。")
    return 0


def cmd_trace(args):
    """单期/区间追踪: 各模型名次、四档位命中情况、成功/失败路径与因素。
    --period 可为单期(如 261)或区间(如 258-267, 输出紧凑表)。"""
    pool_feats, pool_labels, all_feats, all_labels = _load_pools(args)
    cache_all = build_feature_cache(all_feats)
    mlist, tiers, names, spec_for = _tier_meta(args)

    spec = args.period
    if spec is None:
        print("需 --period 指定期号(如 261)或区间(如 258-267)", file=sys.stderr)
        return 2
    if "-" in str(spec):
        a, b = str(spec).split("-")
        periods = list(range(int(a), int(b) + 1))
    else:
        periods = [int(spec)]
    periods = [p for p in periods if p in all_feats and p in all_labels]
    if not periods:
        print("给定期号无特征或无真值", file=sys.stderr)
        return 2

    if args.mode == "frozen":
        def known_of(P): return [p for p in pool_labels if p < P]
    else:
        def known_of(P): return [p for p in all_labels if p < P]
    periods = [p for p in periods if known_of(p)]        # 打分层需要 <P 的已知期
    if not periods:
        print("给定期号缺少更早的已知期(无法打分)", file=sys.stderr)
        return 2

    # 区间模式: 紧凑逐期表
    if len(periods) > 1:
        print(f"== 区间追踪 {periods[0]}-{periods[-1]} (模式={args.mode}) ==  "
              f"[名次越小越可能开]")
        print(f"{'期':>5s} {'真值':>4s} {'ztotal':>7s} {'LR':>4s} {'Fused':>6s}   命中档位")
        for P in periods:
            y = all_labels[P]; known = known_of(P)
            rz = ordered(score_period(all_feats[P], {}, "ztotal")).index(y) + 1
            rl = ordered(lr_score(cache_all[P], train_logistic(cache_all, all_labels, known, mlist))).index(y) + 1
            rf = _fuse_seq(all_feats, all_labels, cache_all, P, known, args.fuse_w).index(y) + 1
            hits = [names.get(k, str(k)) for k in tiers
                    if y in _score_live(all_feats, all_labels, cache_all, P, known, spec_for(k))[0][:k]]
            print(f"{P:>5d} {y:>4d} {rz:>7d} {rl:>4d} {rf:>6d}   "
                  + ("/".join(hits) if hits else "全未命中"))
        return 0

    # 单期模式: 详细分析
    P = periods[0]
    y = all_labels[P]; known = known_of(P)
    print(f"== 期{P} 追踪 (模式={args.mode}, 已知<{P}: {len(known)}期) ==  命中码 = {y}")

    models = {
        "ztotal": ordered(score_period(all_feats[P], {}, "ztotal")),
        "LR": ordered(lr_score(cache_all[P], train_logistic(cache_all, all_labels, known, mlist))),
        "Fused": _fuse_seq(all_feats, all_labels, cache_all, P, known, args.fuse_w),
    }
    print("\n各模型下'命中码'名次 (越小越可能开):")
    for nm, seq in models.items():
        r = seq.index(y) + 1
        print(f"  {nm:8s}: 名次 {r:2d}  (需 {r:2d} 码池才命中)")
    min_r = min(seq.index(y) + 1 for seq in models.values())

    print("\n逐方法下'命中码'名次:")
    rm = {m: rankmap(all_feats[P][m])[y] for m in all_feats[P]}
    for m in sorted(rm, key=lambda x: rm[x]):
        print(f"  {m:14s}: {rm[m]:2d}")
    best = min(rm, key=lambda m: rm[m]); worst = max(rm, key=lambda m: rm[m])

    print("\n四档位预测集:")
    hit_tiers = []
    for k in tiers:
        seq, _ = _score_live(all_feats, all_labels, cache_all, P, known, spec_for(k))
        r = seq.index(y) + 1
        hit = r <= k
        if hit:
            hit_tiers.append(k)
        tail = "✓ 命中" if hit else f"✗ 差 {r - k} 位 (命中码名次{r})"
        print(f"  {names.get(k,str(k)):>2s}({k:2d}码): {' '.join(f'{n:2d}' for n in seq[:k])}  {tail}")

    print("\n路径与因素分析:")
    zr = models["ztotal"].index(y) + 1
    half = "少被杀半区(ztotal名次>24.5)" if zr > 24.5 else "被杀半区(ztotal名次<=24.5)"
    if hit_tiers:
        k0 = min(hit_tiers)
        smaller = ", ".join(f"{x}码" for x in tiers if x < k0) or "无更小档位"
        print(f"  ✓ 成功路径: 最小命中的档位 = {names.get(k0,str(k0))}({k0}码); 更小池({smaller})未覆盖。")
        print(f"    关键因素: 模型把命中码({y})压到最小名次 {min_r}, 落入 {k0} 码池内。")
    else:
        print(f"  ✗ 失败路径: 全部档位未命中; 命中码({y})最小名次 {min_r}, 需扩到 {min_r} 码。")
        print(f"    缺口: 最大档位(保底{max(tiers)}码)仍差 {min_r - max(tiers)} 位。")
    print(f"  因素: 最佳方法 {best}(名次{rm[best]}) 与最差方法 {worst}(名次{rm[worst]}) 名次跨度 {rm[worst]-rm[best]}; "
          f"命中码落在{half}; ztotal 名次 {zr}。")
    return 0


def _known_methods():
    """从已有特征文件推断方法清单, 用于生成 yaml 骨架; 无则回退默认 9 法。"""
    for name in ("208-257.yaml", "258-267.yaml", "268-277.yaml"):
        p = LOGS / name
        if p.exists():
            ms = methods_of(parse_yaml(p))
            if ms:
                return ms
    return ["kept0", "kill-KC", "kill-m", "kill-m-KC", "last0", "tops0", "total", "total0", "ztotal"]


def cmd_preflow(args):
    """预置新批次模板: 标签 A-B.conf 与特征 A-B.yaml 骨架(占位), 供后续人工回填。
    已存在的文件默认跳过(避免覆盖真实数据), 加 --force 才覆盖。"""
    a, b = args.start, args.end
    if a is None or b is None:
        print("需 --start/--end 指定批次区间", file=sys.stderr)
        return 2
    if not args.new_labels and not args.log:
        print("需指定 --new-labels 和/或 --log", file=sys.stderr)
        return 2

    wrote = []
    # 1) 标签模板
    if args.new_labels:
        p = Path(args.new_labels)
        if p.exists() and not args.force:
            print(f"[跳过] 标签文件已存在(加 --force 覆盖): {p}")
        else:
            lines = [
                "# 命中码标签模板 —— 开奖后回填: 把每行改成 '期号:命中码' 并去掉行首 '# '",
                f"# 批次: {a}-{b}",
                f"# 回填后在工程根目录运行: sh run.sh verify -p {a}-{b}   (再 reflow / trace)",
            ]
            for t in range(a, b + 1):
                lines.append(f"# {t}:?")
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
            wrote.append(str(p))
    # 2) 特征骨架(每期每方法一个 dimValue 占位)
    if args.log:
        q = Path(args.log)
        if q.exists() and not args.force:
            print(f"[跳过] 特征文件已存在(加 --force 覆盖): {q}")
        else:
            lines = [
                "# 特征骨架 —— 将各方法的 49 个号码(1~49, 逗号分隔)填入 dimValue 引号内即可生效",
                f"# 批次: {a}-{b}",
            ]
            for t in range(a, b + 1):
                for m in _known_methods():
                    lines.append(f'"{t}_stats/cal/alllest/{m}.sh|杀|号码":')
                    lines.append('  dimValue: ""')
                    lines.append('  allCount: ""')
            q.write_text("\n".join(lines) + "\n", encoding="utf-8")
            wrote.append(str(q))

    if wrote:
        print(f"已生成模板({b - a + 1} 期): " + ", ".join(wrote))
    print(f"回填后在工程根目录运行: sh run.sh verify -p {a}-{b} && sh run.sh reflow -p {a}-{b}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--conf", default=str(LOGS / "period_hl.conf"))
    ap.add_argument("--train", default=str(LOGS / "208-257.yaml"))
    ap.add_argument("--log", default=str(LOGS / "258-267.log"))
    ap.add_argument("--extra-train", default="", help="回流训练特征(log), 与 --extra-labels 搭配")
    ap.add_argument("--extra-labels", default="", help="回流训练标签(conf)")
    ap.add_argument("--new-labels", default=str(LOGS / "258-267.conf"),
                    help="待测期真实开奖标签(回流用)")
    ap.add_argument("--start", type=int, default=None)
    ap.add_argument("--end", type=int, default=None)
    ap.add_argument("--min-train", type=int, default=25)
    ap.add_argument("--model", choices=["ztotal", "weighted", "lr", "fused", "dual"], default="dual")
    ap.add_argument("--method-list", default="ztotal,total", help="逗号分隔, 例如 ztotal,total")
    ap.add_argument("--weight-mode", choices=["mi", "reliability", "uniform"], default="mi")
    ap.add_argument("--fuse-w", type=float, default=0.5, help="融合中 LR 的权重(0~1)")
    ap.add_argument("--tiers", default="2,5,10,15", help="四档位池码量, 逗号分隔: 精简,推荐,保守,保底")
    ap.add_argument("--period", default=None, help="trace: 期号(如 261)或区间(如 258-267)")
    ap.add_argument("--mode", choices=["frozen", "online"], default="online",
                    help="trace: frozen=仅历史已知(预测时); online=含批内先开奖(回流后)")
    ap.add_argument("--force", action="store_true", help="preflow: 覆盖已存在的模板")
    ap.add_argument("--versions", default="", help="compare: 空格/逗号分隔的版本区间, 如 '258-267 268-277'")
    ap.add_argument("--budget", type=int, default=15)
    ap.add_argument("--window", type=int, default=8, help="在线漂移控制窗口")
    ap.add_argument("--margin", type=float, default=0.10, help="回滚容忍带")
    ap.add_argument("cmd", choices=["diagnose", "backtest", "predict", "select", "adaptive", "verify",
                                    "reflow", "trace", "preflow", "compare"])
    args = ap.parse_args()
    rc = {"diagnose": cmd_diagnose, "backtest": cmd_backtest, "predict": cmd_predict,
          "select": cmd_select, "adaptive": cmd_adaptive, "verify": cmd_verify,
          "reflow": cmd_reflow, "trace": cmd_trace, "preflow": cmd_preflow,
          "compare": cmd_compare}[args.cmd](args)
    sys.exit(rc or 0)


if __name__ == "__main__":
    main()
