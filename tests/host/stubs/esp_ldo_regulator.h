/* Стабилизатор питания карты: на машине включать нечего. */
#pragma once

#include "esp_err.h"

typedef void *esp_ldo_channel_handle_t;

typedef struct {
    int chan_id;
    int voltage_mv;
} esp_ldo_channel_config_t;

static inline esp_err_t esp_ldo_acquire_channel(const esp_ldo_channel_config_t *cfg,
                                                esp_ldo_channel_handle_t *out)
{
    static int one;
    (void) cfg;
    *out = &one;
    return ESP_OK;
}
