# Adreno740-D3D12-VKD3D

> [!CAUTION]
> **分发声明：请勿将本项目及其发布文件发布或转载至酷安，严禁使用任何中国的网盘进行分发。**

Clean-room WDDM Direct3D 12 User-Mode Display Driver bridge (`adreno740_d3d12umd.dll` ARM64X hybrid + `adreno740_d3d12umd_x86.dll` x86 WOW64) targeting `vkd3d-proton` and Mesa 27.0 Turnip Vulkan 1.4 on Qualcomm Adreno 740 (SM8550) for Windows 11 ARM64.

## Architecture & Current Implementation

This repository implements an independent **clean-room WDDM D3D12 UMD <-> vkd3d-proton / Turnip bridge**:

- **`adreno740_d3d12umd.cpp` & `adreno740_d3d12umd.def`**: WDDM D3D12 DDI (`OpenAdapter12`) implementation, device/queue/command-list lifecycle, descriptor heaps, root signatures, pipeline state objects, synchronization fences, and zero-copy WDDM shared-surface / SwapChain interop with [`SharkyWoA/Adreno740-KMD`](https://github.com/SharkyWoA/Adreno740-KMD)
- **`a740_d12_vkd3d.c` / `a740_d12_vkd3d.h` & `apply_vkd3d_wddm.py`**: Clean-room WDDM integration shim for upstream `vkd3d-proton` + `dxil-spirv` over Turnip Vulkan 1.4 (`vulkan_freedreno.dll`, with `TU_DEBUG=nocb` default)
- **`a740_dxbc_wrap.h`**: DXBC/DXIL shader container wrapper helpers
- **`a740_d12_vk.cpp` / `fd740_d3d12umd.c`**: Low-level Vulkan / PM4 helpers and host unit-test targets

## Upstream Translation Backend

- Uses upstream **`vkd3d-proton`** (LGPL-2.1) and **`dxil-spirv`** (MIT) fetched at build time as the Vulkan D3D12 shader/command translation backend. All WDDM D3D12 UMD bridging code in this repository is an original clean-room implementation.

## Repository Integration

Linked into [`SharkyWoA/SharkyWoA-sheng`](https://github.com/SharkyWoA/SharkyWoA-sheng) as a git submodule at `drivers/adreno740/umd/d3d12`.

## License

This project is free software: you can redistribute it and/or modify it under the terms of the **GNU Affero General Public License** as published by the Free Software Foundation, either **version 3** of the License, or (at your option) any later version (`AGPL-3.0-or-later`).

This program is distributed in the hope that it will be useful, but **WITHOUT ANY WARRANTY**; without even the implied warranty of **MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE**. See the [LICENSE](LICENSE) file for the full GNU Affero General Public License v3.0 text.
