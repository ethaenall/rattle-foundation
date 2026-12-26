// SPDX-License-Identifier: Apache-2.0
// Adapted from Ethan's arm64-model/oracle/functions.c in rattle-foundation/rattle
// PR #293. Use bounded binary records, fixed program order and echoed case IDs.
#include <stdint.h>
#include <stdio.h>

typedef uint64_t (*function)(uint64_t, uint64_t);
extern void capture(uint64_t, uint64_t, uint64_t *, function, uint64_t);

struct program {
    function start;
    const unsigned char *end;
};
#include <programs.h>

int main(void) {
    // The function table is part of this executable. Stdin supplies only
    // counters, operands and flags, never addresses or instructions.
    size_t remaining = 131072;
    for (size_t i = 0; i < sizeof(programs) / sizeof(*programs); ++i) {
        uint64_t header[2];
        if (fread(header, sizeof(header), 1, stdin) != 1 || header[0] != i ||
            header[1] == 0 || header[1] > 4096 || header[1] > remaining)
            return 2;
        remaining -= header[1];

        const uintptr_t pc = (uintptr_t)programs[i].start;
        const uintptr_t end = (uintptr_t)programs[i].end;
        if (!pc || pc >= end || end - pc > 4096 || ((pc | end) & 3))
            return 2;

        // Read the actual linked image, including assembler-resolved branches.
        const uint64_t image[] = {i, header[1], pc, (end - pc) / 4};
        if (fwrite(image, sizeof(image), 1, stdout) != 1 ||
            fwrite((const void *)pc, end - pc, 1, stdout) != 1)
            return 2;
        for (size_t j = 0; j < header[1]; ++j) {
            // case ID, X0, X1, NZCV, then nine entry and exit measurements.
            uint64_t row[13] = {j};
            if (fread(row + 1, sizeof(uint64_t), 3, stdin) != 3 || row[3] > 15)
                return 2;
            capture(row[1], row[2], row + 4, programs[i].start, row[3] << 28);
            if (fwrite(row, sizeof(row), 1, stdout) != 1)
                return 2;
        }
    }
    if (getchar() != EOF || ferror(stdin) || !feof(stdin) || fflush(stdout) || ferror(stdout))
        return 2;
    return 0;
}
