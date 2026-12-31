/*
 * test_storage.c — проверки НАСТОЯЩЕГО ipradio_storage.c.
 *
 * Остальные наборы пользуются подделкой fakes/fake_storage.c, и сам
 * модуль карты до 2026-12-31 не проверялся ничем. А именно он решает,
 * уцелеют ли станции при сбое карты и обрыве питания.
 *
 * Карта здесь - несколько буферов в памяти. Файловые вызовы модуля
 * (fopen, fsync, rename...) подменены макросами, и исходник включён
 * прямо сюда: так не приходится менять его ради теста. Поэтому же
 * это отдельная программа: имена функций те же, что у подделки.
 *
 * Поведение карты повторяет FATFS из ESP-IDF 5.5.3 (vfs_fat.c):
 *   - rename поверх существующего файла не работает;
 *   - ошибка видна по коду возврата и errno, «файла нет» - ENOENT;
 *   - до fsync данные на носитель не попали и при обрыве пропадают.
 *
 * ЧЕГО ЭТИМ НЕ ПРОВЕРИТЬ: настоящую карту, её скорость и то, что
 * остаётся в таблице файлов при обрыве посреди записи сектора.
 */

#include <errno.h>
#include <inttypes.h>
#include <setjmp.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "esp_vfs_fat.h"

/* ------------------------------------------------------------------ *
 *  Поддельная карта
 * ------------------------------------------------------------------ */

#define T_FILES 10

typedef struct {
    bool   exists;
    char   name[48];
    char   data[20000];
    size_t len;          /* что видит программа          */
    size_t durable;      /* что уже дошло до носителя    */
} t_file_t;

typedef struct {
    t_file_t *f;
    size_t    pos;
} t_stream_t;

static t_file_t s_disk[T_FILES];
static int      s_open_streams;

/* Поломки. Имя файла - для каких вызовов, NULL - ни для каких. */
static const char *s_bad_read;        /* fopen на чтение: EIO         */
static const char *s_short_read;      /* fread отдаёт половину        */
static const char *s_bad_malloc_for;  /* нет памяти при чтении файла  */
static bool s_no_card;
static bool s_fail_flush, s_fail_sync, s_fail_close, s_fail_rename;
static bool s_fail_unlink;
static bool s_spoil_write;            /* записалось не то, ошибки нет */

/* Обрыв питания на шаге с номером s_cut_at (0 - не обрывать). */
static int     s_step, s_cut_at;
static jmp_buf s_cut;
static const char *s_last_opened;

static void step(void)
{
    if (s_cut_at && ++s_step == s_cut_at) {
        longjmp(s_cut, 1);
    }
}

static t_file_t *t_find(const char *name)
{
    for (int i = 0; i < T_FILES; i++) {
        if (s_disk[i].exists && strcmp(s_disk[i].name, name) == 0) {
            return &s_disk[i];
        }
    }
    return NULL;
}

static bool same(const char *fault, const char *name)
{
    return fault && strcmp(fault, name) == 0;
}

static t_stream_t *t_fopen(const char *name, const char *mode)
{
    static t_stream_t pool[8];
    t_file_t *f = t_find(name);

    if (mode[0] == 'r') {
        if (same(s_bad_read, name)) {
            errno = EIO;
            return NULL;
        }
        if (!f) {
            errno = ENOENT;
            return NULL;
        }
    } else {
        step();
        for (int i = 0; !f && i < T_FILES; i++) {
            if (!s_disk[i].exists) {
                f = &s_disk[i];
                f->exists = true;
                snprintf(f->name, sizeof(f->name), "%s", name);
            }
        }
        f->len = f->durable = 0;
    }
    t_stream_t *s = &pool[s_open_streams++];
    s->f = f;
    s->pos = 0;
    s_last_opened = f->name;
    return s;
}

static int t_fseek(t_stream_t *s, long off, int whence)
{
    s->pos = (whence == SEEK_END) ? s->f->len + (size_t) off : (size_t) off;
    return 0;
}

static long t_ftell(t_stream_t *s) { return (long) s->pos; }

static size_t t_fread(void *dst, size_t sz, size_t n, t_stream_t *s)
{
    size_t want = sz * n, have = s->f->len - s->pos;
    if (want > have) {
        want = have;
    }
    if (same(s_short_read, s->f->name)) {
        want /= 2;
        errno = EIO;
    }
    memcpy(dst, s->f->data + s->pos, want);
    s->pos += want;
    return want / sz;
}

static size_t t_fwrite(const void *src, size_t sz, size_t n, t_stream_t *s)
{
    step();
    memcpy(s->f->data + s->pos, src, sz * n);
    s->pos += sz * n;
    s->f->len = s->pos;
    if (s_spoil_write) {
        s->f->data[s->f->len / 2] ^= 1;
    }
    return n;
}

static int t_fflush(t_stream_t *s)
{
    (void) s;
    if (s_fail_flush) {
        errno = EIO;
        return EOF;
    }
    return 0;
}

static int t_fsync(t_stream_t *s)
{
    step();
    if (s_fail_sync) {
        errno = EIO;
        return -1;
    }
    s->f->durable = s->f->len;
    return 0;
}

static int t_fclose(t_stream_t *s)
{
    s_open_streams--;
    (void) s;
    if (s_fail_close) {
        errno = EIO;
        return EOF;
    }
    return 0;
}

static int t_unlink(const char *name)
{
    step();
    t_file_t *f = t_find(name);
    if (!f) {
        errno = ENOENT;
        return -1;
    }
    if (s_fail_unlink) {
        errno = EIO;
        return -1;
    }
    f->exists = false;
    return 0;
}

static int t_rename(const char *from, const char *to)
{
    step();
    t_file_t *f = t_find(from);
    if (!f) {
        errno = ENOENT;
        return -1;
    }
    if (s_fail_rename) {
        errno = EIO;
        return -1;
    }
    if (t_find(to)) {
        errno = EEXIST;           /* как FATFS */
        return -1;
    }
    snprintf(f->name, sizeof(f->name), "%s", to);
    return 0;
}

static void *t_malloc(size_t n)
{
    if (s_last_opened && s_open_streams > 0 &&
        same(s_bad_malloc_for, s_last_opened)) {
        return NULL;
    }
    return malloc(n);
}

esp_err_t esp_vfs_fat_sdmmc_mount(const char *path, const sdmmc_host_t *host,
                                  const sdmmc_slot_config_t *slot,
                                  const esp_vfs_fat_sdmmc_mount_config_t *cfg,
                                  sdmmc_card_t **out)
{
    static sdmmc_card_t card = { { 1000, 512 } };
    (void) path; (void) host; (void) slot; (void) cfg;
    if (s_no_card) {
        return ESP_ERR_TIMEOUT;
    }
    *out = &card;
    return ESP_OK;
}

esp_err_t esp_vfs_fat_sdcard_unmount(const char *path, sdmmc_card_t *card)
{
    (void) path; (void) card;
    return ESP_OK;
}

/* ------------------------------------------------------------------ *
 *  Сам модуль
 * ------------------------------------------------------------------ */

#define FILE    t_stream_t
#define fopen   t_fopen
#define fseek   t_fseek
#define ftell   t_ftell
#define fread   t_fread
#define fwrite  t_fwrite
#define fflush  t_fflush
#define fileno(f) (f)
#define fsync   t_fsync
#define fclose  t_fclose
#define unlink  t_unlink
#define rename  t_rename
#define malloc  t_malloc

/* Пока ждём замок, успевает случиться отключение карты (R-28). */
#include "freertos/semphr.h"
static bool s_shutdown_while_waiting;
static int  s_locks;
static BaseType_t t_take(SemaphoreHandle_t s, TickType_t t);
static BaseType_t t_give(SemaphoreHandle_t s);
#define xSemaphoreTake t_take
#define xSemaphoreGive t_give

#include "ipradio_storage.c"

static BaseType_t t_take(SemaphoreHandle_t s, TickType_t t)
{
    (void) s; (void) t;
    if (s_shutdown_while_waiting) {
        s_shutdown_while_waiting = false;
        ipradio_storage_shutdown();
    }
    s_locks++;
    return pdTRUE;
}

static BaseType_t t_give(SemaphoreHandle_t s)
{
    (void) s;
    s_locks--;
    return pdTRUE;
}

#undef malloc

/* ------------------------------------------------------------------ *
 *  Подсобное
 * ------------------------------------------------------------------ */

static int s_pass, s_fail;

static void check(bool ok, const char *what)
{
    if (ok) {
        s_pass++;
        printf("I (storage)   ok   %s\n", what);
    } else {
        s_fail++;
        printf("E (storage)   ОТКАЗ %s\n", what);
    }
}

static void faults_off(void)
{
    s_bad_read = s_short_read = s_bad_malloc_for = NULL;
    s_no_card = false;
    s_fail_flush = s_fail_sync = s_fail_close = false;
    s_fail_rename = s_fail_unlink = s_spoil_write = false;
    s_cut_at = s_step = 0;
    s_open_streams = 0;
    s_locks = 0;            /* обрыв питания обрывает и запись под замком */
}

static void new_card(void)
{
    faults_off();
    memset(s_disk, 0, sizeof(s_disk));
}

/* Перезапуск прибора: в памяти ничего, на карте - что дошло. */
static void reboot(void)
{
    faults_off();
    for (int i = 0; i < T_FILES; i++) {
        s_disk[i].len = s_disk[i].durable;
    }
    ipradio_storage_init();
}

static esp_err_t put_station(int cell, const char *name)
{
    ipradio_store_t *st = ipradio_storage_edit_begin();
    if (!st) {
        return ESP_ERR_NOT_FOUND;
    }
    ipradio_preset_t *p = &st->fm[cell - 1];
    memset(p, 0, sizeof(*p));
    p->used     = true;
    p->type     = IPRADIO_MODE_FM;
    p->band     = IPRADIO_BAND_CCIR;
    p->freq_khz = 100000;
    snprintf(p->name, sizeof(p->name), "%s", name);
    return ipradio_storage_edit_end(true);
}

static bool has_station(int cell, const char *name)
{
    ipradio_preset_t p;
    return ipradio_storage_get_preset(IPRADIO_MODE_FM, cell, &p) &&
           strcmp(p.name, name) == 0;
}

/* Карта, на которой обе копии исправны и станция есть в каждой. */
static void good_card(void)
{
    new_card();
    ipradio_storage_init();
    put_station(1, "Первая");
    put_station(2, "Вторая");
}

/* ------------------------------------------------------------------ *
 *  Проверки
 * ------------------------------------------------------------------ */

static void test_plain(void)
{
    printf("I (storage) обычная работа\n");

    new_card();
    check(ipradio_storage_init() == ESP_OK && ipradio_storage_ready(),
          "пустая карта: модуль поднялся");
    check(t_find(FILE_A) != NULL, "пустая карта: файл создан");
    check(put_station(1, "Первая") == ESP_OK, "станция записана");
    reboot();
    check(has_station(1, "Первая"), "после перезапуска станция на месте");
    check(put_station(2, "Вторая") == ESP_OK &&
          put_station(3, "Третья") == ESP_OK, "ещё две записи");
    reboot();
    check(has_station(1, "Первая") && has_station(2, "Вторая") &&
          has_station(3, "Третья"), "после перезапуска все три");
    check(s_open_streams == 0, "все файлы закрыты");
}

/* R-01. */
static void test_write_errors(void)
{
    printf("I (storage) ошибки записи\n");

    static const struct {
        bool       *flag;
        const char *what;
    } CASES[] = {
        { &s_fail_flush,  "сбой fflush"  },
        { &s_fail_sync,   "сбой fsync"   },
        { &s_fail_close,  "сбой fclose"  },
        { &s_spoil_write, "записалось не то, что просили" },
        { &s_fail_unlink, "старая копия не удаляется" },
        { &s_fail_rename, "сбой переименования" },
    };

    for (size_t i = 0; i < sizeof(CASES) / sizeof(CASES[0]); i++) {
        char msg[160];

        good_card();
        *CASES[i].flag = true;
        esp_err_t err = put_station(3, "Третья");
        snprintf(msg, sizeof(msg), "%s: вызывающий узнал об отказе",
                 CASES[i].what);
        check(err != ESP_OK, msg);

        /* Вторая неудача подряд не должна добраться до целой копии. */
        put_station(4, "Четвёртая");
        reboot();
        snprintf(msg, sizeof(msg), "%s: прежние станции целы",
                 CASES[i].what);
        check(has_station(1, "Первая"), msg);

        check(put_station(3, "Третья") == ESP_OK, "следующая запись прошла");
        reboot();
        check(has_station(3, "Третья"), "и пережила перезапуск");
    }
}

/* R-01 и порядок действий: обрываем питание на каждом шаге записи. */
static void test_power_cut(void)
{
    printf("I (storage) обрыв питания\n");

    /* volatile: переменные меняются между setjmp и longjmp. */
    volatile int  cut, tried = 0;
    volatile bool ok = true;

    for (cut = 1; cut < 50; cut++) {
        good_card();
        s_step   = 0;
        s_cut_at = cut;
        if (setjmp(s_cut) == 0) {
            put_station(3, "Третья");
            break;                       /* запись короче - шаги кончились */
        }
        tried++;
        reboot();
        if (!has_station(1, "Первая")) {
            printf("E (storage)   обрыв на шаге %d: станции потеряны\n", cut);
            ok = false;
        }
    }
    check(tried >= 5, "обрывали на каждом шаге записи");
    check(ok, "прежние станции пережили обрыв на любом шаге");
}

/* R-12: признак «в памяти есть, на карте нет». */
static void test_unsaved(void)
{
    printf("I (storage) несохранённая правка\n");

    good_card();
    ipradio_storage_init();
    check(!ipradio_storage_unsaved(), "после чтения карты всё сохранено");
    s_fail_rename = true;
    put_station(5, "Пятая");
    check(ipradio_storage_unsaved(), "неудачная запись оставляет признак");
    s_fail_rename = false;
    ipradio_storage_edit_begin();
    ipradio_storage_edit_end(false);
    check(ipradio_storage_unsaved(), "правка без записи его не снимает");
    ipradio_storage_edit_begin();
    check(ipradio_storage_edit_end(true) == ESP_OK &&
          !ipradio_storage_unsaved(), "удачная снимает");
    reboot();
    check(has_station(5, "Пятая"), "и правка действительно на карте");
}

static void set_volume_77(ipradio_settings_t *set, const void *ctx)
{
    (void) ctx;
    set->volume = 77;
}

static void set_tz(ipradio_settings_t *set, const void *ctx)
{
    snprintf(set->tz, sizeof(set->tz), "%s", (const char *) ctx);
}

/* R-13: каждый меняет своё, чужое остаётся. */
static void test_settings(void)
{
    printf("I (storage) настройки с двух экранов\n");

    good_card();
    ipradio_settings_t before, after;
    ipradio_storage_get_settings(&before);
    check(ipradio_storage_update_settings(set_volume_77, NULL) == ESP_OK &&
          ipradio_storage_update_settings(set_tz, "EET-2") == ESP_OK,
          "обе записи прошли");
    reboot();
    ipradio_storage_get_settings(&after);
    check(after.volume == 77 && strcmp(after.tz, "EET-2") == 0,
          "после перезапуска на карте обе правки");
    check(after.brightness == before.brightness &&
          after.last_freq_khz == before.last_freq_khz &&
          has_station(2, "Вторая"), "остальное не изменилось");
}

/* R-28. */
static void test_no_card(void)
{
    printf("I (storage) карты нет или её отключили\n");

    new_card();
    s_no_card = true;
    ipradio_storage_init();
    ipradio_settings_t set;
    ipradio_storage_get_settings(&set);
    check(ipradio_storage_update_settings(set_volume_77, NULL) == ESP_ERR_NOT_FOUND,
          "без карты: настройки не сохранены, и это сказано");
    ipradio_storage_get_settings(&set);
    check(set.volume == 77, "без карты: в памяти они новые");
    check(ipradio_storage_edit_begin() == NULL && s_locks == 0,
          "без карты: правка ячеек не начинается, замок свободен");

    good_card();
    s_shutdown_while_waiting = true;
    check(ipradio_storage_edit_begin() == NULL && s_locks == 0,
          "отключили, пока правка ждала замок: отказ");

    good_card();
    static ipradio_store_t st;
    ipradio_storage_get(&st);
    s_shutdown_while_waiting = true;
    check(ipradio_storage_save(&st) == ESP_ERR_NOT_FOUND && s_locks == 0,
          "отключили, пока запись ждала замок: отказ");
    reboot();
    check(has_station(2, "Вторая"), "станции на карте целы");
}

/* R-02. */
static void test_read_errors(void)
{
    printf("I (storage) сбой чтения при включении\n");

    /* Одна копия не читается - есть вторая. */
    good_card();
    s_bad_read = FILE_A;
    ipradio_storage_init();
    check(has_station(1, "Первая"), "не читается A: взята B");

    /* Обе не читаются из-за карты: писать нельзя. */
    static const char *const HOW[] = { "ошибка карты", "короткое чтение",
                                       "нет памяти" };
    for (int how = 0; how < 3; how++) {
        char msg[160];
        good_card();
        /* Одна испорчена, вторая не читается: самый опасный случай -
         * в непрочитанной могут быть станции. */
        t_find(FILE_B)->data[40] ^= 1;
        if (how == 0) s_bad_read       = FILE_A;
        if (how == 1) s_short_read     = FILE_A;
        if (how == 2) s_bad_malloc_for = FILE_A;
        ipradio_storage_init();

        snprintf(msg, sizeof(msg), "%s: запись запрещена", HOW[how]);
        check(!ipradio_storage_ready() &&
              put_station(5, "Чужая") != ESP_OK, msg);
        ipradio_settings_t set;
        ipradio_storage_get_settings(&set);
        snprintf(msg, sizeof(msg), "%s: и для настроек тоже", HOW[how]);
        check(ipradio_storage_update_settings(set_volume_77, NULL) != ESP_OK, msg);
        snprintf(msg, sizeof(msg), "%s: работаем с умолчаниями", HOW[how]);
        check(set.last_freq_khz == 102500 && !has_station(1, "Первая"), msg);
        reboot();
        snprintf(msg, sizeof(msg), "%s: после перезапуска станции вернулись",
                 HOW[how]);
        check(has_station(1, "Первая"), msg);
    }
}

static void test_both_spoiled(void)
{
    printf("I (storage) обе копии испорчены\n");

    good_card();
    t_find(FILE_A)->data[40] ^= 1;
    t_find(FILE_B)->data[40] ^= 1;
    char was_a[64];
    memcpy(was_a, t_find(FILE_A)->data, sizeof(was_a));

    ipradio_storage_init();
    check(ipradio_storage_ready(), "прибор работает, карта доступна");
    check(!has_station(1, "Первая"), "начали с умолчаний");
    t_file_t *a = t_find(MOUNT_POINT "/ipradio.json.bad");
    t_file_t *b = t_find(MOUNT_POINT "/ipradio.bak.bad");
    check(a && memcmp(a->data, was_a, sizeof(was_a)) == 0,
          "испорченная A сохранена под другим именем");
    check(b != NULL, "испорченная B тоже");
    check(put_station(1, "Новая") == ESP_OK, "новая запись проходит");
    reboot();
    check(has_station(1, "Новая"), "и переживает перезапуск");

    /* Отложить не вышло - не затираем. */
    good_card();
    t_find(FILE_A)->data[40] ^= 1;
    t_find(FILE_B)->data[40] ^= 1;
    s_fail_rename = true;
    ipradio_storage_init();
    check(!ipradio_storage_ready() && t_find(FILE_A) && t_find(FILE_B),
          "отложить не удалось: файлы не тронуты, запись запрещена");
}

int main(void)
{
    printf("W (storage) === настоящее хранилище на поддельной карте ===\n");

    test_plain();
    test_write_errors();
    test_power_cut();
    test_settings();
    test_no_card();
    test_unsaved();
    test_read_errors();
    test_both_spoiled();

    if (s_fail == 0) {
        printf("W (storage) === сошлось всё: %d проверок ===\n", s_pass);
    } else {
        printf("E (storage) === ОТКАЗОВ %d из %d ===\n", s_fail, s_pass + s_fail);
    }
    return s_fail ? 1 : 0;
}
