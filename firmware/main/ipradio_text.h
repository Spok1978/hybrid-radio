/*
 * ipradio_text.h — обрезка строк по границе буквы и строка запроса.
 *
 * Русская буква в UTF-8 занимает два байта. Копирование «сколько влезло»
 * режет её пополам, и на экране в конце имени стоит мусор, а сервер
 * каталога на такой запрос ничего не находит (ревью, R-20).
 *
 * Функции в заголовке, чтобы их же проверяли тесты на компьютере.
 */

#pragma once

#include <stddef.h>
#include <string.h>

/** Сколько места нужно под ipradio_url_escape() строки из буфера
 *  в n байт: каждый байт превращается в три знака. */
#define IPRADIO_URL_ESCAPED(n)  (((n) - 1) * 3 + 1)

/** Начало следующей буквы: байты вида 10xxxxxx - её продолжение. */
static inline size_t ipradio_text_next(const char *s, size_t i)
{
    i++;
    while (((unsigned char) s[i] & 0xC0) == 0x80) {
        i++;
    }
    return i;
}

/** Скопировать строку; что не влезло - отрезать по границе буквы. */
static inline void ipradio_text_copy(char *dst, size_t cap, const char *src)
{
    if (cap == 0) {
        return;
    }
    size_t n = strlen(src);
    if (n >= cap) {
        n = cap - 1;
        while (n > 0 && ((unsigned char) src[n] & 0xC0) == 0x80) {
            n--;
        }
    }
    memcpy(dst, src, n);
    dst[n] = '\0';
}

/** Перевести пробелы и всё небезопасное в проценты - для адреса запроса.
 *  Если не влезает, отбрасываются целые буквы. */
static inline void ipradio_url_escape(char *dst, size_t cap, const char *src)
{
    static const char hex[] = "0123456789ABCDEF";
    size_t j = 0;

    for (size_t i = 0, end; src[i]; i = end) {
        end = ipradio_text_next(src, i);

        unsigned char c = (unsigned char) src[i];
        if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
            (c >= '0' && c <= '9') || c == '-' || c == '_' || c == '.') {
            if (j + 1 >= cap) {
                break;
            }
            dst[j++] = (char) c;
            end = i + 1;
            continue;
        }
        if (j + 3 * (end - i) >= cap) {
            break;
        }
        for (; i < end; i++) {
            c = (unsigned char) src[i];
            dst[j++] = '%';
            dst[j++] = hex[c >> 4];
            dst[j++] = hex[c & 0x0F];
        }
    }
    if (cap > 0) {
        dst[j] = '\0';
    }
}
