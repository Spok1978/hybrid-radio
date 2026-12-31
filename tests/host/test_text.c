/*
 * test_text.c — обрезка строк по границе буквы и строка запроса
 * к каталогу (ipradio_text.h).
 */

#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#include "ipradio_store_format.h"
#include "ipradio_text.h"

static int s_pass, s_fail;

static void check(bool ok, const char *what)
{
    if (ok) {
        s_pass++;
        printf("I (text)   ok   %s\n", what);
    } else {
        s_fail++;
        printf("E (text)   ОТКАЗ %s\n", what);
    }
}

/* Строка из n букв «ж» (по два байта), с необязательной приставкой. */
static const char *zh(const char *prefix, int n)
{
    static char buf[400];
    snprintf(buf, sizeof(buf), "%s", prefix);
    for (int i = 0; i < n; i++) {
        strcat(buf, "ж");
    }
    return buf;
}

static void test_copy(void)
{
    char d[64];

    ipradio_text_copy(d, sizeof(d), "Маяк");
    check(strcmp(d, "Маяк") == 0, "короткое имя копируется целиком");

    ipradio_text_copy(d, sizeof(d), zh("a", 31));
    check(strlen(d) == 63, "63 байта помещаются ровно");

    ipradio_text_copy(d, sizeof(d), zh("", 32));
    check(strcmp(d, zh("", 31)) == 0, "64 байта: ушла целая буква, не половина");

    ipradio_text_copy(d, sizeof(d), zh("a", 32));
    check(strcmp(d, zh("a", 31)) == 0, "65 байт: тоже по границе буквы");

    char four[6];
    ipradio_text_copy(four, sizeof(four), "aa\xF0\x9F\x93\xBB");
    check(strcmp(four, "aa") == 0, "четырёхбайтный знак не режется");

    char one[1] = { 'x' };
    ipradio_text_copy(one, sizeof(one), "Маяк");
    check(one[0] == '\0', "буфер в один байт - пустая строка");
}

static void test_escape(void)
{
    char d[IPRADIO_URL_ESCAPED(64)];

    ipradio_url_escape(d, sizeof(d), "Silver Rain-1");
    check(strcmp(d, "Silver%20Rain-1") == 0, "пробел - процентами");

    /* 31 буква - предел экранной клавиатуры. Прежде доходила 21. */
    ipradio_url_escape(d, sizeof(d), zh("", 31));
    check(strlen(d) == 31 * 6, "русский запрос уходит целиком");
    check(strncmp(d, "%D0%B6%D0%B6", 12) == 0, "и закодирован верно");

    char small[8];
    ipradio_url_escape(small, sizeof(small), "жж");
    check(strcmp(small, "%D0%B6") == 0, "не влезло - режем по букве, не по байту");
}

/* Имя в файле станций длиннее поля. */
static void test_card_name(void)
{
    static ipradio_store_t st;
    char body[500], doc[600];
    uint32_t gen;

    snprintf(body, sizeof(body),
             "{\"generation\":1,\"presets_fm\":[{\"used\":true,\"name\":\"%s\"}]}",
             zh("", 40));
    snprintf(doc, sizeof(doc), "{\"crc\":\"%08x\",\"payload\":%s}",
             (unsigned) ipradio_store_crc(body), body);
    check(ipradio_store_parse(doc, &st, &gen) &&
          strcmp(st.fm[0].name, zh("", 31)) == 0,
          "длинное имя с карты режется по границе буквы");
}

bool test_text_run(void)
{
    printf("W (text) === обрезка строк ===\n");
    test_copy();
    test_escape();
    test_card_name();
    if (s_fail == 0) {
        printf("W (text) === сошлось всё: %d проверок ===\n", s_pass);
    } else {
        printf("E (text) === ОТКАЗОВ %d из %d ===\n", s_fail, s_pass + s_fail);
    }
    return s_fail == 0;
}
