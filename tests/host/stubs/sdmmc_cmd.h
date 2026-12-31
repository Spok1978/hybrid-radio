/* Карта памяти: только те поля, что печатает журнал. */
#pragma once

#include <stdint.h>

typedef struct {
    struct {
        int capacity;
        int sector_size;
    } csd;
} sdmmc_card_t;
