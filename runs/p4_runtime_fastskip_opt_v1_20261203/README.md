# Paper04 推理加速与双边窄带跳过实测

运行目录与既有论文、参考库、模型及结果独立。A 使用三种子集成源阈值与完整精度的扣分上界，按查询审计；本地 DAD 及外部方法对照的逐查询记录均按封存 SHA 读取。ToN 使用相对握手实验的原始逐查询缓存。

B、C 使用表 12 已验收的同机 CPU、同一冻结参考库及同一套压力抓包。原 21 个锚点（3 预热、18 计时）单列。扩展测试按验收清单的前四批各取前 32 条 POST，共 128 条；另从第五批取 16 条用于预热。所有方法使用相同 UID，不按分数、支持度或性能挑样。计时无双边分数跳过，B1/B2 用整型握手带预筛参考行。C 的 16 个位置均为不同查询；单列每批服务时间及其除以 16 的均摊值。匹配折算使用 B2 的扩展实测中位数。

## 复现入口

使用与原表相同的 Windows CPython 3.10。独立重复时把这里的脚本复制到同一项目 runs 下的空目录；归档回执支持断点恢复。每条计时命令均启动一个新进程，数值线程设置在导入前完成。

1. 运行 `python -B audit_a.py` 校验公开测试床和 DAD。ToN 由 `ton_channel.py` 使用项目既有 SSH 隧道回传聚合结果；也可在拥有两份封存数组的机器上直接调用 `ton_audit.run(raw_path, ms_path)`。先核对摘要、查询身份及原完整匹配判决。全包和旁路外带数据子组不得相加。
2. 真实预检分别运行 `python -B bench_b.py B1 --preflight`、`python -B bench_b.py B2 --preflight` 和 `python -B bench_c.py --mode B2 --batch 16 --preflight`。正式 CPU 顺序为 C/B0/b1、B0、B1、B2、C/B2/b1、C/B2/b16。C 用 `bench_c.py --mode B0|B2 --batch 1|16`，B 用 `bench_b.py B0|B1|B2`。仅 C/B0/b1 为 B 生成新的封存查询特征副本。
3. 本机原 PyTorch 为 CPU 构建。需要 CUDA 时，`gpu_runtime.py` 将官方 cu124 轮子按固定 SHA 校验，仅在新目录展开运行所需库；相同的 `bench_c.py` 加 `--gpu` 实测 B2、逻辑批 1 和 16。两侧均保持三头权重、全部参考和两套阈值一致。
4. `run_benchmarks.py` 可在预检通过后串行启动上述正式子进程。`publish_results.py` 依据实测回执生成 `metrics.json` 和 `RESULTS_FOR_PAPER.md`。`verify_delivery.py` 再用原始 128 个 UID、逐条分数、阈值和原始纳秒计时独立复核，生成 `verification.json`。若结果尚缺 ToN 或 GPU，两个主交付物均标明相应状态。

源码证据包括原基准脚本 `p4_login_legal_reconnect_v1_20261126/benchmark_reconnect.py`、冻结匹配 `p4_login_formal_v1_20261121/bank.py`，以及原 CUDA/CPU 共用的 netFound E3 编码函数。模型引用实际文件清单的摘要，未重新训练或更改精度设置以外的模型计算。

