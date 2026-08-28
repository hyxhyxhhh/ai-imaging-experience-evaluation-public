from pathlib import Path

from scripts.build_paas_dist import build


def test_paas_dist_is_allowlisted_and_secret_free(tmp_path: Path) -> None:
    output = tmp_path / "paas-dist"

    files, total_bytes = build(output)

    assert files > 0
    assert total_bytes > 0
    assert (output / "Dockerfile").is_file()
    assert (output / "main.py").is_file()
    assert (output / "apps" / "api" / "paas_main.py").is_file()
    assert (output / "src" / "mysql_runtime" / "unit_of_work.py").is_file()
    assert not (output / "tests").exists()
    assert not (output / "data" / "controlled_sources").exists()
    secret_files = [
        path
        for path in output.rglob("*")
        if path.is_file() and path.name.startswith(".env.") and path.name != ".env.paas.example"
    ]
    assert secret_files == []
