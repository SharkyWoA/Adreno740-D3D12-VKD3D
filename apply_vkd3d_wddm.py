#!/usr/bin/env python3
r"""
apply_vkd3d_wddm.py - Minimal non-invasive patches to upstream vkd3d-proton (v3.2.0+)
so libvkd3d-proton.a can be statically linked behind Microsoft's WDDM OpenAdapter12 DDI
inside adreno740_d3d12umd.dll (ARM64X & 32-bit x86 WOW64) with zero system DLL hooks:

  1. Guard libs/vkd3d/d3dkmt.c with !defined(VKD3D_WDDM_UMD) to prevent recursive
     D3DKMTCreateDevice calls inside WDDM D12CreateDevice.
  2. Support "__WDDM_REG__" register-index matching in libs/vkd3d/state.c for WDDM DDI
     input layouts (where d3d12core.dll strips SemanticName down to InputRegister) and
     mixed SM5.x/SM6.x stage IO validation.
  3. Add libs/vkd3d/wddm_bridge_helpers.c exposing 5 read-only internal accessors
     (heap/resource CPU address for D12MapHeap, VkImage/VkBuffer/VkDevice handles for
     zero-copy KMD Primary BO Present).
  4. Strip x86-only -msse/-msse2 flags on non-x86 targets, drop unused d3d12/dxgi DLL
     targets so libvkd3d-proton.a has zero dxgi.dll / d3d12.dll imports, and wire
     a740_d12_vkd3d.c as a clean static_library sharing widl-generated headers.
"""
import sys
from pathlib import Path


def replace_once(path: Path, old: str, new: str, label: str) -> None:
    text = path.read_text()
    if new in text:
        print(f"  [already applied] {path.name}: {label}")
        return
    if old not in text:
        raise RuntimeError(f"PATCH FAILED in {path}: missing anchor for {label!r}")
    path.write_text(text.replace(old, new, 1))
    print(f"  [patched] {path.name}: {label}")


WDDM_BRIDGE_HELPERS_C = r'''/*
 * wddm_bridge_helpers.c - Minimal internal accessors for WDDM OpenAdapter12 DDI bridge.
 */
#define VKD3D_DBG_CHANNEL VKD3D_DBG_CHANNEL_API
#include "vkd3d_private.h"

void *vkd3d_wddm_heap_get_cpu_address(ID3D12Heap *iface)
{
    struct d3d12_heap *heap = impl_from_ID3D12Heap(iface);
    if (!heap || !heap->allocation.cpu_address)
        return NULL;
    /* Account for Turnip's 64 KiB BDA realignment_offset (memory.c:padded_bda) so CPU writes
     * land at the exact same offset that placed resources slice for GPU VAs and buffer binds. */
    return void_ptr_offset(heap->allocation.cpu_address, heap->allocation.realignment_offset);
}

void *vkd3d_wddm_resource_get_cpu_address(ID3D12Resource *iface)
{
    struct d3d12_resource *res = impl_from_ID3D12Resource(iface);
    if (!res || !d3d12_resource_is_cpu_accessible(res) || !res->mem.cpu_address)
        return NULL;
    return void_ptr_offset(res->mem.cpu_address, res->mem.realignment_offset);
}

HRESULT vkd3d_wddm_create_borrowed_image_resource(ID3D12Device *iface,
        const D3D12_RESOURCE_DESC *desc, VkImage vk_image, bool is_import,
        D3D12_RESOURCE_STATES initial_state, ID3D12Resource **out_res)
{
    struct vkd3d_image_resource_create_info info;
    struct d3d12_resource *obj;
    ID3D12Resource *res = NULL;
    HRESULT hr;

    if (out_res)
        *out_res = NULL;
    if (!iface || !desc || vk_image == VK_NULL_HANDLE || !out_res)
        return E_INVALIDARG;

    memset(&info, 0, sizeof(info));
    info.vk_image      = vk_image;
    info.desc          = *desc;
    info.present_state = initial_state;

    hr = vkd3d_create_image_resource(iface, &info, &res);
    if (FAILED(hr) || !res)
        return FAILED(hr) ? hr : E_FAIL;

    obj = impl_from_ID3D12Resource(res);
    if (obj)
    {
        obj->initial_state = initial_state;
        obj->initial_layout_transition = is_import ? 0u : 1u;
    }
    *out_res = res;
    return S_OK;
}

bool vkd3d_wddm_resource_get_vk_image(ID3D12Resource *iface, VkImage *out_image,
        VkImageLayout *out_layout, VkFormat *out_format)
{
    struct d3d12_resource *res = impl_from_ID3D12Resource(iface);
    if (!res || !d3d12_resource_is_texture(res) || res->res.vk_image == VK_NULL_HANDLE)
        return false;
    if (out_image)
        *out_image = res->res.vk_image;
    if (out_layout)
        *out_layout = res->initial_layout_transition
                ? VK_IMAGE_LAYOUT_UNDEFINED
                : d3d12_resource_pick_layout(res, res->common_layout);
    if (out_format)
        *out_format = res->format ? res->format->vk_format : VK_FORMAT_UNDEFINED;
    return true;
}

VkImageLayout vkd3d_wddm_resource_get_common_layout(ID3D12Resource *iface)
{
    struct d3d12_resource *res = impl_from_ID3D12Resource(iface);
    if (!res)
        return VK_IMAGE_LAYOUT_GENERAL;
    return d3d12_resource_pick_layout(res, res->common_layout);
}

void vkd3d_wddm_device_get_vk_handles(ID3D12Device *iface, VkInstance *out_inst,
        VkPhysicalDevice *out_phys, VkDevice *out_dev,
        PFN_vkGetInstanceProcAddr *out_gipa, PFN_vkGetDeviceProcAddr *out_gdpa)
{
    struct d3d12_device *dev = impl_from_ID3D12Device((d3d12_device_iface *)iface);
    if (!dev)
        return;
    if (out_inst)
        *out_inst = dev->vkd3d_instance ? dev->vkd3d_instance->vk_instance : VK_NULL_HANDLE;
    if (out_phys)
        *out_phys = dev->vk_physical_device;
    if (out_dev)
        *out_dev = dev->vk_device;
    if (out_gipa)
        *out_gipa = dev->vkd3d_instance ? dev->vkd3d_instance->vk_global_procs.vkGetInstanceProcAddr : NULL;
    if (out_gdpa)
        *out_gdpa = dev->vkd3d_instance ? dev->vkd3d_instance->vk_procs.vkGetDeviceProcAddr : NULL;
}

void vkd3d_wddm_resource_mark_initialized(ID3D12Resource *iface)
{
    struct d3d12_resource *res = impl_from_ID3D12Resource(iface);
    if (res)
        res->initial_layout_transition = 0;
}

/* Production debug-control hooks normally provided by standalone d3d12core/main.c */
bool vkd3d_debug_control_is_test_suite(void)
{
    return false;
}

bool vkd3d_debug_control_explode_on_vvl_error(void)
{
    return false;
}

bool vkd3d_debug_control_has_out_of_spec_test_behavior(VKD3D_DEBUG_CONTROL_OUT_OF_SPEC_BEHAVIOR behavior)
{
    (void)behavior;
    return false;
}

VKD3D_DEBUG_CONTROL_BEHAVIOR_FLAGS vkd3d_debug_control_get_behavior_flags(void)
{
    return (VKD3D_DEBUG_CONTROL_BEHAVIOR_FLAGS)0;
}

bool vkd3d_debug_control_mute_message_id(const char *vuid)
{
    (void)vuid;
    return false;
}
'''


def main() -> None:
    root = Path(sys.argv[1])

    # 1. libs/vkd3d/d3dkmt.c: disable recursive D3DKMTCreateDevice when built inside WDDM UMD
    d3dkmt_c = root / "libs/vkd3d/d3dkmt.c"
    replace_once(
        d3dkmt_c,
        "#ifdef _WIN32\n",
        "#if defined(_WIN32) && !defined(VKD3D_WDDM_UMD)\n",
        "disable recursive D3DKMT calls under VKD3D_WDDM_UMD",
    )
    replace_once(
        d3dkmt_c,
        "void d3d12_resource_close_export_kmt(struct d3d12_resource *resource, struct d3d12_device *device)\n"
        "{\n"
        "}\n\n"
        "#endif /* _WIN32 */",
        "void d3d12_resource_close_export_kmt(struct d3d12_resource *resource, struct d3d12_device *device)\n"
        "{\n"
        "}\n\n"
        "HRESULT d3d12_device_open_resource_descriptor(struct d3d12_device *device, HANDLE handle, D3D12_RESOURCE_DESC1 *desc)\n"
        "{\n"
        "    (void)device; (void)handle; (void)desc;\n"
        "    return E_NOTIMPL;\n"
        "}\n\n"
        "#endif /* _WIN32 */",
        "provide d3d12_device_open_resource_descriptor stub under VKD3D_WDDM_UMD",
    )

    # 1b. include/vkd3d.h: expose vkd3d_flush_resource_cpu_writes under VKD3D_BUILD_UMD
    vkd3d_h = root / "include/vkd3d.h"
    replace_once(
        vkd3d_h,
        "HRESULT vkd3d_get_resource_subresource_layout(ID3D12Resource *resource, unsigned int subresource,\n"
        "        UINT64 *offset, UINT64 *row_pitch, UINT64 *depth_pitch);\n"
        "#endif",
        "HRESULT vkd3d_get_resource_subresource_layout(ID3D12Resource *resource, unsigned int subresource,\n"
        "        UINT64 *offset, UINT64 *row_pitch, UINT64 *depth_pitch);\n"
        "HRESULT vkd3d_flush_resource_cpu_writes(ID3D12Resource *resource);\n"
        "#endif",
        "declare vkd3d_flush_resource_cpu_writes under VKD3D_BUILD_UMD",
    )

    # 2. libs/vkd3d/state.c: WDDM register-index vertex input & synthetic IO signature matching
    state_c = root / "libs/vkd3d/state.c"
    replace_once(
        state_c,
        "    for (i = 0; i < so_desc->NumEntries; i++, num_duped++)\n"
        "        if (!(new_entries[i].semantic_name = vkd3d_strdup(new_entries[i].semantic_name)))\n"
        "            goto fail;\n",
        "    for (i = 0; i < so_desc->NumEntries; i++, num_duped++)\n"
        "        if (new_entries[i].semantic_name &&\n"
        "                !(new_entries[i].semantic_name = vkd3d_strdup(new_entries[i].semantic_name)))\n"
        "            goto fail;\n",
        "preserve NULL semantic_name for stream-output padding gaps without crashing vkd3d_strdup",
    )
    replace_once(
        state_c,
        "        out_element = vkd3d_shader_find_signature_element(out_sig, in_element->semantic_name,\n"
        "                in_element->semantic_index, in_element->stream_index);\n",
        "        out_element = vkd3d_shader_find_signature_element(out_sig, in_element->semantic_name,\n"
        "                in_element->semantic_index, in_element->stream_index);\n"
        "        {\n"
        "            bool is_wddm_reg = (in_element->semantic_name && !strcmp(in_element->semantic_name, \"__WDDM_REG__\"));\n"
        "            if (!is_wddm_reg)\n"
        "            {\n"
        "                unsigned int m;\n"
        "                for (m = 0; m < out_sig->element_count; ++m)\n"
        "                {\n"
        "                    if (out_sig->elements[m].semantic_name && !strcmp(out_sig->elements[m].semantic_name, \"__WDDM_REG__\"))\n"
        "                    {\n"
        "                        is_wddm_reg = true;\n"
        "                        break;\n"
        "                    }\n"
        "                }\n"
        "            }\n"
        "            if (is_wddm_reg && (!out_element || ((in_element->mask & ~out_element->mask & 0xf) != 0)))\n"
        "            {\n"
        "                unsigned int k;\n"
        "                unsigned int covered_mask = 0u;\n"
        "                const struct vkd3d_shader_signature_element *best = NULL;\n"
        "                for (k = 0; k < out_sig->element_count; ++k)\n"
        "                {\n"
        "                    const struct vkd3d_shader_signature_element *oe = &out_sig->elements[k];\n"
        "                    if (oe->register_index == in_element->register_index &&\n"
        "                            oe->stream_index == in_element->stream_index)\n"
        "                    {\n"
        "                        if ((in_element->mask & ~oe->mask & 0xf) == 0)\n"
        "                        {\n"
        "                            best = oe;\n"
        "                            break;\n"
        "                        }\n"
        "                        if (oe->component_type == in_element->component_type &&\n"
        "                                oe->min_precision == in_element->min_precision)\n"
        "                            covered_mask |= (oe->mask & 0xf);\n"
        "                    }\n"
        "                }\n"
        "                if (best)\n"
        "                    out_element = best;\n"
        "                else if (input_stage != VK_SHADER_STAGE_TESSELLATION_EVALUATION_BIT &&\n"
        "                        ((in_element->mask & ~covered_mask & 0xf) == 0) && covered_mask != 0u)\n"
        "                    continue;\n"
        "            }\n"
        "        }\n",
        "support __WDDM_REG__ register+mask stage IO matching for packed varyings and mixed SM5/SM6 pipelines",
    )
    replace_once(
        state_c,
        "            if (!vkd3d_shader_find_signature_element(in_sig, out_element->semantic_name,\n"
        "                    out_element->semantic_index, out_element->stream_index))\n"
        "            {\n"
        "                WARN(\"Hull shader output %s%u not consumed by domain shader.\\n\",\n"
        "                        out_element->semantic_name, out_element->semantic_index);\n"
        "                return false;\n"
        "            }\n",
        "            if (!vkd3d_shader_find_signature_element(in_sig, out_element->semantic_name,\n"
        "                    out_element->semantic_index, out_element->stream_index))\n"
        "            {\n"
        "                bool hs_found = false;\n"
        "                unsigned int k;\n"
        "                for (k = 0; k < in_sig->element_count; ++k)\n"
        "                {\n"
        "                    if (in_sig->elements[k].register_index == out_element->register_index &&\n"
        "                            in_sig->elements[k].stream_index == out_element->stream_index &&\n"
        "                            ((out_element->mask & ~in_sig->elements[k].mask & 0xf) == 0))\n"
        "                    {\n"
        "                        hs_found = true;\n"
        "                        break;\n"
        "                    }\n"
        "                }\n"
        "                if (!hs_found)\n"
        "                {\n"
        "                    WARN(\"Hull shader output %s%u not consumed by domain shader.\\n\",\n"
        "                            out_element->semantic_name, out_element->semantic_index);\n"
        "                    return false;\n"
        "                }\n"
        "            }\n",
        "support __WDDM_REG__ register+mask reverse matching for HS->DS tessellation",
    )
    replace_once(
        state_c,
        "            if (!ascii_strcasecmp(e->semantic_name, input_layout->pInputElementDescs[j].SemanticName) &&\n"
        "                    e->semantic_index == input_layout->pInputElementDescs[j].SemanticIndex)\n",
        "            if ((input_layout->pInputElementDescs[j].SemanticName &&\n"
        "                    !strcmp(input_layout->pInputElementDescs[j].SemanticName, \"__WDDM_REG__\") &&\n"
        "                    e->register_index == input_layout->pInputElementDescs[j].SemanticIndex) ||\n"
        "                (!ascii_strcasecmp(e->semantic_name, input_layout->pInputElementDescs[j].SemanticName) &&\n"
        "                    e->semantic_index == input_layout->pInputElementDescs[j].SemanticIndex))\n",
        "allow __WDDM_REG__ InputRegister matching in vkd3d_validate_vertex_input_signature",
    )
    replace_once(
        state_c,
        "        if (!(signature_element = vkd3d_shader_find_signature_element(&vs_input_signature,\n"
        "                e->SemanticName, e->SemanticIndex, 0)))\n"
        "            continue;\n",
        "        if (e->SemanticName && !strcmp(e->SemanticName, \"__WDDM_REG__\"))\n"
        "        {\n"
        "            unsigned int k;\n"
        "            signature_element = NULL;\n"
        "            for (k = 0; k < vs_input_signature.element_count; ++k)\n"
        "            {\n"
        "                if (vs_input_signature.elements[k].register_index == e->SemanticIndex)\n"
        "                {\n"
        "                    signature_element = &vs_input_signature.elements[k];\n"
        "                    break;\n"
        "                }\n"
        "            }\n"
        "            if (!signature_element)\n"
        "                continue;\n"
        "        }\n"
        "        else if (!(signature_element = vkd3d_shader_find_signature_element(&vs_input_signature,\n"
        "                e->SemanticName, e->SemanticIndex, 0)))\n"
        "            continue;\n",
        "match __WDDM_REG__ directly to register_index in d3d12_pipeline_state_init_graphics",
    )

    # 2b. libs/vkd3d-shader/dxil.c: match __WDDM_REG__ SO entries by register/component and named SV_* by semantic
    dxil_c = root / "libs/vkd3d-shader/dxil.c"
    replace_once(
        dxil_c,
        "#ifdef VKD3D_BUILD_UMD\n"
        "        /* The DDI exposes registers, not the original DXIL semantic names.\n"
        "         * d3d12_pipeline.c encodes register/component as the semantic index. */\n"
        "        if (e->semantic_name && e->semantic_index == 4 * d3d_output->start_row + d3d_output->start_col)\n"
        "#else",
        "#ifdef VKD3D_BUILD_UMD\n"
        "        /* The DDI exposes registers for non-SV outputs (__WDDM_REG__) and semantic names for SV_* outputs. */\n"
        "        if (e->semantic_name && (!strcmp(e->semantic_name, \"__WDDM_REG__\")\n"
        "                ? e->semantic_index == 4 * d3d_output->start_row + d3d_output->start_col\n"
        "                : (!ascii_strcasecmp(e->semantic_name, d3d_output->semantic)\n"
        "                    && e->semantic_index == d3d_output->semantic_index)))\n"
        "#else",
        "support both __WDDM_REG__ register index and named SV_* stream-output matching under VKD3D_BUILD_UMD",
    )

    # 2c. subprojects/dxil-spirv: expose start_row & start_col on dxil_spv_d3d_stream_output
    dxil_spv_dir = root / "subprojects/dxil-spirv"
    replace_once(
        dxil_spv_dir / "dxil_spirv_c.h",
        "typedef struct dxil_spv_d3d_stream_output\n"
        "{\n"
        "\tconst char *semantic;\n"
        "\tunsigned semantic_index;\n"
        "} dxil_spv_d3d_stream_output;",
        "typedef struct dxil_spv_d3d_stream_output\n"
        "{\n"
        "\tconst char *semantic;\n"
        "\tunsigned semantic_index;\n"
        "\tunsigned start_row;\n"
        "\tunsigned start_col;\n"
        "} dxil_spv_d3d_stream_output;",
        "add start_row/start_col to dxil_spv_d3d_stream_output",
    )
    replace_once(
        dxil_spv_dir / "dxil_converter.hpp",
        "struct D3DStreamOutput\n"
        "{\n"
        "\tconst char *semantic;\n"
        "\tunsigned semantic_index;\n"
        "};",
        "struct D3DStreamOutput\n"
        "{\n"
        "\tconst char *semantic;\n"
        "\tunsigned semantic_index;\n"
        "\tunsigned start_row;\n"
        "\tunsigned start_col;\n"
        "};",
        "add start_row/start_col to D3DStreamOutput",
    )
    replace_once(
        dxil_spv_dir / "dxil_spirv_c.cpp",
        "\t\tdxil_spv_d3d_stream_output c_output = { d3d_output.semantic, d3d_output.semantic_index };",
        "\t\tdxil_spv_d3d_stream_output c_output = { d3d_output.semantic, d3d_output.semantic_index, d3d_output.start_row, d3d_output.start_col };",
        "forward start_row/start_col in C stream_output remapper",
    )
    replace_once(
        dxil_spv_dir / "dxil_converter.cpp",
        "if (!resource_mapping_iface->remap_stream_output({ semantic_name.c_str(), semantic_index }, vk_output))",
        "if (!resource_mapping_iface->remap_stream_output({ semantic_name.c_str(), semantic_index, start_row, start_col }, vk_output))",
        "pass start_row/start_col to remap_stream_output",
    )

    # 3. libs/vkd3d/vkd3d_private.h: halve suballocator chunk overhang on 8 GB UMA tablets
    vkd3d_priv_h = root / "libs/vkd3d/vkd3d_private.h"
    replace_once(
        vkd3d_priv_h,
        "#define VKD3D_MEMORY_CHUNK_SIZE (VKD3D_VA_BLOCK_SIZE * 8)\n"
        "#define VKD3D_MEMORY_IMAGE_HEAP_SUBALLOCATE_THRESHOLD (8 * 1024 * 1024)\n"
        "#define VKD3D_MEMORY_LARGE_CHUNK_SIZE (VKD3D_MEMORY_IMAGE_HEAP_SUBALLOCATE_THRESHOLD * 4)",
        "#ifdef VKD3D_WDDM_UMD\n"
        "#define VKD3D_MEMORY_CHUNK_SIZE (VKD3D_VA_BLOCK_SIZE * 4)\n"
        "#define VKD3D_MEMORY_IMAGE_HEAP_SUBALLOCATE_THRESHOLD (8 * 1024 * 1024)\n"
        "#define VKD3D_MEMORY_LARGE_CHUNK_SIZE (VKD3D_MEMORY_IMAGE_HEAP_SUBALLOCATE_THRESHOLD * 2)\n"
        "#else\n"
        "#define VKD3D_MEMORY_CHUNK_SIZE (VKD3D_VA_BLOCK_SIZE * 8)\n"
        "#define VKD3D_MEMORY_IMAGE_HEAP_SUBALLOCATE_THRESHOLD (8 * 1024 * 1024)\n"
        "#define VKD3D_MEMORY_LARGE_CHUNK_SIZE (VKD3D_MEMORY_IMAGE_HEAP_SUBALLOCATE_THRESHOLD * 4)\n"
        "#endif",
        "reduce suballocator chunk sizes (8 MiB / 16 MiB) for 8 GB UMA WDDM UMD",
    )

    # 4. libs/vkd3d/wddm_bridge_helpers.c + wire into libs/vkd3d/meson.build
    helpers_path = root / "libs/vkd3d/wddm_bridge_helpers.c"
    helpers_path.write_text(WDDM_BRIDGE_HELPERS_C)
    print(f"  [created] {helpers_path.name}")

    vkd3d_meson = root / "libs/vkd3d/meson.build"
    replace_once(
        vkd3d_meson,
        "  'workgraphs.c'\n]",
        "  'workgraphs.c',\n  'wddm_bridge_helpers.c',\n  'a740_d12_vkd3d.c'\n]",
        "add wddm_bridge_helpers.c and a740_d12_vkd3d.c into libvkd3d-proton.a",
    )

    # 4. Root meson.build & libs/meson.build: WDDM UMD static build hygiene (no SSE on arm64x, no dxgi/d3d12 DLL)
    root_meson = root / "meson.build"
    replace_once(
        root_meson,
        "if vkd3d_platform == 'windows'\n"
        "  add_project_arguments('-D_WIN32_WINNT=0x600', language : 'c')\n"
        "endif",
        "if vkd3d_platform == 'windows'\n"
        "  add_project_arguments('-D_WIN32_WINNT=0x0A00', '-DVKD3D_WDDM_UMD=1', language : 'c')\n"
        "endif",
        "define _WIN32_WINNT=0x0A00 and VKD3D_WDDM_UMD=1",
    )
    replace_once(
        root_meson,
        "elif vkd3d_platform == 'windows'\n"
        "  lib_dxgi         = vkd3d_compiler.find_library('dxgi')\n"
        "  lib_gdi32        = vkd3d_compiler.find_library('gdi32')\n"
        "  lib_version      = vkd3d_compiler.find_library('version')\n"
        "  lib_pathcch      = vkd3d_compiler.find_library('pathcch')\n"
        "  lib_psapi        = vkd3d_compiler.find_library('psapi')\n"
        "  lib_ntdll        = vkd3d_compiler.find_library('ntdll')\n"
        "  vkd3d_extra_libs = [ threads_dep, lib_version, lib_pathcch, lib_psapi, lib_ntdll ]\n",
        "elif vkd3d_platform == 'windows'\n"
        "  lib_gdi32        = vkd3d_compiler.find_library('gdi32')\n"
        "  lib_version      = vkd3d_compiler.find_library('version')\n"
        "  lib_pathcch      = vkd3d_compiler.find_library('pathcch')\n"
        "  lib_psapi        = vkd3d_compiler.find_library('psapi')\n"
        "  lib_ntdll        = vkd3d_compiler.find_library('ntdll')\n"
        "  vkd3d_extra_libs = [ threads_dep, lib_version, lib_pathcch, lib_psapi, lib_ntdll ]\n",
        "drop unused dxgi library dependency for WDDM UMD static lib",
    )
    replace_once(
        root_meson,
        "add_project_arguments(vkd3d_compiler.get_supported_arguments([\n"
        "    '-fvisibility=hidden',\n"
        "    '-msse',\n"
        "    '-msse2',\n",
        "vkd3d_arch_c_args = (cpu_family == 'x86' or cpu_family == 'x86_64') ? ['-msse', '-msse2'] : []\n"
        "add_project_arguments(vkd3d_compiler.get_supported_arguments(vkd3d_arch_c_args + [\n"
        "    '-fvisibility=hidden',\n",
        "only pass -msse/-msse2 on x86/x86_64 (never on aarch64/arm64x)",
    )
    replace_once(
        root_meson,
        "if vkd3d_platform == 'windows'\n"
        "  # MinGW LD on x86 emits incorrect implib with ordinal suffixes.\n"
        "  # As a workaround, just link to the system D3D12.\n"
        "  lib_d3d12 = vkd3d_compiler.find_library('d3d12')\n"
        "else\n"
        "  lib_d3d12 = d3d12_dep\n"
        "endif",
        "lib_d3d12 = vkd3d_dep",
        "avoid linking system d3d12.dll inside WDDM UMD build",
    )

    libs_meson = root / "libs/meson.build"
    replace_once(
        libs_meson,
        "subdir('vkd3d')\n"
        "subdir('d3d12core')\n"
        "subdir('d3d12')",
        "subdir('vkd3d') # WDDM UMD static only",
        "build only static vkd3d libraries (skip standalone d3d12core.dll/d3d12.dll)",
    )

    print("ALL vkd3d-proton WDDM UMD static bridge patches applied cleanly!")


if __name__ == "__main__":
    main()
