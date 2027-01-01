#include "hardware/device.hpp"
PYBIND11_MODULE(_caen_hw, m) {
  m.def("versions", &versions);
  py::class_<Device>(m, "Device")
      .def(py::init<int>())
      .def("info", &Device::info)
      .def("configuration", &Device::configuration)
      .def("set_threshold", &Device::setThreshold)
      .def("set_acquisition", &Device::setAcquisition)
      .def("start", &Device::start)
      .def("prepare_decoder", &Device::prepare_decoder)
      .def("release_decoder", &Device::release_decoder)
      .def("read", &Device::read)
      .def("decode", &Device::decode)
      .def("stop", &Device::stop)
      .def("close", &Device::close);
}
