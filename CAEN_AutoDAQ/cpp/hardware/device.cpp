#include "hardware/device.hpp"
#include <CAENComm.h>
using namespace pybind11::literals;
py::dict versions() {
  char d[256]{}, c[256]{};
  check(CAEN_DGTZ_SWRelease(d), "SWRelease");
  check(CAENComm_SWRelease(c), "CAENComm_SWRelease");
  return py::dict("CAENDigitizer"_a = d, "CAENComm"_a = c);
}
Device::Device(int usb) {
  if (usb < 0 || usb > 255)
    throw std::invalid_argument("invalid USB index");
  check(CAEN_DGTZ_OpenDigitizer2(CAEN_DGTZ_USB, &usb, 0, 0, &h),
        "USB device not connected or unavailable");
  try {
    check(CAEN_DGTZ_GetInfo(h, &board), "GetInfo");
    if (board.Model != CAEN_DGTZ_DT5740 ||
        board.FamilyCode != CAEN_DGTZ_XX740_FAMILY_CODE ||
        board.ADC_NBits != 12)
      throw std::runtime_error("not a supported DT5740 family board");
    fwrc = CAEN_DGTZ_GetDPPFirmwareType(h, &fw);
  } catch (...) {
    CAEN_DGTZ_CloseDigitizer(h);
    h = -1;
    throw;
  }
}
void Device::require() const {
  if (h < 0)
    throw std::runtime_error("device disconnected");
  // A Python caller may enter while ReadData has temporarily released the GIL.
  if (reading)
    throw std::runtime_error("SDK read in progress");
}
void Device::checkIdentity() const {
  require();
  CAEN_DGTZ_BoardInfo_t current{};
  check(CAEN_DGTZ_GetInfo(h, &current), "GetInfo before operation");
  CAEN_DGTZ_DPPFirmware_t code{};
  check(CAEN_DGTZ_GetDPPFirmwareType(h, &code),
        "GetDPPFirmwareType before operation");
  if (fwrc || code != fw || current.SerialNumber != board.SerialNumber ||
      current.Model != board.Model || current.FamilyCode != board.FamilyCode ||
      current.ADC_NBits != board.ADC_NBits ||
      current.Channels != board.Channels ||
      std::strncmp(current.AMC_FirmwareRel, board.AMC_FirmwareRel,
                   sizeof(board.AMC_FirmwareRel)) ||
      std::strncmp(current.ROC_FirmwareRel, board.ROC_FirmwareRel,
                   sizeof(board.ROC_FirmwareRel)))
    throw std::runtime_error("board or firmware changed, reconnect read-only");
}
template <size_t N> static std::string fixed(const char (&s)[N]) {
  return {s, strnlen(s, N)};
}
py::dict Device::info() {
  require();
  return py::dict(
      "model"_a = fixed(board.ModelName), "model_code"_a = board.Model,
      "family"_a = board.FamilyCode, "serial"_a = board.SerialNumber,
      "sdk_channels"_a = board.Channels, "bits"_a = board.ADC_NBits,
      "pcb"_a = board.PCB_Revision, "roc"_a = fixed(board.ROC_FirmwareRel),
      "amc"_a = fixed(board.AMC_FirmwareRel),
      "license_field_nonempty"_a = (board.License[0] != 0),
      "firmware"_a = qdc()        ? "DPP-QDC"
                     : standard() ? "non-DPP"
                                  : "unverified",
      "firmware_rc"_a = fwrc,
      "firmware_enum"_a =
          fwrc ? py::object(py::none()) : py::object(py::int_(int(fw))),
      "sdk"_a = versions());
}
py::dict Device::configuration() {
  require();
  py::dict cfg, errors;
  auto get = [&](std::string name, int rc, auto &v) {
    if (rc)
      errors[py::str(name)] = rc;
    else
      cfg[py::str(name)] = int64_t(v);
  };
  U u{};
  CAEN_DGTZ_AcqMode_t mode{};
  get("acq_mode", CAEN_DGTZ_GetAcquisitionMode(h, &mode), mode);
  get("group_mask", CAEN_DGTZ_GetGroupEnableMask(h, &u), u);
  // The SDK entry point is variadic. An unidentified DPP firmware may
  // require a channel argument even though standard firmware ignores it.
  get("record_length", CAEN_DGTZ_GetRecordLength(h, &u, 0), u);
  CAEN_DGTZ_TriggerMode_t tr{};
  get("external_trigger", CAEN_DGTZ_GetExtTriggerInputMode(h, &tr), tr);
  get("software_trigger", CAEN_DGTZ_GetSWTriggerMode(h, &tr), tr);
  if (standard()) {
    uint16_t factor{};
    get("decimation", CAEN_DGTZ_GetDecimationFactor(h, &factor), factor);
    get("post_percent", CAEN_DGTZ_GetPostTriggerSize(h, &u), u);
    CAEN_DGTZ_ZS_Mode_t zs{};
    get("zs", CAEN_DGTZ_GetZeroSuppressionMode(h, &zs), zs);
  }
  if (qdc()) {
    CAEN_DGTZ_DPP_AcqMode_t a{};
    CAEN_DGTZ_DPP_SaveParam_t b{};
    int rc = CAEN_DGTZ_GetDPPAcquisitionMode(h, &a, &b);
    get("dpp_mode", rc, a);
    get("save_param", rc, b);
    for (int t = ANALOG_TRACE_1; t <= DIGITAL_TRACE_4; t++) {
      int probe{};
      get("probe_" + std::to_string(t),
          CAEN_DGTZ_GetDPP_VirtualProbe(h, t, &probe), probe);
      std::array<int, MAX_SUPPORTED_PROBES> supported{};
      int count = 0;
      const auto key = py::str("supported_probes_" + std::to_string(t));
      const int query = CAEN_DGTZ_GetDPP_SupportedVirtualProbes(
          h, t, supported.data(), &count);
      if (query)
        errors[key] = query;
      else {
        if (count < 0 || count > MAX_SUPPORTED_PROBES)
          throw std::runtime_error("invalid SDK probe count");
        py::list codes;
        for (int j = 0; j < count; ++j)
          codes.append(supported[j]);
        cfg[key] = codes;
      }
    }
  }
  for (U i = 0; i < 4; i++) {
    auto g = "g" + std::to_string(i) + "_";
    get(g + "dc", CAEN_DGTZ_GetGroupDCOffset(h, i, &u), u);
    if (standard()) {
      CAEN_DGTZ_TriggerPolarity_t pol{};
      get(g + "threshold", CAEN_DGTZ_GetGroupTriggerThreshold(h, i, &u), u);
      get(g + "polarity", CAEN_DGTZ_GetTriggerPolarity(h, i, &pol), pol);
      get(g + "trigger_mask", CAEN_DGTZ_GetChannelGroupMask(h, i, &u), u);
      get(g + "self", CAEN_DGTZ_GetGroupSelfTrigger(h, i, &tr), tr);
    }
    if (qdc())
      get(g + "pretrigger", CAEN_DGTZ_GetDPPPreTriggerSize(h, i, &u), u);
  }
  if (qdc())
    for (U i = 0; i < 32; i++) {
      auto c = "ch" + std::to_string(i) + "_";
      CAEN_DGTZ_PulsePolarity_t pol{};
      get(c + "threshold", CAEN_DGTZ_GetChannelTriggerThreshold(h, i, &u), u);
      get(c + "polarity", CAEN_DGTZ_GetChannelPulsePolarity(h, i, &pol), pol);
    }
  cfg["unavailable_sdk_errors"] = errors;
  return cfg;
}
void Device::setThreshold(U group, U value, U confirmation, U expected) {
  require();
  if (running || buffer || !standard() || group >= 4 || value > 4095 ||
      confirmation != board.SerialNumber)
    throw std::runtime_error("threshold write denied");
  checkIdentity();
  U old{};
  check(CAEN_DGTZ_GetGroupTriggerThreshold(h, group, &old),
        "read previous threshold");
  if (old != expected)
    throw std::runtime_error("threshold changed after confirmation");
  check(CAEN_DGTZ_SetGroupTriggerThreshold(h, group, value),
        "SetGroupTriggerThreshold");
  U actual{};
  check(CAEN_DGTZ_GetGroupTriggerThreshold(h, group, &actual),
        "verify threshold manually");
  if (actual != value)
    throw std::runtime_error("threshold mismatch, inspect hardware");
}

void Device::setAcquisition(const std::string &field, U group, U value,
                            U confirmation, U expected) {
  require();
  if (running || buffer || !standard() || group >= 4 ||
      confirmation != board.SerialNumber)
    throw std::runtime_error("standard idle DT5740 required");
  checkIdentity();
  auto key = py::str(field);
  if (configuration()[key].cast<U>() != expected)
    throw std::runtime_error("setting changed during approval");
  auto prefix = "g" + std::to_string(group) + "_";
  if (field == "group_mask" && value && value <= 15)
    check(CAEN_DGTZ_SetGroupEnableMask(h, value), "group mask");
  else if (field == "record_length" && value >= 64 && value <= 196608)
    check(CAEN_DGTZ_SetRecordLength(h, value, 0), "record length");
  else if (field == "post_percent" && value <= 100)
    check(CAEN_DGTZ_SetPostTriggerSize(h, value), "post trigger");
  else if (field == prefix + "dc" && value <= 65535)
    check(CAEN_DGTZ_SetGroupDCOffset(h, group, value), "DC offset");
  else if (field == prefix + "trigger_mask" && value <= 255)
    check(CAEN_DGTZ_SetChannelGroupMask(h, group, value), "trigger mask");
  else if (field == prefix + "polarity" && value <= 1)
    check(CAEN_DGTZ_SetTriggerPolarity(
              h, group, static_cast<CAEN_DGTZ_TriggerPolarity_t>(value)),
          "polarity");
  else
    throw std::invalid_argument("unapproved acquisition setting");
  if (configuration()[key].cast<U>() != value)
    throw std::runtime_error("DT5740 readback mismatch");
}
