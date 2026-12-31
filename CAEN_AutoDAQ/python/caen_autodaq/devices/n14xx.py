"""Local operator acceptance evidence."""

from ..storage import now


def evidence_path(link):
    from pathlib import Path

    return Path(link["root"]) / "Devices" / (link["id"] + ".n14xx-acceptance.json")


def evidence_key(link):
    return dict(
        version=2,
        driver="n14xx",
        driver_sha256=link.get("driver_sha256"),
        fingerprint=link["fingerprint"],
        identity=link["identity"],
    )


def verified(link):
    """A local operator record, scoped to this profile, definition and live firmware."""
    from labflow.topology import read_json

    path = evidence_path(link)
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 32768:
            return False
        record = read_json(path)
        return (
            isinstance(record, dict)
            and record.get("device") == evidence_key(link)
            and record.get("operator_confirmed") is True
            and bool(record.get("accepted_at"))
            and bool(record["readback"]["at"])
            and set(record["readback"]["settings"]) == {"channels", "interlock", "alarm"}
            and all(
                c["channel"] == i and set(c) == {"channel", "VMON_V", "IMON_uA", "polarity", "status"}
                for i, c in enumerate(record["readback"]["settings"]["channels"])
            )
            and len(record["readback"]["settings"]["channels"]) == 4
            and record["readback"]["identity"] == link["identity"]
        )
    except (OSError, ValueError, TypeError, KeyError):
        return False


def accept(link, msg):
    """Record an explicit local decision about the exact snapshot shown on screen."""
    from datetime import UTC, datetime

    from labflow.workspace import save

    last = link.get("last", {})
    if (
        link["driver"] != "n14xx"
        or link["state"] != "ready"
        or msg.get("lease") != link["lease"]
        or msg.get("operator_confirmed") is not True
        or not last.get("at")
        or msg.get("at") != last["at"]
        or last.get("identity") != link["identity"]
        or len(last.get("settings", {}).get("channels", [])) != 4
        or not 0 <= (datetime.now(UTC) - datetime.fromisoformat(last["at"])).total_seconds() <= 300
    ):
        raise PermissionError("Refresh and confirm the current four-channel readback")
    save(
        evidence_path(link),
        dict(device=evidence_key(link), operator_confirmed=True, accepted_at=now(), readback=last),
    )
