/*
 * test_state.c — проверки автомата состояния.
 *
 * Идут только на машине разработчика: на плате у автомата своя
 * задача и своя очередь, а здесь мы подаём событие и тут же смотрим,
 * что стало с состоянием. Без планировщика, без ожидания,
 * без непредсказуемости.
 *
 * Хранилище подменено на то, что в памяти (fakes/fake_storage.c):
 * карта для проверки логики не нужна, а мешала бы.
 */

#include <stdio.h>
#include <string.h>

#include "ipradio_state.h"
#include "ipradio_storage.h"

/* Прокрутить очередь вручную. Собирается только при IPRADIO_HOST_TEST. */
void ipradio_state_pump(void);

/* Из поддельного хранилища. */
void             fake_storage_reset(void);
ipradio_store_t *fake_storage_raw(void);
int              fake_storage_edit_depth(void);
void             fake_storage_set_ready(bool ready);
void             fake_storage_fail_writes(bool fail);
int              fake_storage_settings_calls(void);

static int s_pass;
static int s_fail;

static void check(bool ok, const char *what)
{
    if (ok) {
        s_pass++;
        printf("I (state)   ok   %s\n", what);
    } else {
        s_fail++;
        printf("E (state)   ОТКАЗ %s\n", what);
    }
}

/* Подать событие и сразу его разобрать. */
static void post(ipradio_event_type_t type, int32_t arg)
{
    ipradio_post_simple(type, arg);
    ipradio_state_pump();
}

static ipradio_snapshot_t now(void)
{
    ipradio_snapshot_t s;
    ipradio_get(&s);
    return s;
}

/* Завести станцию в банке. */
static void put_station(ipradio_mode_t mode, int cell, const char *name)
{
    ipradio_preset_t *bank = ipradio_storage_bank(fake_storage_raw(), mode);
    ipradio_preset_t *p = &bank[cell - 1];

    memset(p, 0, sizeof(*p));
    p->used = true;
    p->type = mode;
    snprintf(p->name, IPRADIO_NAME_MAX, "%s", name);

    if (mode == IPRADIO_MODE_FM) {
        p->band     = IPRADIO_BAND_CCIR;
        p->freq_khz = 100000 + (uint32_t) cell * 100;
    } else {
        snprintf(p->url, IPRADIO_URL_MAX, "http://example/%d", cell);
    }
}

/* ------------------------------------------------------------------ *
 *  1. Громкость
 * ------------------------------------------------------------------ */

static void test_volume(void)
{
    printf("I (state) громкость\n");

    post(IPRADIO_EV_VOLUME_SET, 70);
    check(now().volume == 70, "ползунок задаёт уровень");

    post(IPRADIO_EV_VOLUME_DELTA, 10);
    check(now().volume == 80, "регулятор прибавляет");

    /* За края шкалы уходить нельзя. */
    post(IPRADIO_EV_VOLUME_SET, 200);
    check(now().volume == 100, "выше ста не поднимается");

    post(IPRADIO_EV_VOLUME_SET, -5);
    check(now().volume == 0, "ниже нуля не опускается");

    /* Поворот регулятора снимает приглушение: иначе человек крутит,
     * ничего не слышит, а при снятии mute получается неожиданно
     * громко (§6.3). */
    post(IPRADIO_EV_VOLUME_SET, 50);
    post(IPRADIO_EV_MUTE_TOGGLE, 0);
    check(now().muted, "приглушение включилось");

    post(IPRADIO_EV_VOLUME_DELTA, 5);
    check(!now().muted, "поворот регулятора снял приглушение");
    check(now().volume == 55, "и уровень при этом поднялся");
}

/* ------------------------------------------------------------------ *
 *  2. Пресеты работают только в своём режиме
 * ------------------------------------------------------------------ */

static void test_preset_banks(void)
{
    printf("I (state) банки пресетов\n");

    fake_storage_reset();
    put_station(IPRADIO_MODE_FM,  1, "Эфирная раз");
    put_station(IPRADIO_MODE_FM,  2, "Эфирная два");
    put_station(IPRADIO_MODE_NET, 1, "Сетевая раз");

    /* Начинаем в эфире. */
    ipradio_snapshot_t s = now();
    if (s.mode != IPRADIO_MODE_FM) {
        post(IPRADIO_EV_MODE_TOGGLE, 0);
    }
    check(now().mode == IPRADIO_MODE_FM, "начинаем в эфире");

    post(IPRADIO_EV_PRESET_PRESSED, 1);
    check(now().mode == IPRADIO_MODE_FM,
          "нажатие пресета НЕ переключило режим");
    check(now().active_preset == 1, "встали на первую эфирную");
    /* У эфирной станции имя ложится в поле RDS, а не в station_name:
     * последнее занято именем интернет-станции. Заглушка до первого
     * настоящего RDS, признак rds_valid при этом не ставится. */
    check(strcmp(now().rds_name, "Эфирная раз") == 0,
          "имя станции из эфирного банка");
    check(!now().rds_valid, "имя из ячейки не выдаётся за данные эфира");

    /* Вторая ячейка интернетного банка пуста - в эфире её нажатие
     * ничего не должно менять, даже если в сети что-то есть. */
    post(IPRADIO_EV_PRESET_PRESSED, 2);
    check(strcmp(now().rds_name, "Эфирная два") == 0,
          "вторая ячейка тоже из эфирного банка");
}

/* ------------------------------------------------------------------ *
 *  3. Переключение режима помнит свою ячейку
 * ------------------------------------------------------------------ */

static void test_mode_keeps_preset(void)
{
    printf("I (state) своя ячейка у каждого режима\n");

    fake_storage_reset();
    put_station(IPRADIO_MODE_FM,  3, "Эфирная три");
    put_station(IPRADIO_MODE_NET, 1, "Сетевая раз");

    /* Сеть должна быть доступна, иначе переключение заблокируют. */
    post(IPRADIO_EV_NET_STATE, IPRADIO_NET_CONNECTED);

    if (now().mode != IPRADIO_MODE_FM) {
        post(IPRADIO_EV_MODE_TOGGLE, 0);
    }
    post(IPRADIO_EV_PRESET_PRESSED, 3);
    check(now().active_preset == 3, "в эфире стоим на третьей");

    post(IPRADIO_EV_MODE_TOGGLE, 0);
    check(now().mode == IPRADIO_MODE_NET, "ушли в интернет");

    /* ВОТ РАДИ ЧЕГО ЭТА ПРОВЕРКА.
     *
     * До 2026-09-15 номер ячейки был общий на оба режима. После
     * разделения банков он остался бы указывать на третью ячейку
     * ИНТЕРНЕТНОГО банка - то есть на станцию, которую человек
     * не выбирал, и мост включил бы именно её. Ошибку нашли руками,
     * и вот проверка, чтобы она не вернулась. */
    check(now().active_preset != 3,
          "номер ячейки не утёк из эфирного банка");

    post(IPRADIO_EV_PRESET_PRESSED, 1);
    check(now().active_preset == 1, "в интернете встали на первую");

    post(IPRADIO_EV_MODE_TOGGLE, 0);
    check(now().mode == IPRADIO_MODE_FM, "вернулись в эфир");
    check(now().active_preset == 3, "эфир помнит свою третью");

    post(IPRADIO_EV_MODE_TOGGLE, 0);
    check(now().active_preset == 1, "интернет помнит свою первую");
}

/* ------------------------------------------------------------------ *
 *  4. Без сети в интернет не пускаем
 * ------------------------------------------------------------------ */

static void test_mode_denied(void)
{
    printf("I (state) переключение без сети\n");

    fake_storage_reset();

    post(IPRADIO_EV_NET_STATE, IPRADIO_NET_CONNECTED);
    if (now().mode != IPRADIO_MODE_FM) {
        post(IPRADIO_EV_MODE_TOGGLE, 0);
    }

    post(IPRADIO_EV_NET_STATE, IPRADIO_NET_DISCONNECTED);

    uint16_t seq_before = now().mode_denied_seq;
    post(IPRADIO_EV_MODE_TOGGLE, 0);

    check(now().mode == IPRADIO_MODE_FM, "остались в эфире");
    check(now().mode_denied_seq != seq_before,
          "счётчик отказов поднялся — интерфейсу есть о чём сказать");

    /* Обратно в эфир можно всегда, даже без сети. */
    post(IPRADIO_EV_NET_STATE, IPRADIO_NET_CONNECTED);
    post(IPRADIO_EV_MODE_TOGGLE, 0);
    check(now().mode == IPRADIO_MODE_NET, "с сетью пустило");

    post(IPRADIO_EV_NET_STATE, IPRADIO_NET_DISCONNECTED);
    post(IPRADIO_EV_MODE_TOGGLE, 0);
    check(now().mode == IPRADIO_MODE_FM, "обратно в эфир без сети можно");
}

/* ------------------------------------------------------------------ *
 *  5. Долгое нажатие пишет в банк своего режима
 * ------------------------------------------------------------------ */

static void test_preset_hold(void)
{
    printf("I (state) запись пресета удержанием\n");

    fake_storage_reset();

    post(IPRADIO_EV_NET_STATE, IPRADIO_NET_CONNECTED);
    if (now().mode != IPRADIO_MODE_FM) {
        post(IPRADIO_EV_MODE_TOGGLE, 0);
    }

    post(IPRADIO_EV_FREQ_DELTA, 0);          /* встанем на текущую */
    post(IPRADIO_EV_PRESET_HOLD, 4);

    const ipradio_preset_t *fm =
        ipradio_storage_bank(fake_storage_raw(), IPRADIO_MODE_FM);
    const ipradio_preset_t *net =
        ipradio_storage_bank(fake_storage_raw(), IPRADIO_MODE_NET);

    check(fm[3].used, "записалось в эфирный банк");
    check(fm[3].type == IPRADIO_MODE_FM, "тип эфирный");
    check(!net[3].used, "интернетный банк не тронут");
}

/* ------------------------------------------------------------------ *
 *  6. Ячейку поправили с экрана: имя на экран, поток не трогаем
 * ------------------------------------------------------------------ */

static void test_preset_edited(void)
{
    printf("I (state) правка ячейки с экрана\n");

    fake_storage_reset();
    put_station(IPRADIO_MODE_NET, 2, "Старое");
    put_station(IPRADIO_MODE_FM,  3, "Эфирная три");

    post(IPRADIO_EV_NET_STATE, IPRADIO_NET_CONNECTED);
    if (now().mode != IPRADIO_MODE_FM) {
        post(IPRADIO_EV_MODE_TOGGLE, 0);
    }
    post(IPRADIO_EV_PRESET_PRESSED, 3);          /* эфир помнит третью */
    post(IPRADIO_EV_MODE_TOGGLE, 0);
    post(IPRADIO_EV_PRESET_PRESSED, 2);
    check(now().mode == IPRADIO_MODE_NET && now().active_preset == 2,
          "в интернете играет вторая");

    uint16_t seq = now().preset_seq;

    /* Переименование той, что играет. */
    snprintf(ipradio_storage_bank(fake_storage_raw(), IPRADIO_MODE_NET)[1].name,
             IPRADIO_NAME_MAX, "%s", "Новое");
    post(IPRADIO_EV_PRESET_EDITED, IPRADIO_PRESET_ARG(IPRADIO_MODE_NET, 2));
    check(strcmp(now().station_name, "Новое") == 0,
          "новое имя на экране сразу");
    check(now().preset_seq == seq,
          "поток не перезапущен: счётчик нажатий тот же");
    check(now().active_preset == 2, "отметка на месте");

    /* Очистка той, что играет: звук идёт, отметка остаётся. */
    memset(&ipradio_storage_bank(fake_storage_raw(), IPRADIO_MODE_NET)[1], 0,
           sizeof(ipradio_preset_t));
    post(IPRADIO_EV_PRESET_EDITED, IPRADIO_PRESET_ARG(IPRADIO_MODE_NET, 2));
    check(now().active_preset == 2 && now().preset_seq == seq,
          "очистка играющей не трогает поток");

    /* Уходим в эфир и возвращаемся: на пустую вставать нельзя. */
    post(IPRADIO_EV_MODE_TOGGLE, 0);
    check(now().mode == IPRADIO_MODE_FM && now().active_preset == 3,
          "в эфире своя третья");
    post(IPRADIO_EV_MODE_TOGGLE, 0);
    check(now().mode == IPRADIO_MODE_NET, "снова в интернете");
    check(now().active_preset < 1,
          "на очищенную ячейку не встали");
    check(now().play == IPRADIO_PLAY_IDLE,
          "без станции не висит «буферизация»");

    /* Очистка ячейки ДРУГОГО режима, которую тот помнит. */
    memset(&ipradio_storage_bank(fake_storage_raw(), IPRADIO_MODE_FM)[2], 0,
           sizeof(ipradio_preset_t));
    post(IPRADIO_EV_PRESET_EDITED, IPRADIO_PRESET_ARG(IPRADIO_MODE_FM, 3));
    post(IPRADIO_EV_MODE_TOGGLE, 0);
    check(now().mode == IPRADIO_MODE_FM && now().active_preset < 1,
          "эфир забыл очищенную третью");
}

/* ------------------------------------------------------------------ *
 *  7. Включить интернетную ячейку из эфира
 * ------------------------------------------------------------------ */

static void test_net_preset_from_fm(void)
{
    printf("I (state) интернетная ячейка из эфира\n");

    fake_storage_reset();
    put_station(IPRADIO_MODE_FM,  4, "Эфирная четыре");
    put_station(IPRADIO_MODE_NET, 4, "Сетевая четыре");

    post(IPRADIO_EV_NET_STATE, IPRADIO_NET_CONNECTED);
    if (now().mode != IPRADIO_MODE_FM) {
        post(IPRADIO_EV_MODE_TOGGLE, 0);
    }
    post(IPRADIO_EV_PRESET_PRESSED, 4);
    check(now().mode == IPRADIO_MODE_FM && now().active_preset == 4,
          "в эфире играет четвёртая эфирная");

    /* ВОТ РАДИ ЧЕГО ЭТА ПРОВЕРКА: прежде мост при загрузке и поиск
     * по каталогу слали PRESET_PRESSED, и из эфира включалась
     * эфирная ячейка с тем же номером. */
    uint16_t seq = now().preset_seq;
    post(IPRADIO_EV_NET_PRESET_PRESSED, 4);
    check(now().mode == IPRADIO_MODE_NET, "перешли в интернет");
    check(now().active_preset == 4, "встали на четвёртую");
    check(strcmp(now().station_name, "Сетевая четыре") == 0,
          "играет интернетная, а не эфирная с тем же номером");
    check((uint16_t) (now().preset_seq - seq) == 1,
          "мост запустит поток ровно один раз");

    post(IPRADIO_EV_MODE_TOGGLE, 0);
    check(now().active_preset == 4 &&
          strcmp(now().rds_name, "Эфирная четыре") == 0,
          "эфир при возврате помнит свою четвёртую");

    /* Пустая интернетная ячейка: ни режима, ни нажатия. */
    seq = now().preset_seq;
    post(IPRADIO_EV_NET_PRESET_PRESSED, 6);
    check(now().mode == IPRADIO_MODE_FM && now().preset_seq == seq,
          "пустая ячейка ничего не меняет");

    /* Без сети - как у кнопки MODE: остаёмся в эфире, есть повод
     * для диалога. */
    post(IPRADIO_EV_NET_STATE, IPRADIO_NET_DISCONNECTED);
    uint16_t denied = now().mode_denied_seq;
    post(IPRADIO_EV_NET_PRESET_PRESSED, 4);
    check(now().mode == IPRADIO_MODE_FM, "без сети остались в эфире");
    check(now().mode_denied_seq != denied, "интерфейсу есть о чём сказать");
}

/* ------------------------------------------------------------------ *
 *  11. Настройки без карты и при отказе записи (R-28)
 * ------------------------------------------------------------------ */

static void ticks(int n)
{
    while (n-- > 0) {
        post(IPRADIO_EV_TICK, 0);
    }
}

static void test_settings_no_card(void)
{
    printf("I (state) настройки, когда писать некуда\n");

    fake_storage_reset();
    ipradio_state_init();
    ticks(20);

    fake_storage_set_ready(false);
    int calls = fake_storage_settings_calls();
    post(IPRADIO_EV_VOLUME_SET, 63);
    ticks(60);
    check(fake_storage_raw()->settings.volume == 63,
          "без карты: громкость в памяти обновлена");
    check(fake_storage_settings_calls() == calls + 1,
          "без карты: одна попытка, а не каждые шесть секунд");

    fake_storage_set_ready(true);
    fake_storage_fail_writes(true);
    calls = fake_storage_settings_calls();
    post(IPRADIO_EV_VOLUME_SET, 64);
    ticks(60);
    check(fake_storage_settings_calls() > calls + 1,
          "карта есть, запись не прошла: пробуем ещё");
    fake_storage_fail_writes(false);
    ticks(10);
    calls = fake_storage_settings_calls();
    ticks(60);
    check(fake_storage_settings_calls() == calls, "записалось - успокоились");
}

/* ------------------------------------------------------------------ *
 *  8. Удержание без адреса не стирает ячейку (R-03)
 * ------------------------------------------------------------------ */

/* Встать в интернет-режим; сеть есть. */
static void go_net(void)
{
    post(IPRADIO_EV_NET_STATE, IPRADIO_NET_CONNECTED);
    if (now().mode != IPRADIO_MODE_NET) {
        post(IPRADIO_EV_MODE_TOGGLE, 0);
    }
}

static void go_fm(void)
{
    if (now().mode != IPRADIO_MODE_FM) {
        post(IPRADIO_EV_MODE_TOGGLE, 0);
    }
}

static void test_hold_without_url(void)
{
    printf("I (state) удержание, когда записывать нечего\n");

    fake_storage_reset();
    put_station(IPRADIO_MODE_NET, 2, "Вторая");
    put_station(IPRADIO_MODE_NET, 5, "Пятая");
    go_net();
    post(IPRADIO_EV_PRESET_PRESSED, 2);

    const ipradio_preset_t *net =
        ipradio_storage_bank(fake_storage_raw(), IPRADIO_MODE_NET);

    /* Играющую ячейку очистили с экрана: звук идёт, адреса больше нет. */
    memset(ipradio_storage_bank(fake_storage_raw(), IPRADIO_MODE_NET) + 1, 0,
           sizeof(ipradio_preset_t));
    post(IPRADIO_EV_PRESET_HOLD, 5);
    check(net[4].used && strcmp(net[4].url, "http://example/5") == 0,
          "без адреса удержание не стёрло чужую ячейку");
    check(now().active_preset == 2, "и отметку не передвинуло");
    check(fake_storage_edit_depth() == 0, "замок хранилища отпущен");

    /* Обычное удержание по-прежнему копирует станцию. */
    post(IPRADIO_EV_PRESET_PRESSED, 5);
    post(IPRADIO_EV_PRESET_HOLD, 7);
    check(net[6].used && strcmp(net[6].url, "http://example/5") == 0,
          "с адресом станция копируется");
    go_fm();
}

/* ------------------------------------------------------------------ *
 *  10. Частота с карты вне диапазона (R-16)
 * ------------------------------------------------------------------ */

static void test_card_out_of_range(void)
{
    printf("I (state) негодная частота на карте\n");

    fake_storage_reset();
    put_station(IPRADIO_MODE_FM, 1, "Хорошая");
    put_station(IPRADIO_MODE_FM, 2, "УКВ");
    put_station(IPRADIO_MODE_FM, 3, "Тоже хорошая");
    ipradio_preset_t *fm =
        ipradio_storage_bank(fake_storage_raw(), IPRADIO_MODE_FM);
    fm[1].band     = IPRADIO_BAND_OIRT;
    fm[1].freq_khz = 70000;
    /* Диапазон в файле от старой сборки, а частота в FM: годится. */
    fm[2].band     = IPRADIO_BAND_OIRT;

    go_fm();
    post(IPRADIO_EV_PRESET_PRESSED, 1);
    post(IPRADIO_EV_PRESET_PRESSED, 2);
    check(now().freq_khz == 100100 && now().active_preset == 1,
          "ячейка УКВ не уводит приёмник из FM");
    check(fm[1].used && fm[1].freq_khz == 70000,
          "сама ячейка на карте не тронута");

    post(IPRADIO_EV_TUNE_DELTA, 1);
    check(now().active_preset == 3, "поворот перешагивает негодную");
    check(now().band == IPRADIO_BAND_CCIR, "диапазон остался FM");

    /* Последняя частота в настройках. */
    static const uint32_t BAD[] = { 0, 70000, 87400, 108100, 0xFFFFFFFFu };
    bool ok = true;
    for (size_t i = 0; i < sizeof(BAD) / sizeof(BAD[0]); i++) {
        fake_storage_reset();
        fake_storage_raw()->settings.last_freq_khz = BAD[i];
        ipradio_state_init();
        ok = ok && now().freq_khz == 102500;
    }
    check(ok, "негодная последняя частота: включаемся на 102,5");

    fake_storage_reset();
    fake_storage_raw()->settings.last_freq_khz = 108000;
    ipradio_state_init();
    check(now().freq_khz == 108000, "край диапазона - годная частота");
}

/* ------------------------------------------------------------------ *
 *  9. Пустая кнопка и шаг при одной станции (R-17)
 * ------------------------------------------------------------------ */

static void test_nothing_to_start(void)
{
    printf("I (state) включать нечего\n");

    fake_storage_reset();
    put_station(IPRADIO_MODE_NET, 3, "Одна");
    go_net();
    post(IPRADIO_EV_PRESET_PRESSED, 3);
    post(IPRADIO_EV_PLAY_STATE, IPRADIO_PLAY_PLAYING);

    uint16_t seq = now().preset_seq;
    post(IPRADIO_EV_PRESET_PRESSED, 6);
    check(now().preset_seq == seq,
          "пустая кнопка не перезапускает поток");
    check(now().play == IPRADIO_PLAY_PLAYING && now().active_preset == 3,
          "и на экране ничего не меняет");

    post(IPRADIO_EV_TUNE_DELTA, 1);
    check(now().play == IPRADIO_PLAY_PLAYING,
          "одна станция: поворот не вешает «Подключение»");
    check(now().active_preset == 3 && now().preset_seq == seq,
          "одна станция: поток не тронут");

    post(IPRADIO_EV_PRESET_PRESSED, 3);
    check((uint16_t) (now().preset_seq - seq) == 1,
          "повторное нажатие своей кнопки перезапускает");

    put_station(IPRADIO_MODE_NET, 4, "Вторая");
    post(IPRADIO_EV_PLAY_STATE, IPRADIO_PLAY_PLAYING);
    post(IPRADIO_EV_TUNE_DELTA, 1);
    check(now().active_preset == 4 && now().play == IPRADIO_PLAY_BUFFERING,
          "две станции: поворот переключает");
    go_fm();
}

/* ------------------------------------------------------------------ *
 *  12. Автомат не трогает чужие настройки (R-13)
 * ------------------------------------------------------------------ */

static void test_settings_owners(void)
{
    printf("I (state) чьи это настройки\n");

    fake_storage_reset();
    ipradio_state_init();
    ticks(20);

    /* Человек поменял яркость и часы, следом - громкость. */
    ipradio_settings_t *set = &fake_storage_raw()->settings;
    set->brightness = 33;
    set->clock_24h  = false;
    snprintf(set->tz, sizeof(set->tz), "EET-2");
    post(IPRADIO_EV_VOLUME_SET, 71);
    ticks(20);
    check(set->volume == 71, "громкость записана");
    check(set->brightness == 33 && !set->clock_24h &&
          strcmp(set->tz, "EET-2") == 0, "яркость и часы остались новыми");
}

/* ------------------------------------------------------------------ *
 *  13. Длинное название песни (R-20)
 * ------------------------------------------------------------------ */

static void test_long_title(void)
{
    printf("I (state) длинное название песни\n");

    /* 80 байт при поле в 63: последний байт - половина буквы. */
    char title[100] = "";
    for (int i = 0; i < 40; i++) {
        strcat(title, "ж");
    }
    ipradio_event_t ev = { .type = IPRADIO_EV_ICY_UPDATE, .text = title };
    ipradio_post(&ev);
    ipradio_state_pump();
    check(strlen(now().icy_title) == 62 &&
          strncmp(now().icy_title, title, 62) == 0,
          "обрезано по границе буквы");
}

/* ------------------------------------------------------------------ *
 *  Запуск
 * ------------------------------------------------------------------ */

bool test_state_run(void)
{
    s_pass = 0;
    s_fail = 0;

    printf("W (state) === проверки автомата состояния ===\n");

    fake_storage_reset();
    ipradio_state_init();

    test_volume();
    test_preset_banks();
    test_mode_keeps_preset();
    test_mode_denied();
    test_preset_hold();
    test_preset_edited();
    test_net_preset_from_fm();
    test_settings_no_card();
    test_hold_without_url();
    test_card_out_of_range();
    test_nothing_to_start();
    test_settings_owners();
    test_long_title();

    if (s_fail == 0) {
        printf("W (state) === сошлось всё: %d проверок ===\n", s_pass);
    } else {
        printf("E (state) === ОТКАЗОВ %d из %d ===\n",
               s_fail, s_pass + s_fail);
    }
    return s_fail == 0;
}
