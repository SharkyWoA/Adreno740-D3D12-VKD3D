# Adreno740-D3D12-VKD3D

English | [中文](README.zh-CN.md)

> [!CAUTION]
> **分发声明：请勿将本项目及其发布文件发布或转载至酷安，严禁使用任何中国的网盘进行分发。**

`vkd3d-proton`-based WDDM Direct3D 12 user-mode display driver (`adreno740_d3d12umd.dll` ARM64X and `adreno740_d3d12umd_x86.dll` x86) for Qualcomm Adreno 740.

## Features

- WDDM D3D12 UMD backed by `vkd3d-proton` and `dxil-spirv` on Turnip Vulkan
- UBWC 4.0 shared-resource interop with D3D11 / DWM

Built as part of [SharkyWoA-sheng](https://github.com/SharkyWoA/SharkyWoA-sheng).

## License

Licensed under the **GNU Affero General Public License v3.0 or later (`AGPL-3.0-or-later`)**. See [LICENSE](LICENSE).

Uses upstream `vkd3d-proton` (LGPL-2.1) and `dxil-spirv` (MIT).
