
#pragma once

#include <stdint.h>

#pragma pack(push, 1)
typedef struct {
    char riff[4];
    uint32_t chunkSize;
    char wave[4];
    char fmt[4];
    uint32_t subchunk1Size;
    uint16_t audioFormat;
    uint16_t numChannels;
    uint32_t sampleRate;
    uint32_t byteRate;
    uint16_t blockAlign;
    uint16_t bitsPerSample;
    char data[4];
    uint32_t dataSize;
} pcm_wav_header_t;
#pragma pack(pop)

#define PCM_WAV_HEADER_SIZE 44

#define PCM_WAV_HEADER_DEFAULT(dataBytes, bits, rate, channels) \
    { \
        {'R','I','F','F'}, \
        (uint32_t)(36 + (dataBytes)), \
        {'W','A','V','E'}, \
        {'f','m','t',' '}, \
        16, \
        1, \
        (uint16_t)(channels), \
        (uint32_t)(rate), \
        (uint32_t)((rate) * (channels) * ((bits) / 8)), \
        (uint16_t)((channels) * ((bits) / 8)), \
        (uint16_t)(bits), \
        {'d','a','t','a'}, \
        (uint32_t)(dataBytes) \
    }
