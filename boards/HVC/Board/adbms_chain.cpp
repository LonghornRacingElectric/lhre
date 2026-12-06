#include "adbms_chain.hpp"

#include <cstring>

// Not adBms6830CmdList.h: it defines the command tables as globals, so
// only adBms_Application.c may include it.
extern "C" {
#include "adBms6830GenericType.h"
#include "adBms_Application.h"
#include "mcuWrapper.h"

// Command codes, defined in adBms6830CmdList.h (see above).
extern uint8_t RDCVA[2], RDCVB[2], RDCVC[2], RDCVD[2], RDCVE[2], RDCVF[2];
}

// From adbms6830/src/adBms6830GenericType.c; not in any header.
extern "C" void spiReadData(uint8_t tIC, uint8_t tx_cmd[2], uint8_t* rx_data,
                            uint8_t* pec_error, uint8_t* cmd_cntr,
                            uint8_t regData_size);

namespace hvc::board {
namespace {

// RDSID: read serial ID group (ADBMS6830 command list).
uint8_t kRdsid[2] = {0x00, 0x2C};
// Each BMB answers with 6 data bytes + 2 bytes of command counter / PEC.
constexpr uint8_t kBytesPerBmb = 8;

// The library's per-BMB register mirror, in chain order.
cell_asic g_ic[kNumBmbs];

}  // namespace

size_t AdbmsChain::ReadSerialIds(BmbId* out, size_t max) {
  uint8_t rx[kNumBmbs * kBytesPerBmb] = {};
  uint8_t pec_error[kNumBmbs] = {};
  uint8_t cmd_counter[kNumBmbs] = {};
  // Wakes the isoSPI chain, sends RDSID + its PEC, and clocks back every
  // BMB's response, checking each one's PEC.
  spiReadData(static_cast<uint8_t>(kNumBmbs), kRdsid, rx, pec_error,
              cmd_counter, kBytesPerBmb);

  const size_t n = max < kNumBmbs ? max : kNumBmbs;
  for (size_t i = 0; i < n; ++i) {
    out[i].pec_ok = pec_error[i] == 0;
    out[i].command_counter = cmd_counter[i];
    std::memcpy(out[i].sid, &rx[i * kBytesPerBmb], sizeof(out[i].sid));
  }
  return n;
}

void AdbmsChain::Configure() {
  adBms6830_init_config(static_cast<uint8_t>(kNumBmbs), g_ic);
}

void AdbmsChain::ReadCells(CellFrame* out) {
  const auto n = static_cast<uint8_t>(kNumBmbs);
  struct Group {
    uint8_t* cmd;
    GRP grp;
  };
  // 3 cells per group (F holds only C16), so A-F cover C1-C16.
  const Group groups[] = {{RDCVA, A}, {RDCVB, B}, {RDCVC, C},
                          {RDCVD, D}, {RDCVE, E}, {RDCVF, F}};

  for (size_t b = 0; b < kNumBmbs; ++b) {
    out->bmb_ok[b] = true;
  }
  // As adBms6830_read_cell_voltages, minus its printVoltages.
  adBmsWakeupIc(n);
  adBms6830_Adcv(RD_ON, CONTINUOUS, DCP_OFF, RSTF_OFF, OW_OFF_ALL_CH);
  adBms6830_Snap();
  for (const Group& g : groups) {
    adBmsReadData(n, g_ic, g.cmd, Cell, g.grp);
    for (size_t b = 0; b < kNumBmbs; ++b) {
      if (g_ic[b].cccrc.cell_pec != 0) {
        out->bmb_ok[b] = false;
      }
    }
  }
  adBms6830_Unsnap();

  for (size_t b = 0; b < kNumBmbs; ++b) {
    for (size_t c = 0; c < kCellsPerBmb; ++c) {
      out->codes[b][c] = g_ic[b].cell.c_codes[c];
    }
  }
}

}  // namespace hvc::board
