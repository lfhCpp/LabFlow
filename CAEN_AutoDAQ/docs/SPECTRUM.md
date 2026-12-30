# 能谱拟合与候选质量门

## 入口与数据

`caen_autodaq.spectroscopy.fit(values, bins=256, roi=None, peaks=1, background=True)` 接受未分箱、未经加权的一维实测能量或高度序列，输出 `summary, curves`。可指定 1 至 8 个峰。记录值的标度和来源由上游保留。未标定时分辨率只针对给定的相对零点定义，不能直接声称对应某一物理粒子能量。

自动实验用 `fit_roi(values, bins, roi)`，单高斯加非负线性背景。给定 ROI 严格使用等距边界，左闭右开，最后一个谱道包含右端点。各候选和验证集使用完全相同的边界。全谱自动寻峰可能变更拟合区间，只适于探索。扫描前必须确认峰区覆盖目标峰，还需检查各候选是否保持同一峰的身份。

```python
from caen_autodaq.spectroscopy import fit_roi

summary, curves = fit_roi(measured_heights, bins=64, roi=measured_interval)
if summary["accepted"]:
    peak = summary["peaks"][0]
    print(peak["resolution_pct"], peak["resolution_se_pct"])
else:
    print(summary["reasons"])
```

无有效峰、协方差奇异或计数不足时抛出 ValueError。采样记录与 ROI 内计数均至少需要 40 条，至少 4 个非空谱道。质量门拒绝时仍输出诊断数据，不应只因为存在参数值就纳入候选排序。所有条件是本软件的分析约定，未对具体探测器做覆盖率标定。

## 数值方法

- 高斯平滑谱只用于寻峰。候选按局部突出度与计数噪声的比排序，分峰后由初始峰间中点约束各峰的质心区间，允许拟合峰宽不同。未指定 ROI 且只拟合一个峰时，取初始峰周边至少 6 个谱道的半窗。全谱计数见 entries，拟合窗口计数见 fit_entries。
- 每个高斯以总面积 A、中心 μ 和标准差 σ 表示。第 i 个谱道 [l,u] 的期望贡献为 A × [Φ((u−μ)/σ) − Φ((l−μ)/σ)]。面积包含区间外的模型尾部。背景由两端每谱道预期计数作线性插值，端点均约束非负。模型积分按谱道边界计算。
- 以观测 y 和预期 m 的带符号泊松偏差残差 sign(y−m) × √{2[m−y+y ln(y/m)]} 拟合。空谱道残差为 −√(2m)。接近等值时采用局部极限。高斯分量及背景使用解析导数，稀疏谱道保留全部计数。模型名为 poisson-integrated-gaussian-1。
- 协方差按期望信息矩阵 Jᵀ diag(1/m) J 求逆。先对加权导数列归一化，再以 SVD 核对可识别性。奇异值比小于等于 10⁻⁸ 时拒绝。协方差矩阵按 parameter_order 存于 curves["covariance"]。不根据残差自动缩放标准误。
- FWHM = 2√(2 ln 2)σ，R = 100 FWHM/μ。用完整协方差传播 R 的局部误差，其中包含 μ 与 σ 的相关项。resolution_se_pct 单位为百分点。参数触界或低统计时局部标准误可能失真。未计入刻度漂移、峰区选择、模型偏差、候选筛选和重复事件造成的系统误差。
- reduced_chi2 使用 Pearson 统计量，reduced_deviance 来自偏差残差平方和。自由度按拟合谱道数减自由参数数计算。存在边界或稀疏计数时其分布未必接近标准卡方，不将这些指标解释为严格的显著性检验。

## 诊断和选择

| 字段或原因 | 判据 |
|---|---|
| underresolved_peak | FWHM 小于 2 个谱道 |
| peak_near_edge | 质心距最近拟合边界小于 2σ |
| parameter_at_bound | 高斯面积、质心或宽度达到参数边界 |
| weak_peak | 面积与局部标准误之比小于 4。significance 字段只表示此比值，不是发现显著性 |
| uncertain_width | 分辨率相对标准误超过 40% |
| poor_fit | 约化泊松偏差大于 2.5 |
| ill_conditioned_fit | 归一化加权导数矩阵条件数大于 10⁵ |

任一拒绝条件触发即令 accepted 为 false。warnings 独立记录稀疏谱道、背景贴边、侧带窄、自动选区、重叠峰和局部异常残差。额外检查 `curves` 中的 edges、counts、fit_edges、fit_x、fit_y、fit_background、peak_components、residual 和 deviance_residual，可区分侧带失配与峰形问题。采集和校准本身仍需单独验收。

## 复现

在项目根目录并已配置好真实历史文件环境变量后运行 `python -m pytest -q tests/test_peak_quality.py`。测试只读取 AUTODAQ_REAL_H5 和 AUTODAQ_REAL_ROOT 所指的 CoMPASS 数据。它们分别是本机历史文件前 4096 条导入和完整 Data_R 源文件。测试覆盖固定分箱、空谱道、峰面积、协方差传播、截断峰拒绝、非法输入及双峰加线性背景失配。其他文件需重新选择适当 ROI，不能套用这份记录的单元测试峰区。
