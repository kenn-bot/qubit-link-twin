"""qltwin —— 量子比特测控链路数字孪生与自动化表征原型。

模块地图
--------
* :mod:`qltwin.skrf_link`    scikit-rf 元件与级联链路、逐平面功率波
* :mod:`qltwin.chains`       配置驱动的读出链 / XY 驱动链 / 直通标定
* :mod:`qltwin.resonator_fit` 复 S21 谐振拟合（fr, Qi, Qc, Ql, κ, 时延）
* :mod:`qltwin.qubit_sim`    QuTiP/Qiskit 单比特仿真
* :mod:`qltwin.fitting`      Rabi / Ramsey / T1 拟合
* :mod:`qltwin.instruments`  SCPI 指令表 + mock / 回放 / PyVISA 后端 + 高层封装
* :mod:`qltwin.safety`       哈希链审计日志 + 确定性联锁
* :mod:`qltwin.workflow`     闭环工作流
* :mod:`qltwin.report`       Markdown 测试报告
"""
__version__ = "0.1.0"

__all__ = ["__version__"]
