#!/usr/bin/env python3
"""
RTOS OSS (FreeRTOS-Kernel & Zephyr RTOS) Hard 10-Question Source Code Analysis Suite.
Evaluates Mistral 5 NemoChonk-Nano-95B on realistic kernel bugs, memory ordering,
interrupt safety, allocator pointer corruption, DMA coherency, and RTOS API contracts.
"""
import argparse
import json
import os
import statistics
import time
import urllib.request

DEFAULT_URL = "http://127.0.0.1:18080/v1/chat/completions"
DEFAULT_MODEL = "nemochonk-nano-95b-mxfp4"

SYSTEM_PROMPT = (
    "あなたは組込みRTOS（FreeRTOS / Zephyr）のカーネル開発・レビューの専門家です。"
    "提示されたCソースコードと前提条件を厳密に解析し、"
    "①バグ・問題点の正確な特定（該当箇所・根本原因）、"
    "②具体的な実行トレース／破綻シナリオ、"
    "③正しい修正コードまたは設計改善案、"
    "を日本語で論理的かつ簡潔に回答してください。推測や曖昧な一般論ではなく、コードの行と数値・状態遷移に基づいて述べてください。"
)

QUESTIONS = [
    {
        "id": "Q01_freertos_priority_inheritance",
        "rtos": "FreeRTOS",
        "topic": "Priority Inheritance / Multiple Mutexes",
        "prompt": """以下のFreeRTOS風のミューテックス解放・優先度復元コードに潜む問題を解析してください。

```c
// タスク状態: uxBasePriority (本来の優先度), uxPriority (現在優先度), uxMutexesHeld (保持数)
void xTaskPriorityDisinherit_Buggy(TCB_t *pxMutexHolder) {
    if (pxMutexHolder == NULL) return;

    pxMutexHolder->uxMutexesHeld--;

    // 優先度継承で引き上げられていれば元の優先度に戻す
    if (pxMutexHolder->uxPriority != pxMutexHolder->uxBasePriority) {
        pxMutexHolder->uxPriority = pxMutexHolder->uxBasePriority;
        prvResetTaskReadyListPriority(pxMutexHolder);
    }
}
```

前提:
- タスクL（base=1）が Mutex M1 を取得し、続けて Mutex M2 を取得。
- タスクH（base=4、最高優先度）が M1 でブロックされ、L は優先度 4 に継承。
- タスクM（base=2）が Ready 状態で実行待ち。
- L が先に M2 を解放した。

質問:
1. 上記コードのバグと、M2解放直後に起きる具体的な実行トレース（L/M/Hの状態遷移）を示せ。
2. FreeRTOS本家の `xTaskPriorityDisinherit()` が採っている「遅延解除（簡略化）」設計の理由と条件、および修正コードを示せ。""",
    },
    {
        "id": "Q02_freertos_cortexm_nvic",
        "rtos": "FreeRTOS",
        "topic": "Cortex-M NVIC Priority & FromISR Yield",
        "prompt": """以下のCortex-M4（NVIC優先度ビット数=4bit、0が最高優先度）＋FreeRTOSのコードに潜む2つの重大なバグを解析してください。

```c
#define configLIBRARY_MAX_SYSCALL_INTERRUPT_PRIORITY 5
#define configMAX_SYSCALL_INTERRUPT_PRIORITY (configLIBRARY_MAX_SYSCALL_INTERRUPT_PRIORITY << 4) // 0x50

extern QueueHandle_t xRxQueue;

void dma_init(void) {
    NVIC_SetPriority(DMA1_Stream0_IRQn, 2);
    NVIC_EnableIRQ(DMA1_Stream0_IRQn);
}

void DMA1_Stream0_IRQHandler(void) {
    BaseType_t xHigherPriorityTaskWoken = pdFALSE;
    uint8_t byte = DMA_ReadByte();

    xQueueSendFromISR(xRxQueue, &byte, &xHigherPriorityTaskWoken);

    DMA_ClearFlag();
    // ここで関数終了
}
```

質問:
1. 2つのバグそれぞれについて、該当行とハードウェア／カーネル内部で起きる現象（BASEPRIとの関係・スケジューリング遅延）を正確に説明せよ。
2. 正しい修正コードを示せ。""",
    },
    {
        "id": "Q03_freertos_tick_wraparound",
        "rtos": "FreeRTOS",
        "topic": "32-bit Tick Wraparound & Delayed Lists",
        "prompt": """以下のFreeRTOSタイマー待ち処理に潜むバグを解析してください。

```c
typedef uint32_t TickType_t;
extern volatile TickType_t xTickCount; // 1 tick = 1ms

void wait_ticks_buggy(TickType_t ticks) {
    TickType_t xWakeTime = xTickCount + ticks;
    while (1) {
        if (xTickCount >= xWakeTime) {
            break;
        }
        taskYIELD();
    }
}
```

前提:
- 呼び出し時点で `xTickCount = 0xFFFFFFF0`、`ticks = 0x20` (32ms)。

質問:
1. 上記コードの具体的な値トレースを示し、何が起きるか説明せよ。
2. 符号なし減算を使った正しい判定式（修正コード）を示し、なぜラップアラウンドしても成立するか説明せよ（また、`ticks` が大きすぎる場合の限界条件も述べよ）。
3. FreeRTOS本家のカーネル内部が遅延タスクのラップアラウンドをどう管理しているか（2本立てのDelayed List）説明せよ。""",
    },
    {
        "id": "Q04_freertos_tickless_idle",
        "rtos": "FreeRTOS",
        "topic": "Tickless Idle Lost Wakeup & PRIMASK/WFI",
        "prompt": """以下のCortex-M向け `vPortSuppressTicksAndSleep`（Tickless Idle）実装に潜む **2箇所の Lost Wakeup レースコンディション** を解析してください。

```c
void vPortSuppressTicksAndSleep_Buggy(TickType_t xExpectedIdleTime) {
    if (eTaskConfirmSleepModeStatus() == eAbortSleep) {
        return;
    }

    __disable_irq(); // CPSID I (PRIMASK = 1)
    configure_lptim_wakeup(xExpectedIdleTime);

    __enable_irq();  // CPSIE I (PRIMASK = 0)
    __DSB();
    __WFI();
    __ISB();

    uint32_t elapsed = read_lptim_elapsed();
    vTaskStepTick(elapsed);
}
```

質問:
1. 2箇所の Lost Wakeup が発生する正確なウィンドウ（どの行とどの行の間か）と、それぞれで割り込みが入った場合の具体的な破綻シナリオを説明せよ。
2. Cortex-Mアーキテクチャの `WFI` 命令と `PRIMASK=1` の関係を踏まえた正しい修正手順・コードを示せ。""",
    },
    {
        "id": "Q05_zephyr_smp_spsc_ordering",
        "rtos": "Zephyr / ARM64 SMP",
        "topic": "Lockless SPSC Ring Buffer Memory Ordering",
        "prompt": """以下のZephyr SMP（ARM64 デュアルコア）上で動作するロックレスSPSC（1生産者・1消費者）リングバッファのバグを解析してください。

```c
#define RING_SIZE 16 // 2の冪乗

struct spsc_ring {
    uint32_t buf[RING_SIZE];
    volatile uint32_t head; // Producerが更新
    volatile uint32_t tail; // Consumerが更新
};

bool spsc_push(struct spsc_ring *r, uint32_t val) {
    uint32_t h = r->head;
    uint32_t next = (h + 1) & (RING_SIZE - 1);
    if (next == r->tail) return false;
    r->buf[h] = val;
    r->head = next;
    return true;
}

bool spsc_pop(struct spsc_ring *r, uint32_t *out) {
    uint32_t t = r->tail;
    if (t == r->head) return false;
    *out = r->buf[t];
    r->tail = (t + 1) & (RING_SIZE - 1);
    return true;
}
```

質問:
1. C言語の `volatile` がARM64 SMP環境でこのリングバッファを保護できない理由と、`spsc_push` / `spsc_pop` で起き得る具体的なメモリ並べ替え（古いデータ読み出し／未書込スロット上書き）のトレースを示せ。
2. C11アトミック（またはRelease/Acquireメモリオーダー）を用いた正しい修正コードを示し、どの操作に `memory_order_release` / `memory_order_acquire` / `memory_order_relaxed` を付けるべきか理由とともに述べよ。""",
    },
    {
        "id": "Q06_zephyr_sys_workq_deadlock",
        "rtos": "Zephyr",
        "topic": "System Workqueue Single-Thread FIFO Deadlock",
        "prompt": """以下のZephyrコードは一定負荷で永久にハングアップします。原因と回避設計を解析してください。

```c
K_SEM_DEFINE(io_done_sem, 0, 1);

static struct k_work work_producer;
static struct k_work work_completer;

static void completer_handler(struct k_work *work) {
    ARG_UNUSED(work);
    // 完了通知
    k_sem_give(&io_done_sem);
}

static void producer_handler(struct k_work *work) {
    ARG_UNUSED(work);
    start_async_spi_transfer();
    // SPI完了ISRから k_work_submit(&work_completer) が呼ばれる前提
    k_sem_take(&io_done_sem, K_FOREVER);
    process_spi_data();
}

void spi_done_isr(const void *arg) {
    ARG_UNUSED(arg);
    k_work_submit(&work_completer);
}

void trigger_io(void) {
    k_work_init(&work_producer, producer_handler);
    k_work_init(&work_completer, completer_handler);
    k_work_submit(&work_producer);
}
```

質問:
1. デッドロックが発生する正確なメカニズム（`k_sys_work_q` のスレッド構成とキュー実行順を含む）と、実行トレースを示せ。
2. 最小変更でデッドロックを解消する設計と、より安全なアーキテクチャ改善案（2つ以上）および修正コードを示せ。""",
    },
    {
        "id": "Q07_zephyr_mutex_timer_abba",
        "rtos": "Zephyr",
        "topic": "AB-BA Deadlock & k_mutex in k_timer ISR",
        "prompt": """以下のZephyrコードには2つの重大な設計・規約違反があります。それぞれ解析してください。

```c
K_MUTEX_DEFINE(mtx_sensor);
K_MUTEX_DEFINE(mtx_log);

void thread_a(void) {
    while (1) {
        k_mutex_lock(&mtx_sensor, K_FOREVER);
        k_sleep(K_MSEC(5));
        k_mutex_lock(&mtx_log, K_FOREVER);
        write_log_from_sensor();
        k_mutex_unlock(&mtx_log);
        k_mutex_unlock(&mtx_sensor);
    }
}

void thread_b(void) {
    while (1) {
        k_mutex_lock(&mtx_log, K_FOREVER);
        k_sleep(K_MSEC(5));
        k_mutex_lock(&mtx_sensor, K_FOREVER);
        flush_sensor_log();
        k_mutex_unlock(&mtx_sensor);
        k_mutex_unlock(&mtx_log);
    }
}

void watchdog_timer_cb(struct k_timer *timer) {
    ARG_UNUSED(timer);
    if (k_mutex_lock(&mtx_log, K_NO_WAIT) == 0) {
        log_heartbeat();
        k_mutex_unlock(&mtx_log);
    }
}
```

質問:
1. 2つの問題点（スレッド間のデッドロック、および `k_timer` コールバックでの `k_mutex_lock(..., K_NO_WAIT)` が禁止されている理由）を正確に説明せよ。
2. それぞれに対する正しい修正コード／設計を示せ。""",
    },
    {
        "id": "Q08_freertos_heap4_coalesce",
        "rtos": "FreeRTOS",
        "topic": "heap_4 Free-List Coalescing Pointer Corruption",
        "prompt": """以下のFreeRTOS `heap_4.c` 風のフリーリスト挿入・後方結合コードに潜む **2つの致命的バグ** を解析してください。

```c
#define xBlockAllocatedBit  ((size_t)1 << 31)

typedef struct A_BLOCK_LINK {
    struct A_BLOCK_LINK *pxNextFreeBlock;
    size_t xBlockSize;
} BlockLink_t;

void prvInsertBlockIntoFreeList_Buggy(BlockLink_t *pxBlockToInsert, BlockLink_t *xStart) {
    BlockLink_t *pxIterator;
    uint8_t *puc;

    // 1. 挿入位置探索
    for (pxIterator = xStart;
         pxIterator->pxNextFreeBlock < pxBlockToInsert;
         pxIterator = pxIterator->pxNextFreeBlock) {
        // nothing
    }

    // 2. 前方ブロックとの結合（正常とする）
    puc = (uint8_t *)pxIterator;
    if ((puc + pxIterator->xBlockSize) == (uint8_t *)pxBlockToInsert) {
        pxIterator->xBlockSize += pxBlockToInsert->xBlockSize; // ★要確認
        pxBlockToInsert = pxIterator;
    }

    // 3. 後方ブロックとの結合
    puc = (uint8_t *)pxBlockToInsert;
    if ((puc + pxBlockToInsert->xBlockSize) == (uint8_t *)pxIterator->pxNextFreeBlock) {
        pxBlockToInsert->xBlockSize += pxIterator->pxNextFreeBlock->xBlockSize;
        pxBlockToInsert->pxNextFreeBlock = pxIterator->pxNextFreeBlock->pxNextFreeBlock;
    } else {
        pxBlockToInsert->pxNextFreeBlock = pxIterator->pxNextFreeBlock;
    }

    // 4. リストリンク更新（常に実行）
    pxIterator->pxNextFreeBlock = pxBlockToInsert;
}
```

前提:
- `xStart` → BlockA(`0x1000`, size=`0x40`) → BlockC(`0x1080`, size=`0x40`) → `pxEnd`(`0x2000`, size=`0`)。
- 解放する `pxBlockToInsert` は BlockB(`0x1040`, raw `xBlockSize = 0x80000040`、すなわち `xBlockAllocatedBit` が立ったまま渡されたと仮定)。

質問:
1. 上記コードにある2つのバグを、アドレス `0x1000` / `0x1040` / `0x1080` を使った具体トレースで示せ（特に前方結合＋後方結合が同時に起きたときの `pxIterator->pxNextFreeBlock` がどう壊れるか）。
2. 正しい修正コードを示せ。""",
    },
    {
        "id": "Q09_cortexm7_dma_dcache",
        "rtos": "FreeRTOS / Cortex-M7",
        "topic": "DMA & D-Cache Line Sharing Coherency",
        "prompt": """以下のCortex-M7（D-Cacheラインサイズ = 32 bytes、Write-Back / Write-Allocate）環境でのDMA受信コードに潜むキャッシュコヒーレンシバグを解析してください。

```c
// リンカ配置: 隣接して配置されている
static uint8_t rx_buf[48];
static volatile uint32_t status_flag = 0; // 同じ32Bライン後半に配置

void receive_packet_dma(void) {
    status_flag = 1; // 受信中フラグ（D-Cache上はdirty）

    start_dma_rx(rx_buf, sizeof(rx_buf)); // ペリフェラルがSRAMのrx_buf[0..47]へ直接書込
    wait_dma_complete();

    // DMA完了後にキャッシュを破棄して新データを読むつもり
    SCB_InvalidateDCache_by_Addr((uint32_t *)rx_buf, sizeof(rx_buf));

    if (status_flag == 1 && rx_buf[0] == 0xAA) {
        handle_packet(rx_buf, sizeof(rx_buf));
    }
}
```

質問:
1. `rx_buf[48]` と `status_flag` が 32B キャッシュラインを共有すること（および開始アドレスの非アライン／サイズが32B倍数でないこと）によって起きる **2方向のメモリ破壊**（①Invalidateによる `status_flag` 喪失、②DMA完了前後のWrite-backによる `rx_buf` 上書き）を具体的に説明せよ。
2. 正しい変数宣言（アラインメント・パディング）と、Clean / Invalidate の正確な呼び出しタイミングを含む修正コードを示せ。""",
    },
    {
        "id": "Q10_freertos_eventgroup_isr",
        "rtos": "FreeRTOS",
        "topic": "xEventGroupSetBitsFromISR Deferral & Lost Events",
        "prompt": """以下のFreeRTOSの高速ISR（10kHz周期＝100μs間隔）コードに潜む問題点を解析してください。

```c
extern EventGroupHandle_t xEvtGroup;
#define BIT_SAMPLE_READY (1UL << 0)
#define BIT_OVERFLOW     (1UL << 1)

void ADC_IRQHandler(void) {
    BaseType_t xHigherPriorityTaskWoken = pdFALSE;
    uint32_t status = ADC_GetStatus();

    if (status & ADC_ST_EOC) {
        xEventGroupSetBitsFromISR(xEvtGroup, BIT_SAMPLE_READY, &xHigherPriorityTaskWoken);
    }
    if (status & ADC_ST_OVR) {
        xEventGroupSetBitsFromISR(xEvtGroup, BIT_OVERFLOW, &xHigherPriorityTaskWoken);
    }

    ADC_ClearFlags(status);
    portYIELD_FROM_ISR(xHigherPriorityTaskWoken);
}
```

質問:
1. `xEventGroupSetBitsFromISR()` が FreeRTOS 内部で「即時ビットセットできない」理由（非決定的処理と Timer Daemon タスクへの遅延委譲 `xTimerPendFunctionCallFromISR`）を説明せよ。
2. 10kHz ISR で上記コードが引き起こす問題（特に戻り値 `pdFAIL` 無視による Lost Event、およびビットセット順序・遅延）を説明せよ。
3. このユースケースでより適切・高速（O(1)・キュー不要）な FreeRTOS API（`xTaskNotifyFromISR` 等）を使った修正コードを示せ。""",
    },
]


def call_chat(url, model, prompt, max_tokens=6144, reasoning_effort="low", api_key=None, timeout=600):
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "reasoning_effort": reasoning_effort,
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    dt = time.perf_counter() - t0
    choice = data["choices"][0]
    msg = choice["message"]
    content = msg.get("content", "")
    reasoning = msg.get("reasoning_content", "")
    usage = data.get("usage", {})
    pt = usage.get("prompt_tokens", 0)
    ct = usage.get("completion_tokens", 0)
    finish = choice.get("finish_reason", "")
    tps = (ct / dt) if dt > 0 else 0.0
    return {
        "content": content,
        "reasoning_len": len(reasoning),
        "prompt_tokens": pt,
        "completion_tokens": ct,
        "elapsed_s": round(dt, 2),
        "decode_tok_s_wall": round(tps, 2),
        "finish_reason": finish,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--max-tokens", type=int, default=6144)
    ap.add_argument("--reasoning-effort", default="low")
    ap.add_argument("--api-key", default=None)
    ap.add_argument("--out", default="bench/results/nemochonk_rtos_hard10.json")
    args = ap.parse_args()

    results = []
    for i, q in enumerate(QUESTIONS, 1):
        print(f"[{i}/{len(QUESTIONS)}] Running {q['id']} ({q['rtos']} / {q['topic']})...", flush=True)
        res = call_chat(args.url, args.model, q["prompt"], max_tokens=args.max_tokens, reasoning_effort=args.reasoning_effort, api_key=args.api_key)
        entry = {
            "id": q["id"],
            "rtos": q["rtos"],
            "topic": q["topic"],
            "prompt_tokens": res["prompt_tokens"],
            "completion_tokens": res["completion_tokens"],
            "reasoning_len": res["reasoning_len"],
            "elapsed_s": res["elapsed_s"],
            "decode_tok_s_wall": res["decode_tok_s_wall"],
            "finish_reason": res["finish_reason"],
            "output": res["content"],
        }
        results.append(entry)
        print(
            f"   -> {res['completion_tokens']} tok in {res['elapsed_s']:.2f}s "
            f"({res['decode_tok_s_wall']:.1f} tok/s wall) content_len={len(res['content'])} "
            f"think_len={res['reasoning_len']} finish={res['finish_reason']}",
            flush=True,
        )

    out_dir = os.path.dirname(args.out)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    summary = {
        "model": args.model,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "total_questions": len(results),
        "median_tok_s_wall": round(statistics.median(r["decode_tok_s_wall"] for r in results), 2),
        "total_completion_tokens": sum(r["completion_tokens"] for r in results),
        "results": results,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(f"\nSaved to {args.out} (median={summary['median_tok_s_wall']} tok/s wall, total_tok={summary['total_completion_tokens']})")


if __name__ == "__main__":
    main()
