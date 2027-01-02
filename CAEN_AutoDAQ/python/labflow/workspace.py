"""Visible, operator-selected library and per-experiment records."""

import hashlib
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .topology import LIBRARY, SEEDS, read_json, scan

# Exact bundled revision 1 files. Never replace a local edit or restore a deletion.
_PRISTINE_REV1 = {
    **{
        "scope": "c2897fd88c088a6973ffd144f12a5739f70621c8339a9092c240b1c407862ef0",
        "generator": "30dac10c4139513d50e06c7c76fe5f156e0e0825042a9afba533c1a050bab545",
    },
    "n1410": "c9568478d35193aac4422ef1e24876239893966126b7ff32c6557ddddb83579d",
    "n1419": "3e0a92791d8dd66a66b31fc213c15e4be0a90dad6982c34a3bb3765f16d4b2b7",
    "n1470": "6b035667ba27eda06603095ade536b48233e1085d6a9e8c7c63349d30b78bf0c",
    "n1471": "7100a6ebddad4eb35420472868eba5f5fca67da6ae9154ff7d9f08a191da6962",
    "n1471h": "031f8e33095fb6a2ff0751e1b7b9f568615f41e3785c37b6ee5be2a681614c3b",
}


_PRE_PLUGIN = {
    "n1471": "f67c4e70b93591b128757625b3f7886f375c9fb13046e2e5a3b8646aaee4d578",
    "dt2745": "f121e5526de4ecbb0b1d1564b3ce433026f8a14de41b893a375753457cf30e00",
    "dt2730": "f4d9d05a9bcb28197bc871c255e4e8d3de10fa215bd9f4eb1a368edf7acbaecf",
    "vx2730": "7ada9e0822c595ff1cfb718ac459604109f73ba8663daaafd2842e61bea3dc29",
    "n1470": "a4fa7f3ca22df1dcc1f3bcd3854f572f22772f9021c6da5fe123cbe28c4c4dfa",
    "dt2740": "3bc793768b148a7aa458803a0ea7962ab1fd245a085849b49794a2c2ced31473",
    "n1410": "963b30fce730eb8c42c8180a8858f3a410fc74df6ed0744644eb48bc5b49ffaa",
    "infiniivision3000t": "9d5e8f9a340e9b931da83717335db653b51254b05896b91f8e0e8534f4c75619",
    "scope": "8580c98f82300d595f1e8d058d106f92bdfa673b83e50e667a2f31d10751a9c8",
    "mhv4": "45b5e2136d56dd74d50b0af92859175e64b2c34dbc66be47cfad716b6309ed01",
    "dt5740": "c5b6162e28a532f5aaf8cfcd78027f15c505e57b90ca34a8281e34fef90e7044",
    "n1081b": "54a36c519aa9e2e51b4d9f837e5f93fef0ff27fbd6b9efc1fa973ceab3f9fec4",
    "vx2745": "fdde542d527a2b5bcd7732fd8e5339e9ccd19e1c72d904555a61bf37234fc75d",
    "generator": "4a55e490918dea550075e32de79d9a78f8e3477157b666e1ef08760054f73aaa",
    "dg1000z": "8495657dd7a54c2db83d36ef22b2ded8154fa7a0935312fa430600a2b68911f8",
    "ds1000z": "c2f3b6a76dceb3b4a6f23c519dd55c48aa915d525b2129e0b9a2207f3af986cc",
    "n1419": "1b2a2a67fd62d17a4f5a35846929d8e535b131593d867284635faa8603660316",
    "n1471h": "d4b8db0fe31670bc8af4c8c7c71476261055f49c82715307e9532a49b57f5339",
    "vx2740": "0f7b70a916a2be667ca75b050e19c29fc8717a1ccdcec267ff2a78290ded647d",
}


_PRE_MONITOR = {
    "n1471": "03e11c82217458cdb9b0be4ef1b8309a8e40792e3c3f9b3f972ddf7538bc9e64",
    "dt2745": "4083f5919de0ee5fdd49d1b504dc845e4a98f42e53290f02b69b238b6c9a29aa",
    "dt2730": "aa7ecc1ea64a56f32d5f856dd4800ccca169ea2bffb9ca6efd41917d5ccc9d81",
    "vx2730": "fd4ff70a6e4cfa004a405ff8e7d5f21936a43ecb70ae89d43368334ce940d7f2",
    "n1470": "e12137689251314d3de21bdb4d185274f4aa1cf190014661585fa8f2b060c3f4",
    "dt2740": "f147e04d66ebf4b0c18dfdb7adb43548b85e0afe3c41ce45a6de506ae13eaf01",
    "n1410": "76c3ab1a98035d394f6e96caa151ccea9256820bfc0146603f4e43e89afece51",
    "infiniivision3000t": "d19494b88c96b20b50370660b2ae5678a35b45228acaa09e3044af3c3d3db3a8",
    "scope": "73107579650123d675552b3ec0c9defbe22c25d272b4b3742c5bb1f036cf24c2",
    "mhv4": "e62d77f5c414bc7e61c3dde8c3f402fbac8f242e348e405a96b81c4c3e25f40c",
    "dt5740": "fd03d354485619c07880a572c249a81979d869884684f99dda66462a20e2e3c2",
    "n1081b": "43e247aed7a0beac8a9e2b73998e4f4cb43b3b120bdaa9d514bfa8972d23dd77",
    "vx2745": "b47c45fe61b1af8969ef7001d729d018a386bfdf3196adf088f3e714101e81c5",
    "generator": "2b6cfab0539f7ac8046fd554fe242dfed64ea75d1f8b5b50bcfab720372687cc",
    "dg1000z": "7eeb4a79872b21589992ebacc7d874fa8b254162804784b167aa82ce13d84cb1",
    "ds1000z": "e1756d7dce21dfb88428b98d2110120d71df0f99a7becb4b0dbb735e8fde5cfa",
    "n1419": "67873d4d798953aec0e624c48e269bad748ee70cd44e822ecb321a825d268aaa",
    "n1471h": "c9c7b53c3f356f8d490a752c7998c3bd31da83f6c5077cc1e5c5e13aed05ca44",
    "vx2740": "6fb6864a2e1066e671fa7a22ee28b452df1f82a8f86aee3a9486d1e37966d88c",
}


_PRE_CONTROL = {
    "n1471": "63b49641076086e25aecb45faa36d08facb6a3b88b07ea0f07a3b42a7eda5af6",
    "dt2745": "ae5f6c38c169d09dc0aa51658dbf0d1b7013ebf5e14234eea6b570590d13da61",
    "dt2730": "3911b04c3e184a177ba151813e2afbfd43d912218102dc2f56ce496cc3a53996",
    "vx2730": "b3aba17083ed0c26a995e24f0ed83ec669fb465a16145801fe3f858612819cfb",
    "n1470": "3aa656e1e21cda1ff0c4465e28ac8ec2fb835f49d0197cbbf94a1c04ace0b0a0",
    "dt2740": "ca989357def5d73227e54311e887539fbb89f7e356a9b4ee25278f1e9860ea03",
    "n1410": "dc2ef19b7621dd33d9f7f1d8f55ee47d14d31517ad1f1263e7bdb983ea95a9cb",
    "infiniivision3000t": "44c0b4cd803f4469ed2e3dbfb39392ab97e4ee875db2686642afeb151f0c9977",
    "scope": "cc7edb31dc3d5e1784fa923efe0b8d256c6bce09e56d25692706f642ff5047ff",
    "mhv4": "04f11a4313a89c06bc6239e9334bd9958a0006debcfd08936e362e7f848295cd",
    "dt5740": "9b94410693ee2e32e4becf035d8ec6a4da4ceb05f36e45d3074f63b20aa57681",
    "n1081b": "910af75336402902beec13839d4ec5bff323b6fa6f222c1e0999a2f2365e7633",
    "vx2745": "ebe60302715b15d22e941633ca026923a1645fc393ff4e8fe7e230da8d23dceb",
    "generator": "dcb5e3d6a5636ab0ba2341a696275f5404a1c4de2fa52f777b7225d4e807631f",
    "dg1000z": "805a80fd549f5749c139ffbb2b5e1461b58ace8f91ea2cb15f1740b1073a648c",
    "ds1000z": "a159aa7cc50033a9914c6f7f5420a9f0056443fc7b82cbdbae5d4c039cf96da1",
    "n1419": "a4cb877570a50e95c7e810f00c2ccabc6c0f0e29ec14758960415e8e3997be68",
    "n1471h": "63a94f5331d7bfda16d1bf0c44df027d684e094c4317f7dfd0c13d4c5d1db7ea",
    "vx2740": "704399752b62224ebef7f5c90f94e51d051bf7aa5770b75015e84c2e8b61b356",
}
_PRE_CONTROL_DRIVERS = {
    "visa_bench.py": "3cd170f32801e3f197f30fa594d387c1df10b3f6240fc08f3f70dd52444b0972",
    "mesytec_mhv4.py": "647a4348fe21171c5788a985855f8865f96f5d553a8863d77c82f4b75d89eaae",
    "caen_n14xx.py": "8a1c50f935a79e0649d3b59813604d627143ab5f223f0b93cd76f7771cb0bfd4",
    "caen_dig2.py": "50c41cc8c767d7179807da336cbcbb19fabb4db0f7fafc4dc62f02311fc315a4",
    "caen_dt5740.py": "57775937c23bc8081fe1959f087a1ab1a2e8dbde9b7ce18a9b88d187a86c305b",
    "caen_n1081b.py": "aab6f8f965e5a44db92859757fea171e5da660121623294bd359b77e67d24ffe",
}


_PRE_SUSTAIN = {
    "n1419": "d46e42d837d520029b831f3d558740a0ada408229a13b6a8ad72b66bd454bebb",
    "n1470": "0704b406d913a5848d75b8cc8fc9a0362820603b5258d4104f969b2009446d54",
    "n1471": "9aa975f848fc837057d6731f60de5525181c58b8b5212a58b0308b953adbd323",
    "mhv4": "9a41557c2e75ca1ee950fef232737480e72af187adb1dc2048f2b805c121a68d",
    "dg1000z": "975ccc4f79fb6325e27f5d2d2cbd072c4b2bb4b0318e0cd7aa35d434dae60bcc",
}
_PRE_STOP_DRIVERS = {
    "caen_n14xx.py": "ad78c2f0fb503747dc23930046d2df0f5fcf23782e3e5205c5eed388e21486a2",
    "mesytec_mhv4.py": "72d89b52a8c94490560ca1adff4509de5f59a496a0de5e9b2ceebc381f46fbd2",
}
_PRE_STOP = {
    "dg1000z": "27b4869b1ca6da18d8ea6fb3ba8f66ce9ca5bc9ea8510f2b52f7b48ad9e1e1f1",
    "ds1000z": "44c6918d1dc879e8fa849525f08d0393fdb4f7e3ccad7605ac6019d416f91615",
    "dt2730": "a706ff6445594c384774ddbad4a2b6a48dd041f282aece649eb303c0b5690485",
    "dt2740": "2b3637daea598dfb4e3b1f3a007084ed2cd21eb72c48f8d3e8cc61e9bce2ff80",
    "dt2745": "be668b79e8af929292fb576490be3fcd12170fb13b89a6b178a2bb5cd4a8b79d",
    "dt5740": "b0d966c311cd4a8e9bef9fc9780f1fa9f4051f979361bc112b88e3574e3c8aa8",
    "generator": "6ee4743df4e0033e3cfb56a2d87d17cb7a7c9c515e164e07181b4cad7e6bb766",
    "infiniivision3000t": "f0bf9033c97dbeac47dc00521fc2d479b34b70abc96da90e7fa80b3de3ebf388",
    "mhv4": "b13d4d00fffec0043ff1e7a4097377fb756215185993e8e7bd641c991d4eb016",
    "n1081b": "07c3b4712663198e4bc15a1a51af3d20fd799349ef169f5af460c200c88aa411",
    "n1410": "dac834be37d79aae7e47ab47059176ff775edd91c3aadbb050a0f5cf53d0ce7f",
    "n1419": "ec620f0ff7abd6d85b7e0c1a1e917c430438e634580155503228c9fb475714eb",
    "n1470": "f1b905614c1a16508084e74fecacbb01cc4b30e4d974115e96966606ff09bec1",
    "n1471": "acf4d95d997dacfe3352684d2a00d628422b2d61ee70671a7262c6d0b0c247db",
    "n1471h": "2a8400e3705612361032c1e5419c6b4002e14b5c6f576d10113d574cef6625e4",
    "scope": "0a2a5f237f5da6dabf2ffa53ca42f5fad6f83c1b84c2f158df2983fec6c3c32b",
    "vx2730": "8f5b43cbc9985be45de3c7252701ce548f35132e3e60b27da7833acae32626c4",
    "vx2740": "1cacf411fd19e359c0e4c9844877e9a7b6571bb201e54a4a46c1f2f0edfbb542",
    "vx2745": "ecf73193625386871af243ef85879a86eb4d7c64443fa3a762e6b24e29ce284a",
}
_PRE_ADJUST = {
    "n1419": "a24a480de562b0158ed9207168ce23b9f1898b00deb80b1134e39256d59b1748",
    "n1470": "f79d308a87a25b3dd95aa0e59d182527779ce95871045688573fe97b5dc3fefa",
    "n1471": "226a9c3389b82bbde0abb259db0b4d5b6703e12ce319c0ed16e315c51cf80e08",
    "mhv4": "62d21691b5076ce02a77fecaaeee475ce33f99eb6e7352688ae4ddc83d752910",
}
_PRE_ADJUST_DRIVERS = {
    "caen_n14xx.py": "2b41e83e281ab01658309b21d68db43a1ff4d0d877f497100b2aa9efcf18d488",
    "mesytec_mhv4.py": "6d44f1b49f3879c062559f4529c7b3388cba5de49ba4795cf0a31cf5a59ebab9",
}
_PRE_DETECTOR_DRIVERS = {
    "caen_n14xx.py": "7a65d546374f26ea1218076b7c2e074d6d75be6f3d004441af818cf95054b61d",
    "mesytec_mhv4.py": "140c6a40f6eaab877fa6744e437c7458a203fda6780bff390794b32e4fe0ff74",
}
_PRE_SUSTAIN_DRIVERS = {
    "caen_n14xx.py": "8e2545b81dfbf0883a077eab9950d8e48f3fb84fa3ffc2ecd70ad85e185c4916",
    "mesytec_mhv4.py": "fb5209dd2639e8e6d22ae73c34dc5019c46a748829cf6481ed1153e9250fcb1f",
    "visa_bench.py": "f7cd3205f1d8fa88e8ecb54925df606ed2c8e86eda4de3496c968dc2e4ffb852",
}


def seed_drivers(path, previous):
    folder = path / "Drivers"
    if folder.is_symlink():
        raise ValueError("Drivers must be a local directory")
    known = dict(previous.get("seeded_drivers", {}))
    # The shared manifest is untrusted. Never use a checksum from it to replace user code.
    for src in sorted((SEEDS.parent / "Drivers").glob("*.py")):
        if src.name.startswith("_"):
            continue
        data = src.read_bytes()
        dst = folder / src.name
        if (
            not dst.is_symlink()
            and dst.is_file()
            and dst.stat().st_size <= 256000
            and hashlib.sha256(dst.read_bytes()).hexdigest()
            in (
                _PRE_CONTROL_DRIVERS.get(src.name),
                _PRE_SUSTAIN_DRIVERS.get(src.name),
                _PRE_DETECTOR_DRIVERS.get(src.name),
                _PRE_ADJUST_DRIVERS.get(src.name),
                _PRE_STOP_DRIVERS.get(src.name),
            )
        ):
            temp = dst.with_name(dst.name + "." + uuid4().hex + ".tmp")
            with temp.open("xb") as f:
                f.write(data)
            temp.replace(dst)
        elif src.name in known:
            continue
        if not dst.exists() and not dst.is_symlink():
            with dst.open("xb") as f:
                f.write(data)
        known[src.name] = hashlib.sha256(data).hexdigest()
    return known


def settings():
    return Path(os.environ.get("LABFLOW_SETTINGS", Path.home() / "LabFlow" / "Settings.json"))


def root():
    if settings().is_file():
        path = Path(read_json(settings())["root"])
        if path.is_absolute():
            return path
    return None


def output(base):
    if str(base) not in ("data", "results") or not os.environ.get("LABFLOW_DESKTOP_OUTPUT"):
        return base
    r = root()
    if not r:
        return base
    if os.environ.get("LABFLOW_DESKTOP_OUTPUT") == "mcp":
        from caen_autodaq.mcp.bridge import request

        try:
            active = request("output_directory", ipc_timeout=2).get("directory")
        except (RuntimeError, OSError) as exc:
            if isinstance(exc.__cause__, (FileNotFoundError, ConnectionRefusedError)):
                active = None
            else:
                raise
        if active:
            return Path(active) / ("Raw" if str(base) == "data" else "Analysis")
    return r / "Experiments" / "Manual" / ("Raw" if str(base) == "data" else "Analysis")


def save(path, obj):
    temp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")
    temp.replace(path)


def now():
    return datetime.now(UTC).isoformat()


class Workspace:
    def __init__(self):
        self.path = None
        self.models = LIBRARY
        self.errors = []
        self.run = None
        self.last = None
        from .journal import Journal
        from .raw_inventory import RawTracker

        self.raw_tracker = RawTracker()
        self.journal = Journal()
        self.signature = None
        try:
            saved = root()
            if saved and saved.is_dir():
                self.select(saved, False)
            elif saved:
                self.errors.append("原实验目录不可用，请重新选择")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.errors.append("请选择实验目录 · " + str(exc))

    def select(self, path, persist=True):
        if self.run:
            raise ValueError("请先结束当前记录")
        path = Path(path).resolve()
        folder = path / "Instruments"
        (path / "Detectors").mkdir(parents=True, exist_ok=True)
        (path / "Devices").mkdir(parents=True, exist_ok=True)
        folder.mkdir(parents=True, exist_ok=True)
        (path / "Experiments").mkdir(exist_ok=True)
        (path / "Drivers").mkdir(exist_ok=True)
        manifest = folder / "Library.json"
        previous = read_json(manifest) if manifest.exists() else {}
        # Original libraries did not track individual seeds. Respect past deletions.
        legacy = {"amp", "csa", "detector", "dt5740", "generator", "scope", "splitter", "supply"}
        known = set(previous.get("seeded_ids", legacy if previous else ()))
        additions = LIBRARY.keys() - known
        from .analyzers import seed
        from .panels import seed_panels

        analyzers = seed(path, previous.get("seeded_analyzers", []))
        panels = seed_panels(path, previous)
        drivers = seed_drivers(path, previous)
        if (
            additions
            or drivers != previous.get("seeded_drivers")
            or panels != previous.get("seeded_panels")
            or analyzers != previous.get("seeded_analyzers")
        ):
            for key in sorted(additions):
                src = SEEDS / (key + ".instrument.json")
                dst = folder / src.name
                if not dst.exists():
                    with dst.open("xb") as f:
                        f.write(src.read_bytes())
            save(
                manifest,
                dict(
                    previous,
                    version=1,
                    seeded_drivers=drivers,
                    seeded_panels=panels,
                    seeded_analyzers=analyzers,
                    seeded=True,
                    seeded_ids=sorted(known | additions),
                ),
            )
        for key, checksum in [
            *_PRISTINE_REV1.items(),
            *_PRE_PLUGIN.items(),
            *_PRE_MONITOR.items(),
            *_PRE_CONTROL.items(),
            *_PRE_SUSTAIN.items(),
            *_PRE_ADJUST.items(),
            *_PRE_STOP.items(),
        ]:
            dst = folder / (key + ".instrument.json")
            if (
                not dst.is_symlink()
                and dst.is_file()
                and dst.stat().st_size < 128000
                and hashlib.sha256(dst.read_bytes().removesuffix(b"\n") + b"\n").hexdigest() == checksum
            ):
                save(dst, read_json(SEEDS / dst.name))
        if persist:
            settings().parent.mkdir(parents=True, exist_ok=True)
            save(settings(), {"root": str(path)})
        from .journal import Journal

        self.journal = Journal()
        self.path = path
        self.last = None
        self.reload(True)

    def reload(self, force=False):
        if not self.path or self.run:
            return False
        folder = self.path / "Instruments"
        sig = sorted(
            (p.relative_to(self.path).as_posix(), s.st_ino, s.st_ctime_ns, s.st_mtime_ns, s.st_size)
            for p in [
                *folder.glob("*.instrument.json"),
                *(self.path / "Drivers").glob("*.py"),
                *(self.path / "Panels").glob("*/*"),
            ]
            if (s := p.lstat())
        )
        sig = hashlib.sha256(json.dumps(sig).encode()).hexdigest()
        if not force and self.signature == sig:
            return False
        self.models, self.errors = scan(folder, force=force)
        self.signature = sig
        return True

    def experiment(self, name):
        if not self.path:
            raise ValueError("请先选择实验根目录")
        title = re.sub(r"[^\w -]", "_", name).strip() or "Experiment"
        return self.path / "Experiments" / title

    def raw(self):
        if self.run:
            return Path(self.run["directory"]) / "Raw"
        return self.path / "Experiments" / "Manual" / "Raw" if self.path else Path("data").resolve()

    def info(self):
        return dict(
            root=str(self.path) if self.path else None,
            run=self.run,
            last_run=self.last,
            library_errors=self.errors,
            experiment=self.journal.snapshot(),
        )

    def continue_record(self, snapshot, proposal):
        from .recovery import review

        updated = review(self, snapshot, proposal["previous"])
        if updated != proposal:
            raise ValueError("接续条件已改变，请重新核查")
        return self.start(
            snapshot,
            proposal["goal"],
            proposal["plan"],
            continuation=proposal,
            requirements=proposal.get("requirements"),
        )

    def start(self, snapshot, goal, plan, *, continuation=None, requirements=None):
        if requirements is not None:
            from .acceptance import Requirements

            requirements = Requirements.model_validate(requirements).model_dump()
        if self.run:
            raise ValueError("已有运行记录")
        if not goal.strip():
            raise ValueError("请填写目标")
        uid = datetime.now().strftime("Run_%Y%m%d_%H%M%S_%f_") + uuid4().hex[:8]
        from .journal import steps

        folder = self.journal.ensure(self, snapshot["layout"]) / "Runs" / uid
        self.journal.append("Plan.md", goal + "\n" + plan)
        folder.mkdir(parents=True)
        for d in ("Raw", "Analysis", "Figures", "Report", "Metadata", "Logs"):
            (folder / d).mkdir()
        save(folder / "Metadata" / "context.json", snapshot)
        layout = snapshot["layout"]
        if (
            layout.get("relations")
            or layout.get("groups")
            or any(w.get("bundle") or w.get("logical") or w.get("excluded") for w in layout["cables"])
        ):
            save(
                folder / "Metadata" / "channel_map.json",
                dict(
                    revision=snapshot["revision"],
                    nodes=layout["nodes"],
                    bindings=snapshot.get("bindings", {}),
                    cables=layout["cables"],
                    groups=layout.get("groups", []),
                    relations=layout.get("relations", []),
                    source="declared",
                ),
            )
        from .evidence import sha

        record = dict(
            context_sha256=sha(folder / "Metadata/context.json"),
            analysis_ids=[],
            receipts={},
            version=1,
            id=uid,
            directory=str(folder),
            goal=goal,
            plan=plan,
            steps=steps(plan),
            experiment_id=self.journal.meta["id"],
            started=now(),
            state="running",
            progress=0,
            message="已建立记录",
            results=[],
        )
        if requirements:
            from .acceptance import describe

            save(folder / "Metadata" / "requirements.json", requirements)
            record["requirements"] = requirements
            record["requirements_sha256"] = sha(folder / "Metadata" / "requirements.json")
            record["message"] = "已约定 · " + describe(requirements)
        if continuation:
            record["continuation"] = {
                k: continuation[k] for k in ("previous", "record_sha256", "context_sha256", "warnings")
            }
            record["message"] = "接续 " + continuation["previous"] + " · 等待人工复核"
        save(folder / "run.json", record)
        self.run = record
        from .telemetry import notify

        notify(self.path, "run_started", run_id=uid, experiment_id=record["experiment_id"])
        self.journal.append("Notebook.md", uid + " · " + goal)
        return record

    def log(self, msg):
        if self.run:
            with (Path(self.run["directory"]) / "Logs" / "events.jsonl").open("a", encoding="utf8") as f:
                f.write(json.dumps(dict(time=now(), message=str(msg)), ensure_ascii=False) + "\n")

    def update(
        self,
        uid,
        message,
        progress=None,
        state=None,
        result=None,
        step=None,
        step_status=None,
        analysis_id=None,
        wiring=None,
        receipt=None,
        checkpoint=None,
    ):
        if not self.run or self.run["id"] != uid:
            raise ValueError("运行编号已失效")
        if self.run["state"] != "running" and (step is not None or progress is not None):
            raise ValueError("暂停或停止期间不可推进计划")
        r = dict(self.run, message=message, updated=now())
        if checkpoint is not None:
            r["checkpoint"] = checkpoint
        if receipt:
            from .evidence import local, sha

            if receipt not in r["analysis_ids"] or receipt in r["receipts"]:
                raise ValueError("分析回执归属错误")
            r["receipts"] = {
                **r["receipts"],
                receipt: sha(local(Path(r["directory"]), "Analysis/Job_" + receipt + "/status.json")),
            }
        if wiring:
            r["wiring_reviews"] = [*r.get("wiring_reviews", []), wiring]
        if analysis_id:
            r["analysis_ids"] = [*r.get("analysis_ids", []), analysis_id]
        if step is not None:
            if (
                type(step) is not int
                or not 0 <= step < len(r["steps"])
                or step_status not in ("running", "completed", "failed", "skipped", "waiting")
            ):
                raise ValueError("无效步骤")
            r["steps"] = [
                dict(v, status=step_status) if i == step else v for i, v in enumerate(r["steps"])
            ]
            progress = round(
                100 * sum(v["status"] in ("completed", "skipped") for v in r["steps"]) / len(r["steps"])
            )
        if progress is not None:
            if type(progress) is not int or not 0 <= progress <= 100:
                raise ValueError("进度为 0–100")
            r["progress"] = progress
        if result:
            folder = Path(r["directory"])
            file = (folder / result).resolve()
            if not file.is_relative_to(folder.resolve()) or not file.is_file():
                raise ValueError("结果必须为本次运行内已有文件")
            rel = str(file.relative_to(folder.resolve()))
            if rel not in r["results"]:
                r["results"] = [*r["results"], rel]
        if state:
            if state in ("running", "paused", "stopping"):
                r["state"] = state
                state = None
            elif state not in ("completed", "failed", "cancelled"):
                raise ValueError("无效状态")
            if state:
                r.update(state=state, finished=now())
            if state == "completed":
                r["progress"] = 100
        if state:
            from .acceptance import evaluate
            from .evidence import write_index

            if r.get("requirements"):
                check = evaluate(r)
                if state == "completed" and not check["met"]:
                    raise ValueError("验收未通过 · " + "；".join(check["missing"][:4]))
                r["acceptance"] = check
            r["raw_inventory"] = self.raw_tracker.seal(r, state == "completed")

            try:
                index = write_index(r)
                r["index"] = str(index.relative_to(r["directory"]))
            except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
                r["index_error"] = str(exc)[:300]
        save(Path(r["directory"]) / "run.json", r)
        self.run = r
        if state:
            from .telemetry import notify

            notify(self.path, "run_finished", run_id=uid, state=state)
        try:
            if state:
                self.log(message)
            self.journal.append("Notebook.md", uid + " · " + message)
        finally:
            if state:
                self.raw_tracker.reset()
                self.journal.latest = r
                self.last, self.run = r, None
        return r
