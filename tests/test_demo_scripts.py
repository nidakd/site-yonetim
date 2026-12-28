"""Demo betikleri yalnızca izin verilen iki veritabanını kabul eder."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def run(script, *args, path=None, **env):
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("DEMO_", "DATABASE_"))}
    if path:
        clean["PATH"] = f"{path}:{clean['PATH']}"
    return subprocess.run(
        ["bash", str(ROOT / "scripts" / script), *args], env={**clean, **env}, capture_output=True, text=True
    )


@pytest.mark.parametrize("name", ["site_yonetim_demo", "site_yonetim_demo_masaustu"])
def test_allowed_demo_databases(name):
    result = run("demo.sh", "printenv", "DATABASE_URL", DEMO_DB=name)
    assert result.returncode == 0
    assert result.stdout.strip().endswith(f"/{name}")


@pytest.mark.parametrize(
    "env",
    [
        {"DEMO_DB": "baska_veritabani"},
        {"DEMO_DATABASE_URL": "postgres://x/baska_veritabani"},
        {"DEMO_DATABASE_URL": "postgres://x/baska_veritabani?a=/site_yonetim_demo"},
        {"DEMO_DATABASE_URL": "postgres://x/site_yonetim_demo?dbname=baska_veritabani"},
    ],
)
def test_other_databases_are_refused(env):
    result = run("demo.sh", "echo", "calisti", **env)
    assert result.returncode == 2
    assert "calisti" not in result.stdout


def test_reset_refuses_before_dropping(tmp_path):
    for tool in ("dropdb", "createdb"):  # gerçek araçların yerine geçen, yalnızca iz bırakan sahteler
        (tmp_path / tool).write_text(f"#!/bin/sh\ntouch {tmp_path}/cagrildi\nexit 1\n")
        (tmp_path / tool).chmod(0o755)
    assert run("demo-reset.sh", path=tmp_path, DEMO_DB="baska_veritabani").returncode == 2
    assert not (tmp_path / "cagrildi").exists()
