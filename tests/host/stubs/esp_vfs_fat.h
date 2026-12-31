/* Монтирование карты. Сами функции - в test_storage.c: там же живёт
 * поддельная карта, и тест решает, есть она или нет. */
#pragma once

#include <stdbool.h>
#include <stddef.h>

#include "driver/sdmmc_host.h"
#include "esp_err.h"
#include "sdmmc_cmd.h"

typedef struct {
    bool   format_if_mount_failed;
    int    max_files;
    size_t allocation_unit_size;
} esp_vfs_fat_sdmmc_mount_config_t;

esp_err_t esp_vfs_fat_sdmmc_mount(const char *path, const sdmmc_host_t *host,
                                  const sdmmc_slot_config_t *slot,
                                  const esp_vfs_fat_sdmmc_mount_config_t *cfg,
                                  sdmmc_card_t **out);
esp_err_t esp_vfs_fat_sdcard_unmount(const char *path, sdmmc_card_t *card);
