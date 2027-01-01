#pragma once
#include <CAENDigitizer.h>
#include <array>
#include <cstring>
#include <pybind11/pybind11.h>
#include <stdexcept>
#include <string>
namespace py = pybind11;
using U = uint32_t;
inline void check(int rc, const char *op) {
  if (rc)
    throw std::runtime_error(std::string(op) + " failed, SDK code " +
                             std::to_string(rc));
}
struct Digitizer {
  virtual ~Digitizer() = default;
  virtual py::dict info() = 0;
  virtual py::dict configuration() = 0;
  virtual void start(U confirmation) = 0;
  virtual py::bytes read() = 0;
  virtual void stop() = 0;
  virtual void close() = 0;
};
class Device final : public Digitizer {
  int h = -1;
  CAEN_DGTZ_BoardInfo_t board{};
  CAEN_DGTZ_DPPFirmware_t fw{};
  int fwrc = -1;
  bool running = false;
  bool reading = false;
  bool mixed = false;
  char *buffer = nullptr;
  U capacity = 0;
  void *evt = nullptr, *wave = nullptr;
  std::array<void *, MAX_DPP_QDC_CHANNEL_SIZE> list{};
  bool allocated = false;
  void require() const;
  void checkIdentity() const;
  bool qdc() const { return fwrc == 0 && fw == CAEN_DGTZ_DPPFirmware_QDC; }
  bool standard() const { return fwrc == 0 && fw == CAEN_DGTZ_NotDPPFirmware; }
  void freeAll();

public:
  explicit Device(int usb);
  ~Device() override;
  Device(const Device &) = delete;
  Device &operator=(const Device &) = delete;
  py::dict info() override;
  py::dict configuration() override;
  void setThreshold(U group, U value, U confirmation, U expected);
  void setAcquisition(const std::string &field, U group, U value, U confirmation, U expected);
  void start(U confirmation) override;
  void prepare_decoder();
  void release_decoder();
  py::bytes read() override;
  py::list decode(const py::bytes &);
  void stop() override;
  void close() override;
};
py::dict versions();
