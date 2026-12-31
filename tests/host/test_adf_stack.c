/*
 * test_adf_stack.c — чей буфер стека (ipradio_adf_stack.c, R-04).
 *
 * ADF выделяет буфер под стек и зовёт нашу функцию. При ошибке он
 * освобождает буфер сам (audio_thread.c, audio_thread_create_error),
 * при успехе - никогда. Значит освобождать должны мы и только при
 * успехе: дважды освобождённая память портит кучу, и прибор падает
 * позже и в другом месте.
 */

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_heap_caps.h"

static int s_pass, s_fail;

static void check(bool ok, const char *what)
{
    if (ok) {
        s_pass++;
        printf("I (adf)   ok   %s\n", what);
    } else {
        s_fail++;
        printf("E (adf)   ОТКАЗ %s\n", what);
    }
}

/* --- то, чего нет в заглушках -------------------------------------- */

typedef uint8_t StackType_t;
typedef struct { int unused; } StaticTask_t;
typedef struct {
    TaskFunction_t  pvTaskCode;
    const char     *pcName;
    uint32_t        usStackDepth;
    void           *pvParameters;
    UBaseType_t     uxPriority;
    StackType_t    *puxStackBuffer;
} TaskParameters_t;
#define portPRIVILEGE_BIT 0x80000000u

static bool        s_no_memory, s_no_task;
static const void *s_adf_buffer;
static int         s_adf_freed;

static void *t_malloc(size_t n, uint32_t caps)
{
    return s_no_memory ? NULL : heap_caps_malloc(n, caps);
}

static void t_free(void *p)
{
    if (p && p == s_adf_buffer) {
        s_adf_freed++;          /* сам буфер освободит тест */
        return;
    }
    heap_caps_free(p);
}

static TaskHandle_t xTaskCreateStaticPinnedToCore(
    TaskFunction_t f, const char *name, uint32_t stack, void *arg,
    UBaseType_t prio, StackType_t *buf, StaticTask_t *tcb, BaseType_t core)
{
    return s_no_task ? NULL : (TaskHandle_t) tcb;
}

BaseType_t xTaskCreateRestrictedPinnedToCore(const TaskParameters_t *const def,
                                             TaskHandle_t *out,
                                             const BaseType_t core);

#define heap_caps_malloc t_malloc
#define heap_caps_free   t_free
#include "ipradio_adf_stack.c"

/* --- проверки ------------------------------------------------------- */

/* Запустить задачу; сколько раз освободили буфер ADF. */
static int freed_by(const char *name, BaseType_t want)
{
    static uint8_t buffer[64];
    TaskHandle_t h = NULL;
    TaskParameters_t def = {
        .pcName = name, .usStackDepth = 64, .puxStackBuffer = buffer,
    };
    s_adf_buffer = buffer;
    s_adf_freed  = 0;
    BaseType_t got = xTaskCreateRestrictedPinnedToCore(&def, &h, 0);
    return got == want ? s_adf_freed : -1;
}

bool test_adf_stack_run(void)
{
    printf("W (adf) === стеки задач ADF ===\n");

    s_no_memory = true;
    check(freed_by("http", pdFAIL) == 0, "нет памяти: буфер оставлен ADF");
    s_no_memory = false;

    s_no_task = true;
    check(freed_by("http", pdFAIL) == 0, "задача не создалась: оставлен ADF");
    s_no_task = false;

    check(freed_by("http", pdPASS) == 1, "успех: освобождён, и один раз");
    check(freed_by("http", pdPASS) == 1, "повторный запуск: тоже");

    char name[8];
    for (int i = 1; i < SLOT_MAX; i++) {
        snprintf(name, sizeof(name), "t%d", i);
        freed_by(name, pdPASS);
    }
    check(freed_by("лишняя", pdFAIL) == 0, "слоты кончились: оставлен ADF");

    if (s_fail == 0) {
        printf("W (adf) === сошлось всё: %d проверок ===\n", s_pass);
    } else {
        printf("E (adf) === ОТКАЗОВ %d из %d ===\n", s_fail, s_pass + s_fail);
    }
    return s_fail == 0;
}
