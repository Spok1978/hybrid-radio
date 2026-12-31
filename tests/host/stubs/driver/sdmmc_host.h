/* Контроллер карты: поля, которые заполняет ipradio_storage.c. */
#pragma once

typedef struct {
    int slot;
    int max_freq_khz;
} sdmmc_host_t;

typedef struct {
    int width, clk, cmd, d0, d1, d2, d3, flags;
} sdmmc_slot_config_t;

#define SDMMC_HOST_DEFAULT()             { 0 }
#define SDMMC_SLOT_CONFIG_DEFAULT()      { 0 }
#define SDMMC_HOST_SLOT_0                0
#define SDMMC_FREQ_HIGHSPEED             40000
#define SDMMC_SLOT_FLAG_INTERNAL_PULLUP  1
