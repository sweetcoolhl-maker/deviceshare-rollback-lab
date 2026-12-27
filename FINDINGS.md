# 资源还在，下一份工作为什么拿不到？

[回到实验](README.md) · 2026-12-21 至 12-27（UTC，27 日截到约 19:49）。按提交日期筛选 arXiv cs.DC 的 inference / scheduling 摘要，交叉阅读 vLLM、SGLang 的 scheduler 讨论，再回查三个调度项目的新建及更新记录、关联历史与固定源码。以下是按机制挑选的案例。没有用搜索排名推断发生频率，也没有把机器人批准当成合并。论文结果来自作者摘要，本实验没有运行模型。

## 本周值得跟的三个问题

**负载恢复，服务能否恢复？** [Short Prompts, Still Trapped](https://arxiv.org/abs/2612.37815v2) 报告在特定单卡实验下，短暂干扰结束后，前缀缓存和积压在 75 分钟观察内仍未恢复。缓存驱逐后，重复计算占用下一轮时间，服务率会随历史改变。[SGLang #60401](https://github.com/sgl-project/sglang/pull/60401) 尝试用共享前缀与等待时间选择 prefill 组，[vLLM #78255](https://github.com/vllm-project/vllm/pull/78255) 则区分首 token 和连续输出的延迟需求。两个提案都要面对同一反例：平均首 token 更快时，某一类等待者仍可能持续被绕过。要比较突发前后同一到达率下的恢复时间、各类 P99、最大绕行次数及未完成请求，不能只统计结束的请求。三个集群组件通常看不到逐请求缓存命中，单靠调高 Pod 优先级无法重建缓存。

**搬运数据需要谁的资源？** [Sluice](https://arxiv.org/abs/2612.36934v1) 指出多卡 KV 重载时，同一 CPU 插槽上的内存读写会争用。[Handoff](https://arxiv.org/abs/2612.34363v2) 把发送端计算、网络、接收端计算一起考虑。[MoE 专家放置研究](https://arxiv.org/abs/2612.37069v1) 发现按 token 数均衡可能错排实际延迟。这三项工作的共同提醒是资源计数无法代替路径成本。拓扑标签可以排除不可能的方案，但相同拓扑可能有不同背景带宽。建议先回放同一批传输的不同并发度，比较预测排序与实测排序。若误差大于放置收益，先做观测，暂缓把动态分数接进集群调度器。

**中途取消，谁还持有资源？** [vLLM #76157](https://github.com/vllm-project/vllm/issues/76157) 报告推送丢失后取消仍留下 KV 和在途槽位。[#77953](https://github.com/vllm-project/vllm/pull/77953) 处理已移除请求的迟到回调，跳过回调能避免断言，却不能单独证明资源归还。[SGLang #61543](https://github.com/sgl-project/sglang/pull/61543) 讨论准入后重试被挤出的预取。异步执行允许不同组件在不同时间确认完成。提早重试可能挤出其他有用状态，太迟清理会把物理空闲伪装成不可用。应同时验证“旧持有者不再占用、后来者确实能分配、重复回报不伤新持有者”。这正是本仓库能用 CPU 检验的部分。缓存失效、KV 传输泄漏、设备账本残留有不同根因，不能把 VF 实验换算成推理收益。

## 三个框架的取舍

### Kueue · 准入阶段知道多少？

[refill.go](https://github.com/kubernetes-sigs/kueue/blob/e79c27d20973ccf21853e6f220e5789a8e42dab4/pkg/scheduler/refill.go#L145-L167) 防止并发候选重复接纳、在容量耗尽时停止、区分队空和预算用尽。这些保护有助于解释为什么候选仍在等待。代价是停止后为确定原因仍要进入[队列读锁和活跃性判断](https://github.com/kubernetes-sigs/kueue/blob/e79c27d20973ccf21853e6f220e5789a8e42dab4/pkg/cache/queue/manager.go#L1154-L1176)。

- [#21671](https://github.com/kubernetes-sigs/kueue/issues/21671) 的报告者用 1000 个队列和 5 万份工作负载，报告关闭、零预算、去掉探测三种情况下平均周期分别为 39、146、41 ms。只有三轮，不能归因于锁本身。[#21681](https://github.com/kubernetes-sigs/kueue/pull/21681) 在弹出时记录后继，[已有 LGTM](https://github.com/kubernetes-sigs/kueue/pull/21681#issuecomment-8127941359)，取样时仍未合并。风险是“弹出时有后继”与“结束时有后继”语义不同。值得补一个弹出后并发到达或撤销的反例，同时记录指标偏差与决策差异。
- [#21690](https://github.com/kubernetes-sigs/kueue/issues/21690) 与 [#21691](https://github.com/kubernetes-sigs/kueue/pull/21691) 展示多个驱动能提供同一资源时重复计价的风险。把可替代来源相加会误拒绝。对照应覆盖同名且可替代、不同维度且需同时满足、只匹配一个驱动三种情况，避免简单去重导致少收费。

### Volcano · 候选判断能否安全撤销？

[同一 PDB 过滤逻辑](https://github.com/volcano-sh/volcano/blob/cc8dae7568d7919ac5b22ef70ffc800ed3ad042d/pkg/scheduler/plugins/pdb/pdb.go#L64-L145) 服务抢占、回收和组驱逐，按命名空间与 selector 匹配，并跳过已登记的中断。共享代码能保持各入口一致，也会扩散同一错误。

- [#6659](https://github.com/volcano-sh/volcano/issues/6659) 给出最小反例。预算 X=1、Y=0，候选 A 同时受 X、Y 保护，B 只受 X 保护。拒绝 A 时已经扣了 X，B 也会被误拒绝。[#6660](https://github.com/volcano-sh/volcano/pull/6660) 先检查再扣减。这里的残留只存在于一次过滤调用。建议穷举小规模匹配矩阵，与逐候选复制账本的参考实现对照。固定候选顺序后打乱 PDB 顺序，不要求调换候选顺序后受害者相同。
- [#6658](https://github.com/volcano-sh/volcano/issues/6658) 报告有锁的高分节点反复胜出。[FilterNode 和 Allocate](https://github.com/volcano-sh/volcano/blob/cc8dae7568d7919ac5b22ef70ffc800ed3ad042d/pkg/scheduler/api/devices/nvidia/vgpu/device_info.go#L307-L340) 分离试算与最终获取锁，可以保留提交时的互斥保证。[#6661](https://github.com/volcano-sh/volcano/pull/6661) 提前避开新鲜锁。仍应保留提交时复验，并测试所有节点暂锁后能否在解锁时重新唤醒。与原先队头阻塞类似，反复选择不可行的第一名会遮住第二名。

### Koordinator · 预留和释放能否成为一对逆操作？

[共享缓存 #3125](https://github.com/koordinator-sh/koordinator/pull/3125) 已合并。共享状态减少重复处理，按 UID 领取假定记录可以挡住重复回滚，按节点加锁缩小临界区。[指定 VF #2807](https://github.com/koordinator-sh/koordinator/pull/2807) 意味着同样数量的空闲设备未必可互换。

- [#3151](https://github.com/koordinator-sh/koordinator/issues/3151) 和 [#3302](https://github.com/koordinator-sh/koordinator/pull/3302) 指出[缓存同步](https://github.com/koordinator-sh/koordinator/blob/fe2f219647fbf82a99609b4f3645d4af9820e9f2/pkg/scheduler/plugins/reservation/controller/controller.go#L147-L183) 与索引处理完初始事件之间有窗口。读到空索引可能提前结束一次性预留。PR 明确留有终态 Pod 更新问题。测试应控制处理器顺序，检查启动屏障与后续增量事件两条路径。
- [#2374](https://github.com/koordinator-sh/koordinator/issues/2374) 要求建立插件基准。[#3125 的评审](https://github.com/koordinator-sh/koordinator/pull/3125#discussion_r3642578703) 明确要求缓存并发测试和性能证据。[#3279](https://github.com/koordinator-sh/koordinator/pull/3279) 没有关联独立故障 Issue，不能拿 #3151 充当它的复现。[评审中有人质疑已有支持](https://github.com/koordinator-sh/koordinator/pull/3279#discussion_r5015312922)。确实存在[释放 VF 的逻辑](https://github.com/koordinator-sh/koordinator/blob/fe2f219647fbf82a99609b4f3645d4af9820e9f2/pkg/scheduler/plugins/deviceshare/device_cache.go#L310-L377)，但[快照](https://github.com/koordinator-sh/koordinator/blob/fe2f219647fbf82a99609b4f3645d4af9820e9f2/pkg/scheduler/plugins/deviceshare/device_cache.go#L176-L200)已丢失 VF 列表。我们的复现只回答这个固定版本和特定路径，无法推断评审者具体指哪段代码。

## 结论与后续决策

三库共同值得测的是**失败对下一个候选的影响**。Kueue 的风险发生在计价，Volcano 在试选，Koordinator 在跨事件恢复。只有最后一项在这里实际运行。原生 GPU 基准就算全部通过，也看不出 VF 库存逐渐耗尽。优先为社区提供可重复的库存测试，再讨论表示优化。

下一步最有区分度的测试是同名换 UID 后迟到的删除、共享 Reservation 同一 VF 多持有者，以及重启重建。#3279 自述存在同名和重复声明边界。本次固定唯一名称且不允许非法共享，不能推出这些场景安全。应先规定哪些共享合法，再对照 UID 及持有者集合，测错误释放与漏释放；仅修漏释放可能造成更严重的重复分配。若要进一步讨论 PD 分离，需在引擎本身向延迟传输注入取消和迟到完成，记录在途额度、块所有者和后续可接纳数。此时再评价恢复时间与尾延迟。
