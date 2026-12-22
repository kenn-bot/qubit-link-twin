"""配置加载与场景覆盖（纯 JSON，无额外依赖）。

配置文件是仓库里 ``src/qltwin/default_config.json``；`qltwin all --config my.json``
可以换成自己的。场景覆盖（scenario overrides）只做三件事：

* ``resonator``  → 合并进 ``cfg["resonator"]``
* ``readout`` / ``xy`` → 形如 ``"input.0": {"vswr": 2.0}``，改 ``chains[chain][list][index]``
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "default_config.json"


def deep_merge(base: dict, patch: dict) -> dict:
    """递归合并：patch 里的 dict 合并，其它类型直接覆盖。返回新对象。"""
    out = copy.deepcopy(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_config(path: str | Path | None = None) -> dict:
    """读取配置；``path`` 为 None 时用包内默认配置。"""
    p = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    with open(p, "r", encoding="utf-8") as fh:
        return json.load(fh)


def apply_overrides(cfg: dict, overrides: dict[str, Any]) -> dict:
    """把场景覆盖应用到配置副本上，不修改入参。"""
    out = copy.deepcopy(cfg)
    for key, value in (overrides or {}).items():
        if key == "resonator":
            out["resonator"].update(copy.deepcopy(value))
        elif key in ("readout", "xy"):
            chain = out["chains"][key]
            for dotted, patch in value.items():
                list_name, idx = dotted.split(".")
                chain[list_name][int(idx)].update(copy.deepcopy(patch))
        else:
            out = deep_merge(out, {key: value})
    return out


def scenario_config(cfg: dict, scenario: str) -> dict:
    """按名字取出场景并应用其 overrides；不存在则抛 KeyError。"""
    sc = cfg["scenarios"][scenario]
    return apply_overrides(cfg, sc.get("overrides", {}))


def ramp_setpoints(ramp_cfg: dict) -> list[float]:
    """按 起/止/步长 生成功率爬坡设定值（含端点，确定性浮点）。"""
    start, stop, step = float(ramp_cfg["start_dbm"]), float(ramp_cfg["stop_dbm"]), float(ramp_cfg["step_db"])
    if step <= 0 or stop < start:
        raise ValueError(f"非法爬坡参数: {ramp_cfg}")
    n = int(round((stop - start) / step)) + 1
    return [round(start + i * step, 6) for i in range(n)]
