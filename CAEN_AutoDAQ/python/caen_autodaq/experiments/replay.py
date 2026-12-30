"""Read only trusted archived SDK packets. No start/stop or settings writes."""

from pathlib import Path

import h5py

from ..storage import Archive, asjson, metadata, packets, unique, verify
from . import _Counts, decode


def redecode(session, path):
    path = Path(path).expanduser().resolve()
    # Verify both committed columns and packet checksums before the first C call.
    with session.replay_lease() as dev, h5py.File(path, "r") as f:
        if not f.attrs.get("packets", 0):
            raise ValueError("source contains no raw SDK packets")
        checked = verify(path)
        m = metadata(f)
        if (
            m.get("board_info") != dev.info()
            or m.get("acquisition_config") != dev.configuration()
            or checked["metadata"] != m
            or checked["packets"] != f.attrs["packets"]
        ):
            raise ValueError("requires matching archive, device, firmware, SDK and configuration")
        out = unique(session.root, "redecoded") / "experiment.h5"
        copied = dict(
            m,
            redecoded_from=str(path),
            source_integrity=checked["integrity"],
            source_state=checked["state"],
            source_software_version=m.get("software_version"),
        )
        if "manifest_sha256" in f.attrs:
            copied["source_manifest_sha256"] = f.attrs["manifest_sha256"]
        counters = _Counts(m["board_info"]["firmware"] == "non-DPP")
        with Archive(out, copied) as archive:
            dev.prepare_decoder()
            try:
                for raw in packets(f):
                    i = archive.packet(raw)
                    data = decode(dev, raw, m["board_info"], m["acquisition_config"])
                    archive.append(data, i)
                    counters.add(i, data)
                if not counters.events:
                    raise RuntimeError("no events decoded from committed packets")
                archive.f.attrs["run_summary"] = asjson(
                    dict(
                        **counters.summary(),
                        operation="redecode",
                        packets=checked["packets"],
                        source_rows=checked["rows"],
                    )
                )
            finally:
                dev.release_decoder()
    return str(out)
