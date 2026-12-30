#include "hardware/device.hpp"
#include <pybind11/numpy.h>
using namespace pybind11::literals;
template <class T> static py::array_t<T> copytrace(const T *src, U n) {
  if (!src || !n || n > 192 * 1024)
    throw std::runtime_error("invalid SDK trace length or pointer");
  py::array_t<T> out(n);
  std::memcpy(out.mutable_data(), src, n * sizeof(T));
  return out;
}
py::list Device::decode(const py::bytes &packet) {
  require();
  if (!buffer)
    throw std::runtime_error("no active SDK buffers");
  std::string bytes = packet;
  if (bytes.size() > capacity || bytes.empty() || bytes.size() % sizeof(U))
    throw std::runtime_error("invalid packet size");
  char *data = bytes.data();
  U n = bytes.size();
  py::list result;
  if (standard()) {
    U count{};
    check(CAEN_DGTZ_GetNumEvents(h, data, n, &count), "GetNumEvents");
    if (count > n / sizeof(U))
      throw std::runtime_error("invalid SDK event count");
    for (U j = 0; j < count; j++) {
      CAEN_DGTZ_EventInfo_t header{};
      char *ptr = nullptr;
      check(CAEN_DGTZ_GetEventInfo(h, data, n, j, &header, &ptr),
            "GetEventInfo");
      const auto offset =
          reinterpret_cast<uintptr_t>(ptr) - reinterpret_cast<uintptr_t>(data);
      if (!ptr || offset >= n || offset % sizeof(U))
        throw std::runtime_error("invalid SDK event pointer");
      check(CAEN_DGTZ_DecodeEvent(h, ptr, &evt), "DecodeEvent");
      if (!evt)
        throw std::runtime_error("empty SDK event");
      const auto before = result.size();
      auto &v = *static_cast<CAEN_DGTZ_UINT16_EVENT_t *>(evt);
      for (U i = 0; i < 32; ++i)
        if (v.ChSize[i]) {
          result.append(py::dict(
              "channel_id"_a = i, "timestamp"_a = header.TriggerTimeTag,
              "counter"_a = header.EventCounter, "pattern"_a = header.Pattern,
              "mask"_a = header.ChannelMask, "packet_event"_a = j,
              "board_id"_a = header.BoardId,
              "sdk_event_size"_a = header.EventSize,
              "raw_adc"_a = copytrace(v.DataChannel[i], v.ChSize[i])));
        }
      if (result.size() == before)
        throw std::runtime_error("standard event has no channel traces");
    }
  } else {
    std::array<U, MAX_DPP_QDC_CHANNEL_SIZE> counts{};
    check(CAEN_DGTZ_GetDPPEvents(h, data, n, list.data(), counts.data()),
          "GetDPPEvents");
    for (U i = 0; i < counts.size(); i++) {
      if (counts[i] && (!list[i] || i >= 32 || counts[i] > n / sizeof(U)))
        throw std::runtime_error("unexpected QDC channel mapping");
      auto events = static_cast<CAEN_DGTZ_DPP_QDC_Event_t *>(list[i]);
      for (U j = 0; j < counts[i]; j++) {
        auto &e = events[j];
        auto row = py::dict("channel_id"_a = i, "sub_channel"_a = e.SubChannel,
                            "format"_a = e.Format, "sdk_time_tag"_a = e.TimeTag,
                            "extended"_a = e.isExtendedTimeStamp,
                            "sdk_charge"_a = e.Charge,
                            "sdk_baseline"_a = e.Baseline, "pur"_a = e.Pur,
                            "overrange"_a = e.Overrange, "extras"_a = e.Extras);
        if (mixed && e.Waveforms) {
          check(CAEN_DGTZ_DecodeDPPWaveforms(h, &e, wave),
                "DecodeDPPWaveforms");
          auto &w = *static_cast<CAEN_DGTZ_DPP_QDC_Waveforms_t *>(wave);
          row["dual"] = w.dualTrace;
          row["analog_probe"] = w.anlgProbe;
          row["digital_probe1"] = w.dgtProbe1;
          row["digital_probe2"] = w.dgtProbe2;
          if (w.Ns) {
            row["trace1"] = copytrace(w.Trace1, w.Ns);
            if (w.dualTrace)
              row["trace2"] = copytrace(w.Trace2, w.Ns);
            if (w.DTrace1)
              row["digital1"] = copytrace(w.DTrace1, w.Ns);
            if (w.DTrace2)
              row["digital2"] = copytrace(w.DTrace2, w.Ns);
            if (w.DTrace3)
              row["digital3"] = copytrace(w.DTrace3, w.Ns);
            if (w.DTrace4)
              row["digital4"] = copytrace(w.DTrace4, w.Ns);
          }
        }
        result.append(row);
      }
    }
  }
  return result;
}
