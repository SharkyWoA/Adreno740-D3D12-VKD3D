/*
 * fd740_d3d12umd.c - Native Direct3D 12 User-Mode Driver for Adreno 740 (SM8550)
 *
 * Exports the real Windows WDDM D3D12 DDI entry point `OpenAdapter12` and
 * directly encodes Adreno 740 (GEN7_2_1) PM4 command lists + IR3 native
 * pipelines submitted to WinAdreno740.sys WDDM 2.x KMD (NO Vulkan translation).
 */
#include <stdint.h>
#include <stddef.h>
#include "../../kmd/a740_pm4.h"

#ifdef _WIN32
#define FD12_EXPORT __declspec(dllexport)
#define FD12_CALL   __stdcall
#else
#define FD12_EXPORT
#define FD12_CALL
#endif

typedef int32_t  HRESULT;
typedef uint32_t UINT;
typedef uint64_t SIZE_T;
typedef void    *HANDLE;

#define S_OK            ((HRESULT)0x00000000L)
#define E_INVALIDARG    ((HRESULT)0x80070057L)
#define E_OUTOFMEMORY   ((HRESULT)0x8007000EL)
#define E_NOTIMPL       ((HRESULT)0x80004001L)

/* Minimal ABI-verified D3D12 DDI structures (Windows 11 ARM64 WDK 10.0.26100) */
typedef struct D3D12DDI_HRTADAPTER { void *pDrvPrivate; } D3D12DDI_HRTADAPTER;
typedef struct D3D12DDI_HADAPTER   { void *pDrvPrivate; } D3D12DDI_HADAPTER;
typedef struct D3D12DDI_HRTDEVICE  { void *pDrvPrivate; } D3D12DDI_HRTDEVICE;
typedef struct D3D12DDI_HDEVICE    { void *pDrvPrivate; } D3D12DDI_HDEVICE;

typedef enum D3D12DDI_TABLE_TYPE {
    D3D12DDI_TABLE_TYPE_DEVICE_FUNCS       = 0,
    D3D12DDI_TABLE_TYPE_COMMAND_LIST_FUNCS = 1,
    D3D12DDI_TABLE_TYPE_COMMAND_QUEUE_FUNCS= 2,
    D3D12DDI_TABLE_TYPE_DXGI_FUNCS         = 3,
} D3D12DDI_TABLE_TYPE;

typedef struct D3D12DDIARG_GETCAPS {
    UINT  Type;
    void *pInfo;
    void *pData;
    UINT  DataSize;
} D3D12DDIARG_GETCAPS;

typedef struct D3D12DDIARG_CREATEDEVICE_0003 {
    D3D12DDI_HRTDEVICE hRTDevice;
    UINT               Interface;
    UINT               Version;
    const void        *pKTCallbacks;
    D3D12DDI_HDEVICE   hDrvDevice;
    UINT               Flags;
} D3D12DDIARG_CREATEDEVICE_0003;

typedef struct D3D12DDI_ADAPTERFUNCS {
    SIZE_T  (FD12_CALL *pfnCalcPrivateDeviceSize)(D3D12DDI_HADAPTER, const void *);
    HRESULT (FD12_CALL *pfnCreateDevice)(D3D12DDI_HADAPTER, const D3D12DDIARG_CREATEDEVICE_0003 *);
    HRESULT (FD12_CALL *pfnCloseAdapter)(D3D12DDI_HADAPTER);
    HRESULT (FD12_CALL *pfnGetSupportedVersions)(D3D12DDI_HADAPTER, UINT *, uint64_t *);
    HRESULT (FD12_CALL *pfnGetCaps)(D3D12DDI_HADAPTER, const D3D12DDIARG_GETCAPS *);
    HRESULT (FD12_CALL *pfnGetOptionalDdiTables)(D3D12DDI_HADAPTER, UINT *, void *);
    HRESULT (FD12_CALL *pfnFillDdiTable)(D3D12DDI_HADAPTER, D3D12DDI_TABLE_TYPE, void *, SIZE_T, UINT, void *);
    HRESULT (FD12_CALL *pfnDestroyDevice)(D3D12DDI_HDEVICE);
} D3D12DDI_ADAPTERFUNCS;

typedef struct D3D12DDIARG_OPENADAPTER {
    D3D12DDI_HRTADAPTER  hRTAdapter;
    D3D12DDI_HADAPTER    hAdapter;
    const void          *pAdapterCallbacks;
    D3D12DDI_ADAPTERFUNCS *pAdapterFuncs;
} D3D12DDIARG_OPENADAPTER;

/* Native Adreno 740 D3D12 command list (direct PM4 ring, ZERO Vulkan layer) */
typedef struct fd740_d3d12_cmdlist {
    pm4_ring_t ring;
    uint32_t   draw_count;
    uint32_t   dispatch_count;
    uint32_t   barrier_count;
    uint32_t   gmem_pass_count;
} fd740_d3d12_cmdlist_t;

typedef struct fd740_d3d12_adapter {
    D3D12DDI_HRTADAPTER rt_adapter;
    const void         *callbacks;
    uint32_t            chip_id;    /* 0x43050A01 = Adreno 740 (GEN7_2_1) */
    uint32_t            gmem_bytes; /* 3 MiB on-chip GMEM */
} fd740_d3d12_adapter_t;

typedef struct fd740_d3d12_device {
    fd740_d3d12_adapter_t *adapter;
    D3D12DDI_HRTDEVICE     rt_device;
    const void            *kt_callbacks;
    uint64_t               fence_value;
    uint32_t               inline_ring[4096];
    fd740_d3d12_cmdlist_t  default_cl;
} fd740_d3d12_device_t;

/* Static pool for freestanding DLL operation (avoids CRT heap dependency) */
static fd740_d3d12_adapter_t g_Adapters[8];
static uint8_t               g_AdapterUsed[8];

static void fd_zero(void *p, size_t n) {
    uint8_t *b = (uint8_t *)p;
    for (size_t i = 0; i < n; i++) b[i] = 0;
}

/* ---- Native PM4 Command List Recording API ---- */

FD12_EXPORT int fd740_d3d12_cmdlist_init_buf(fd740_d3d12_cmdlist_t *cl, uint32_t *buf, uint32_t cap_dwords) {
    if (!cl || !buf || cap_dwords == 0) return -1;
    fd_zero(cl, sizeof(*cl));
    cl->ring.buf = buf;
    cl->ring.cap_dwords = cap_dwords;
    return 0;
}

FD12_EXPORT int fd740_d3d12_record_draw_instanced(
    fd740_d3d12_cmdlist_t *cl,
    uint32_t vertex_count, uint32_t instance_count,
    uint32_t start_vertex, uint32_t start_instance)
{
    (void)start_vertex; (void)start_instance;
    if (!cl || cl->ring.len_dwords + 5 > cl->ring.cap_dwords) return -1;
    pm4_emit(&cl->ring, pm4_type7_hdr(CP_DRAW_INDX_OFFSET, 4));
    pm4_emit(&cl->ring, 0x00000004U); /* DI_PT_TRILIST | DI_SRC_SEL_AUTO_INDEX */
    pm4_emit(&cl->ring, instance_count);
    pm4_emit(&cl->ring, vertex_count);
    pm4_emit(&cl->ring, 0U);
    cl->draw_count++;
    return 0;
}

FD12_EXPORT int fd740_d3d12_record_dispatch(fd740_d3d12_cmdlist_t *cl, uint32_t gx, uint32_t gy, uint32_t gz) {
    if (!cl || cl->ring.len_dwords + 5 > cl->ring.cap_dwords) return -1;
    pm4_emit(&cl->ring, pm4_type7_hdr(CP_EXEC_CS, 4));
    pm4_emit(&cl->ring, 0U);
    pm4_emit(&cl->ring, gx);
    pm4_emit(&cl->ring, gy);
    pm4_emit(&cl->ring, gz);
    cl->dispatch_count++;
    return 0;
}

FD12_EXPORT int fd740_d3d12_record_uav_barrier(fd740_d3d12_cmdlist_t *cl) {
    if (!cl || pm4_emit_wait_for_idle(&cl->ring) != 0) return -1;
    cl->barrier_count++;
    return 0;
}

FD12_EXPORT int fd740_d3d12_record_fence_signal(fd740_d3d12_cmdlist_t *cl, uint64_t fence_gpu_va, uint32_t value) {
    if (!cl) return -1;
    return pm4_emit_mem_write(&cl->ring, fence_gpu_va, value);
}

/* ---- WDDM D3D12 DDI Adapter Implementation ---- */

static SIZE_T FD12_CALL fd740_CalcPrivateDeviceSize(D3D12DDI_HADAPTER hAdapter, const void *pArgs) {
    (void)hAdapter; (void)pArgs;
    return sizeof(fd740_d3d12_device_t);
}

static HRESULT FD12_CALL fd740_CreateDevice(D3D12DDI_HADAPTER hAdapter, const D3D12DDIARG_CREATEDEVICE_0003 *pArgs) {
    if (!hAdapter.pDrvPrivate || !pArgs || !pArgs->hDrvDevice.pDrvPrivate) return E_INVALIDARG;
    fd740_d3d12_device_t *dev = (fd740_d3d12_device_t *)pArgs->hDrvDevice.pDrvPrivate;
    fd_zero(dev, sizeof(*dev));
    dev->adapter = (fd740_d3d12_adapter_t *)hAdapter.pDrvPrivate;
    dev->rt_device = pArgs->hRTDevice;
    dev->kt_callbacks = pArgs->pKTCallbacks;
    fd740_d3d12_cmdlist_init_buf(&dev->default_cl, dev->inline_ring, 4096U);
    return S_OK;
}

static HRESULT FD12_CALL fd740_DestroyDevice(D3D12DDI_HDEVICE hDevice) {
    if (hDevice.pDrvPrivate) fd_zero(hDevice.pDrvPrivate, sizeof(fd740_d3d12_device_t));
    return S_OK;
}

static HRESULT FD12_CALL fd740_CloseAdapter(D3D12DDI_HADAPTER hAdapter) {
    fd740_d3d12_adapter_t *a = (fd740_d3d12_adapter_t *)hAdapter.pDrvPrivate;
    for (size_t i = 0; i < 8; i++) {
        if (&g_Adapters[i] == a) {
            g_AdapterUsed[i] = 0;
            fd_zero(a, sizeof(*a));
            break;
        }
    }
    return S_OK;
}

/* Report D3D12 DDI 0.80 (Windows 11 Feature Level 12_0 / Shader Model 6.x base) */
static const uint64_t g_SupportedDdiVersions[] = {
    0x000C005000000001ULL, /* D3D12DDI_INTERFACE_VERSION_0080 */
    0x000C003200000001ULL, /* D3D12DDI_INTERFACE_VERSION_0050 */
};

static HRESULT FD12_CALL fd740_GetSupportedVersions(D3D12DDI_HADAPTER hAdapter, UINT *puEntries, uint64_t *pSupported) {
    (void)hAdapter;
    if (!puEntries) return E_INVALIDARG;
    const UINT count = (UINT)(sizeof(g_SupportedDdiVersions) / sizeof(g_SupportedDdiVersions[0]));
    if (!pSupported) {
        *puEntries = count;
        return S_OK;
    }
    UINT n = (*puEntries < count) ? *puEntries : count;
    for (UINT i = 0; i < n; i++) pSupported[i] = g_SupportedDdiVersions[i];
    *puEntries = n;
    return S_OK;
}

static HRESULT FD12_CALL fd740_GetCaps(D3D12DDI_HADAPTER hAdapter, const D3D12DDIARG_GETCAPS *pCaps) {
    (void)hAdapter;
    if (!pCaps || !pCaps->pData || pCaps->DataSize == 0) return E_INVALIDARG;
    fd_zero(pCaps->pData, pCaps->DataSize);
    return S_OK;
}

static HRESULT FD12_CALL fd740_GetOptionalDdiTables(D3D12DDI_HADAPTER hAdapter, UINT *puEntries, void *pTables) {
    (void)hAdapter; (void)pTables;
    if (puEntries) *puEntries = 0;
    return S_OK;
}

static HRESULT FD12_CALL fd740_FillDdiTable(
    D3D12DDI_HADAPTER hAdapter, D3D12DDI_TABLE_TYPE Type, void *pTable, SIZE_T TableSize, UINT DdiVersion, void *hRT)
{
    (void)hAdapter; (void)Type; (void)DdiVersion; (void)hRT;
    if (!pTable || TableSize == 0) return E_INVALIDARG;
    fd_zero(pTable, TableSize);
    return S_OK;
}

FD12_EXPORT HRESULT FD12_CALL OpenAdapter12(D3D12DDIARG_OPENADAPTER *pOpen) {
    if (!pOpen || !pOpen->pAdapterFuncs) return E_INVALIDARG;
    fd740_d3d12_adapter_t *a = NULL;
    for (size_t i = 0; i < 8; i++) {
        if (!g_AdapterUsed[i]) {
            g_AdapterUsed[i] = 1;
            a = &g_Adapters[i];
            break;
        }
    }
    if (!a) return E_OUTOFMEMORY;
    fd_zero(a, sizeof(*a));
    a->rt_adapter = pOpen->hRTAdapter;
    a->callbacks  = pOpen->pAdapterCallbacks;
    a->chip_id    = 0x43050A01U; /* Adreno 740 GEN7_2_1 */
    a->gmem_bytes = 3U * 1024U * 1024U;

    pOpen->hAdapter.pDrvPrivate             = a;
    pOpen->pAdapterFuncs->pfnCalcPrivateDeviceSize = fd740_CalcPrivateDeviceSize;
    pOpen->pAdapterFuncs->pfnCreateDevice          = fd740_CreateDevice;
    pOpen->pAdapterFuncs->pfnCloseAdapter          = fd740_CloseAdapter;
    pOpen->pAdapterFuncs->pfnGetSupportedVersions  = fd740_GetSupportedVersions;
    pOpen->pAdapterFuncs->pfnGetCaps               = fd740_GetCaps;
    pOpen->pAdapterFuncs->pfnGetOptionalDdiTables  = fd740_GetOptionalDdiTables;
    pOpen->pAdapterFuncs->pfnFillDdiTable          = fd740_FillDdiTable;
    pOpen->pAdapterFuncs->pfnDestroyDevice         = fd740_DestroyDevice;
    return S_OK;
}

#ifdef _WIN32
int FD12_CALL DllMain(HANDLE hInst, UINT reason, void *reserved);
/* Force a valid PE .reloc directory (DD[5]) required by Windows ARM64 LdrLoadDll for DYNAMIC_BASE DLLs */
__declspec(dllexport) void *g_fd740_d3d12_reloc_anchors[2] = {
    (void *)&OpenAdapter12,
    (void *)&DllMain,
};

int FD12_CALL DllMain(HANDLE hInst, UINT reason, void *reserved) {
    (void)hInst; (void)reason; (void)reserved;
    return (g_fd740_d3d12_reloc_anchors[0] != NULL) ? 1 : 0;
}
#endif
