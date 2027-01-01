"""CLI fallback when the user's Codex desktop does not load project MCP settings."""

import json
import os
import sys

TOOLS = "get_lab_state get_state_changes get_device_history wait_for_event agent_handoff record_checkpoint driver_contract channel_map waveform_window review_validation experiment_brief get_display_analysis analyze_waveforms batch_analyze waveform_measurement review_interruption continue_record run_files request_wiring_review trace_signal_path describe_archive preflight_study run_history audit_run run_analysis analysis_status cancel_analysis audit_study inspect_campaign get_experiment_context experiment_tasks create_run update_progress set_step control_run record_fact finish_run publish_result instrument_capabilities preview_waveform_upload device_call list_devices device_state read_instrument get_live_waveform get_live_spectrum get_screen_capture operate_instrument get_tek_task cancel_tek_task propose_import prepare_connection discover_connections".split()


def main(argv):
    if argv and argv[0] == "core":
        from . import core
        from .budget import CLI

        names = [
            "get_context",
            "get_capabilities",
            "execute",
            "get_state",
            "get_history",
            "wait_for_event",
            "get_data",
            "analyze",
            "record",
            "stop",
        ]
        if len(argv) == 1:
            print(json.dumps(names))
            return 0
        if argv[1] not in names:
            raise ValueError("Unknown core operation")
        import asyncio
        import inspect

        from pydantic import validate_call

        os.environ.setdefault("AUTODAQ_PERMISSION", "supervised")
        os.environ["LABFLOW_DESKTOP_OUTPUT"] = "mcp"
        args = json.loads(
            sys.stdin.read(131073) if argv[2:] == ["-"] else argv[2] if len(argv) > 2 else "{}"
        )
        token = CLI.set(True)
        try:
            result = validate_call(getattr(core, argv[1]), config={"strict": True})(**args)
            if inspect.isawaitable(result):
                result = asyncio.run(result)
        finally:
            CLI.reset(token)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
        return 0
    if not argv:
        print(json.dumps(TOOLS))
        return 0
    if argv[0] not in TOOLS:
        raise ValueError("不支持该操作")
    import caen_autodaq.mcp as mcp

    params = (
        json.loads(sys.stdin.read(131073))
        if argv[1:] == ["-"]
        else json.loads(argv[1])
        if len(argv) > 1
        else {}
    )
    os.environ["AUTODAQ_PERMISSION"] = "supervised"
    os.environ["LABFLOW_DESKTOP_OUTPUT"] = "mcp"
    result = getattr(mcp, argv[0])(**params)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0
