#include "hardware/device.hpp"
void Device::freeAll() {
  // Release all allocations even if an earlier release failed.
  const int event_rc = evt ? CAEN_DGTZ_FreeEvent(h, &evt) : 0;
  const int wave_rc = wave ? CAEN_DGTZ_FreeDPPWaveforms(h, wave) : 0;
  const int list_rc = allocated ? CAEN_DGTZ_FreeDPPEvents(h, list.data()) : 0;
  const int buffer_rc = buffer ? CAEN_DGTZ_FreeReadoutBuffer(&buffer) : 0;
  evt = wave = nullptr;
  mixed = false;
  allocated = false;
  list.fill(nullptr);
  buffer = nullptr;
  capacity = 0;
  check(event_rc, "FreeEvent");
  check(wave_rc, "FreeDPPWaveforms");
  check(list_rc, "FreeDPPEvents");
  check(buffer_rc, "FreeReadoutBuffer");
}
void Device::release_decoder() {
  require();
  if (running)
    throw std::runtime_error("cannot free decoder during capture");
  freeAll();
}
void Device::start(U confirmation) {
  require();
  if (running || confirmation != board.SerialNumber || !(standard() || qdc()))
    throw std::runtime_error("unsupported firmware, busy or serial mismatch");
  CAEN_DGTZ_AcqMode_t mode{};
  check(CAEN_DGTZ_GetAcquisitionMode(h, &mode), "GetAcquisitionMode");
  if (mode != CAEN_DGTZ_SW_CONTROLLED)
    throw std::runtime_error(
        "requires existing software controlled acquisition mode");
  if (standard()) {
    CAEN_DGTZ_ZS_Mode_t zs{};
    check(CAEN_DGTZ_GetZeroSuppressionMode(h, &zs), "GetZeroSuppressionMode");
    if (zs != CAEN_DGTZ_ZS_NO)
      throw std::runtime_error("zero-suppressed format unsupported");
  }
  prepare_decoder();
  try {
    check(CAEN_DGTZ_SWStartAcquisition(h), "SWStartAcquisition");
    running = true;
  } catch (...) {
    freeAll();
    throw;
  }
}
void Device::prepare_decoder() {
  checkIdentity();
  if (running || !(standard() || qdc()))
    throw std::runtime_error("busy or unsupported firmware");
  freeAll();
  try {
    if (qdc()) {
      // CAEN UM1935 rev.22 p.78: x740D DPP-QDC has no oscilloscope
      // mode and requires ChargeAndTime. Never change modes implicitly.
      CAEN_DGTZ_DPP_AcqMode_t mode{};
      CAEN_DGTZ_DPP_SaveParam_t param{};
      check(CAEN_DGTZ_GetDPPAcquisitionMode(h, &mode, &param),
            "GetDPPAcquisitionMode");
      mixed = mode == CAEN_DGTZ_DPP_ACQ_MODE_Mixed;
      if ((!mixed && mode != CAEN_DGTZ_DPP_ACQ_MODE_List) ||
          param != CAEN_DGTZ_DPP_SAVE_PARAM_ChargeAndTime)
        throw std::runtime_error(
            "x740D requires QDC List/Mixed with ChargeAndTime");
    }
    check(CAEN_DGTZ_MallocReadoutBuffer(h, &buffer, &capacity),
          "MallocReadoutBuffer");
    if (!buffer || !capacity)
      throw std::runtime_error("empty SDK readout allocation");
    U size{};
    if (qdc()) {
      check(CAEN_DGTZ_MallocDPPEvents(h, list.data(), &size),
            "MallocDPPEvents");
      allocated = true;
      if (mixed) {
        check(CAEN_DGTZ_MallocDPPWaveforms(h, &wave, &size),
              "MallocDPPWaveforms");
        if (!wave)
          throw std::runtime_error("missing QDC waveform allocation");
      }
    } else
      check(CAEN_DGTZ_AllocateEvent(h, &evt), "AllocateEvent");
  } catch (...) {
    freeAll();
    throw;
  }
}
py::bytes Device::read() {
  require();
  if (!running)
    throw std::runtime_error("not acquiring");
  U n = 0;
  reading = true;
  int rc;
  {
    py::gil_scoped_release release;
    rc = CAEN_DGTZ_ReadData(h, CAEN_DGTZ_SLAVE_TERMINATED_READOUT_MBLT, buffer,
                            &n);
  }
  reading = false;
  check(rc, "ReadData");
  if (n > capacity)
    throw std::runtime_error("read size exceeds buffer");
  return py::bytes(buffer, n);
}
void Device::stop() {
  require();
  if (running) {
    check(CAEN_DGTZ_SWStopAcquisition(h), "SWStopAcquisition");
    running = false;
  }
  freeAll();
}
void Device::close() {
  if (h < 0)
    return;
  stop();
  auto rc = CAEN_DGTZ_CloseDigitizer(h);
  h = -1;
  check(rc, "CloseDigitizer");
}
Device::~Device() {
  try {
    close();
  } catch (...) {
    if (h >= 0) {
      try {
        freeAll();
      } catch (...) {
      }
      CAEN_DGTZ_CloseDigitizer(h);
    }
  }
}
