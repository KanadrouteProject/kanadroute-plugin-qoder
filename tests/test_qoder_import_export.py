"""Unit tests for QoderCN credential import and export."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from kanadroute_sdk import AccountContext, PluginManifest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = str((PLUGIN_ROOT / "src").resolve())
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from qoder_plugin.plugin import QoderPlugin  # noqa: E402


def _make_plugin() -> QoderPlugin:
    manifest = PluginManifest.from_toml_file(PLUGIN_ROOT / "plugin.toml")
    return QoderPlugin(manifest)


async def test_qoder_export_import_round_trip() -> None:
    plugin = _make_plugin()
    acc = AccountContext(
        id="qd-acc-1234",
        plugin_id="qodercn",
        external_uid="uid-qd-1",
        region="cn",
        alias="Qoder 主号",
        kind="oauth",
        email="user@example.com",
        secrets={
            "access_token": "at_qd",
            "refresh_token": "rt_qd",
            "pat": "",
            "user_id": "uid-qd-1",
            "machine_id": "mid-qd-1",
            "expires_at": 1890000000000,
        },
    )
    exported = await plugin.export_account(acc)
    bundles = await plugin.import_account("qoder_json", {"raw_text": exported.content.decode("utf-8")})
    assert len(bundles) == 1
    b = bundles[0]
    assert b.external_uid == "uid-qd-1"
    assert b.alias == "Qoder 主号"
    assert b.email == "user@example.com"
    assert b.secrets["access_token"] == "at_qd"
    assert b.secrets["refresh_token"] == "rt_qd"
    assert b.secrets["machine_id"] == "mid-qd-1"


async def test_qoder_multi_file_single_and_validation() -> None:
    plugin = _make_plugin()
    bundles = await plugin.import_account(
        "qoder_json",
        {
            "files": [
                {
                    "filename": "single.json",
                    "data": {"userId": "u1", "accessToken": "tok1", "name": "单号"},
                },
                {
                    "filename": "pat.json",
                    "content": json.dumps({"accounts": [{"user_id": "u2", "personal_token": "pt-abc"}]}),
                },
            ]
        },
    )
    assert len(bundles) == 2
    assert bundles[0].external_uid == "u1"
    assert bundles[0].kind == "oauth"
    assert bundles[1].external_uid == "u2"
    assert bundles[1].kind == "pat"
    assert bundles[1].secrets["pat"] == "pt-abc"

    with pytest.raises(ValueError, match="access_token"):
        await plugin.import_account("qoder_json", {"data": {"user_id": "u-empty"}})
