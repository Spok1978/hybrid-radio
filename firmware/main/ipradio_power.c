/*
 * ipradio_power.c — датчик внешних 12 В, сон и пробуждение.
 * Описание и решения - в ipradio_power.h и board_pins.h.
 */

#include <stdbool.h>
#include <stdint.h>

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "driver/gpio.h"
#include "esp_attr.h"
#include "esp_log.h"
#include "esp_sleep.h"
#include "esp_system.h"
#include "esp_timer.h"

#include "board_pins.h"
#include "ipradio_audio.h"
#include "ipradio_power.h"
#include "ipradio_state.h"
#include "ipradio_storage.h"

static const char *TAG = "power";

/* Выводы, которые держим во сне. См. board_pins.h: I²C - против
 * подпитки обесточенного тюнера (F-01), XSMT - ЦАП (F-02), сброс
 * Wi-Fi-модуля C6. Удержание GPIO16...54 в deep sleep работает
 * только на ESP32-P4 rev >= 3.0 - на ранних XSMT и сброс C6 во сне
 * не удержатся (XSMT тогда держит R14 100 кОм на плате). */
static const gpio_num_t s_held[] = {
    PIN_I2C_SDA, PIN_I2C_SCL, PIN_AMP_SD, PIN_C6_RESET,
};

static void release_holds(void)
{
    for (size_t i = 0; i < sizeof(s_held) / sizeof(s_held[0]); i++) {
        gpio_hold_dis(s_held[i]);
    }
}

__attribute__((unused))
static void drive_low(gpio_num_t pin, bool hold)
{
    gpio_reset_pin(pin);
    gpio_set_direction(pin, GPIO_MODE_OUTPUT);
    gpio_set_level(pin, 0);
    if (hold) {
        esp_err_t err = gpio_hold_en(pin);
        if (err != ESP_OK) {
            ESP_LOGW(TAG, "GPIO%d: удержание во сне не поддержано (%s)",
                     (int) pin, esp_err_to_name(err));
        }
    }
}

#if IPRADIO_USE_PWR_SENSE

static inline bool power_present(void)
{
    return gpio_get_level(PIN_PWR_SENSE) != 0;
}

static void sense_config(void)
{
    /* Без подтяжек: уровень задаёт делитель 39k/12k платы питания. */
    gpio_config_t cfg = {
        .pin_bit_mask = 1ULL << PIN_PWR_SENSE,
        .mode         = GPIO_MODE_INPUT,
        .pull_up_en   = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type    = GPIO_INTR_DISABLE,
    };
    gpio_config(&cfg);
}

/* Уснуть до возврата 12 В. Общая часть для старта без питания
 * и для штатного выключения. Не возвращается. */
static void sleep_until_power(void)
{
    drive_low(PIN_I2C_SDA, true);
    drive_low(PIN_I2C_SCL, true);
    drive_low(PIN_AMP_SD, true);
    drive_low(PIN_I2S_BCK, false);
    drive_low(PIN_I2S_LRCK, false);
    drive_low(PIN_I2S_DIN, false);
    drive_low(PIN_C6_RESET, true);

    /* Последняя проверка: 12 В могли вернуться, пока мы гасили
     * железо. Уснуть с уже высоким уровнем на выводе - значит
     * проснуться тут же; честнее перезапуститься. */
    if (power_present()) {
        ESP_LOGW(TAG, "12 В вернулись до сна - перезапуск");
        esp_restart();
    }

    esp_err_t err = esp_deep_sleep_enable_gpio_wakeup(1ULL << PIN_PWR_SENSE,
                                                      ESP_GPIO_WAKEUP_GPIO_HIGH);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "пробуждение по GPIO%d не настроено: %s - перезапуск",
                 PIN_PWR_SENSE, esp_err_to_name(err));
        esp_restart();
    }
    ESP_LOGI(TAG, "сон до возврата 12 В");
    esp_deep_sleep_start();
}

/* ------------------------------------------------------------------ *
 *  Слежение за пропаданием
 * ------------------------------------------------------------------ */

static TaskHandle_t s_watch_task;

static void IRAM_ATTR sense_isr(void *arg)
{
    (void) arg;
    BaseType_t woken = pdFALSE;
    vTaskNotifyGiveFromISR(s_watch_task, &woken);
    portYIELD_FROM_ISR(woken);
}

static void watch_task(void *arg)
{
    (void) arg;
    for (;;) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);

        /* Подтверждение: низкий уровень держится PWR_LOSS_CONFIRM_MS.
         * Короче - помеха или провал, который шина пережила. */
        vTaskDelay(pdMS_TO_TICKS(PWR_LOSS_CONFIRM_MS));
        if (power_present()) {
            continue;
        }

        /* Первым делом - звук. До отказа ЦАП 5...20 мс (power-sim),
         * а очередь автомата может быть занята. */
        ipradio_audio_amp_enable(false);
        ESP_LOGW(TAG, "12 В пропали - выключение");

        gpio_intr_disable(PIN_PWR_SENSE);
        ipradio_post_simple(IPRADIO_EV_POWER, 0);
        vTaskDelete(NULL);
    }
}

#endif /* IPRADIO_USE_PWR_SENSE */

/* ------------------------------------------------------------------ *
 *  Интерфейс
 * ------------------------------------------------------------------ */

void ipradio_power_early(void)
{
    release_holds();

    esp_sleep_wakeup_cause_t cause = esp_sleep_get_wakeup_cause();
    ESP_LOGI(TAG, "причина запуска: %d (%s)", (int) cause,
             cause == ESP_SLEEP_WAKEUP_GPIO ? "возврат 12 В" :
             cause == ESP_SLEEP_WAKEUP_UNDEFINED ? "включение / сброс" :
             "другое");

#if IPRADIO_USE_PWR_SENSE
    sense_config();

    /* Ждём устойчивых 12 В. Шина может медленно проходить зону
     * неопределённости входа (VIL...VIH) - тогда уровень дребезжит,
     * и отсчёт начинается заново. Нет питания дольше
     * PWR_ABSENT_SLEEP_MS (запуск от аккумулятора, ложное пробуждение) -
     * спать дальше, ничего не включая. */
    int64_t high_since = -1;
    int64_t low_since  = -1;
    for (;;) {
        int64_t now = esp_timer_get_time() / 1000;
        if (power_present()) {
            low_since = -1;
            if (high_since < 0) {
                high_since = now;
            }
            if (now - high_since >= PWR_STABLE_MS) {
                ESP_LOGI(TAG, "12 В устойчивы %d мс - запуск", PWR_STABLE_MS);
                return;
            }
        } else {
            high_since = -1;
            if (low_since < 0) {
                low_since = now;
            }
            if (now - low_since >= PWR_ABSENT_SLEEP_MS) {
                ESP_LOGW(TAG, "12 В нет %d мс - обратно в сон",
                         PWR_ABSENT_SLEEP_MS);
                sleep_until_power();
            }
        }
        vTaskDelay(pdMS_TO_TICKS(10));
    }
#endif
}

esp_err_t ipradio_power_watch_start(void)
{
#if IPRADIO_USE_PWR_SENSE
    if (xTaskCreate(watch_task, "ipradio_pwr", 3072, NULL, 10,
                    &s_watch_task) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }

    /* Сервис прерываний GPIO мог уже поднять модуль ввода. */
    esp_err_t err = gpio_install_isr_service(0);
    if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) {
        return err;
    }
    gpio_set_intr_type(PIN_PWR_SENSE, GPIO_INTR_NEGEDGE);
    err = gpio_isr_handler_add(PIN_PWR_SENSE, sense_isr, NULL);
    if (err != ESP_OK) {
        return err;
    }
    gpio_intr_enable(PIN_PWR_SENSE);

    /* Пропали, пока поднимались - фронт уже прошёл, будим сами. */
    if (!power_present()) {
        xTaskNotifyGive(s_watch_task);
    }
    ESP_LOGI(TAG, "слежение за 12 В на GPIO%d", PIN_PWR_SENSE);
#else
    ESP_LOGI(TAG, "датчик 12 В выключен (IPRADIO_USE_PWR_SENSE = 0)");
#endif
    return ESP_OK;
}

void ipradio_power_sleep(void)
{
    /* Прерванная запись файла не спасается сохранением при изменении:
     * дождаться её конца и отмонтировать карту. */
    ipradio_storage_shutdown();

#if IPRADIO_USE_PWR_SENSE
    sleep_until_power();
#else
    /* Без датчика просыпаться не по чему: кнопки питания нет.
     * Сюда штатно не попасть (IPRADIO_EV_POWER шлёт только датчик);
     * если попали - перезапуск вместо вечного сна. */
    ESP_LOGE(TAG, "выключение без датчика 12 В - перезапуск");
    esp_restart();
#endif
}
