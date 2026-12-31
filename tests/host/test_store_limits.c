/*
 * test_store_limits.c — формат хранилища в плохих условиях:
 * не хватило памяти при записи, негодные числа в файле.
 *
 * Обычная печать и разбор проверяются в ipradio_selftest.c.
 */

#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "ipradio_store_format.h"

static int s_pass, s_fail;

static void check(bool ok, const char *what)
{
    if (ok) {
        s_pass++;
        printf("I (limits)   ok   %s\n", what);
    } else {
        s_fail++;
        printf("E (limits)   ОТКАЗ %s\n", what);
    }
}

/* --- память кончается на выделении с номером s_fail_at -------------- */

static int s_alloc, s_fail_at;

static void *weak_malloc(size_t n)
{
    return (++s_alloc == s_fail_at) ? NULL : malloc(n);
}

static void fill(ipradio_store_t *st)
{
    ipradio_store_fill_defaults(st);
    for (int i = 0; i < 3; i++) {
        st->fm[i].used     = true;
        st->fm[i].type     = IPRADIO_MODE_FM;
        st->fm[i].freq_khz = 100000;
        snprintf(st->fm[i].name, sizeof(st->fm[i].name), "Эфир %d", i);
        st->net[i].used = true;
        st->net[i].type = IPRADIO_MODE_NET;
        snprintf(st->net[i].name, sizeof(st->net[i].name), "Сеть %d", i);
        snprintf(st->net[i].url, sizeof(st->net[i].url), "http://s/%d", i);
    }
}

/* Файл либо полный, либо никакого. Неполный прошёл бы проверку суммы
 * (она считается от него же) и затёр бы станции (R-15). */
static void test_out_of_memory(void)
{
    static ipradio_store_t st;
    fill(&st);
    char *full = ipradio_store_build(&st, 7);

    cJSON_Hooks hooks = { weak_malloc, free };
    cJSON_InitHooks(&hooks);

    int refused = 0, partial = 0;
    for (s_fail_at = 1; ; s_fail_at++) {
        s_alloc = 0;
        char *text = ipradio_store_build(&st, 7);
        bool reached = s_alloc >= s_fail_at;
        if (!text) {
            refused++;
        } else {
            partial += strcmp(text, full) != 0;
            free(text);
        }
        if (!reached) {
            break;              /* выделений меньше - отказа не было */
        }
    }
    cJSON_InitHooks(NULL);
    free(full);

    printf("I (limits) отказов памяти устроено: %d\n", s_fail_at - 1);
    check(s_fail_at > 100, "отказ устраивали на каждом выделении");
    check(partial == 0, "неполный файл не получается никогда");
    check(refused == s_fail_at - 1, "каждый отказ памяти виден вызывающему");
}

/* --- числа ----------------------------------------------------------- */

/* Собрать файл с такими настройками и разобрать его. */
static bool parse_settings(const char *settings, ipradio_store_t *out)
{
    char body[400], doc[500];
    uint32_t gen;
    snprintf(body, sizeof(body), "{\"generation\":1,\"settings\":%s}", settings);
    snprintf(doc, sizeof(doc), "{\"crc\":\"%08x\",\"payload\":%s}",
             (unsigned) ipradio_store_crc(body), body);
    return ipradio_store_parse(doc, out, &gen);
}

static void test_numbers(void)
{
    static ipradio_store_t st;

    check(parse_settings("{\"volume\":300,\"brightness\":300,"
                         "\"last_preset_fm\":300,\"last_preset_net\":9}", &st),
          "файл с большими числами читается");
    check(st.settings.volume == 100, "громкость 300 - это 100, а не 44");
    check(st.settings.brightness == 100, "яркость тоже");
    check(st.settings.last_preset_fm == -1 && st.settings.last_preset_net == -1,
          "ячейки с таким номером нет - не стоим ни на какой");

    parse_settings("{\"volume\":-5,\"brightness\":-5}", &st);
    check(st.settings.volume == 0 && st.settings.brightness == 0,
          "отрицательные - это ноль");

    parse_settings("{\"volume\":55,\"brightness\":70,"
                   "\"last_preset_fm\":8,\"last_preset_net\":1}", &st);
    check(st.settings.volume == 55 && st.settings.brightness == 70 &&
          st.settings.last_preset_fm == 8 && st.settings.last_preset_net == 1,
          "годные числа не тронуты");
}

bool test_store_limits_run(void)
{
    printf("W (limits) === формат хранилища в плохих условиях ===\n");
    test_out_of_memory();
    test_numbers();
    if (s_fail == 0) {
        printf("W (limits) === сошлось всё: %d проверок ===\n", s_pass);
    } else {
        printf("E (limits) === ОТКАЗОВ %d из %d ===\n", s_fail, s_pass + s_fail);
    }
    return s_fail == 0;
}
