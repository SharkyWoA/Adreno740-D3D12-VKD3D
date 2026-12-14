# Adreno740-D3D12-VKD3D

[English](README.md) | 中文

> [!CAUTION]
> **分发声明：请勿将本项目及其发布文件发布或转载至酷安，严禁使用任何中国的网盘进行分发。**

基于 `vkd3d-proton` 的高通 Adreno 740 WDDM Direct3D 12 用户态显示驱动（`adreno740_d3d12umd.dll` ARM64X 与 `adreno740_d3d12umd_x86.dll` x86）。

## 主要功能

- 基于 `vkd3d-proton` 与 `dxil-spirv` 的 WDDM D3D12 UMD
- 支持与 D3D11 / DWM 的 UBWC 4.0 共享资源互操作

作为子模块集成于 [SharkyWoA-sheng](https://github.com/SharkyWoA/SharkyWoA-sheng)。

## 许可证

本项目采用 **GNU Affero General Public License v3.0 或更高版本（`AGPL-3.0-or-later`）** 开源，详见 [LICENSE](LICENSE)。

使用上游 `vkd3d-proton`（LGPL-2.1）与 `dxil-spirv`（MIT）。
