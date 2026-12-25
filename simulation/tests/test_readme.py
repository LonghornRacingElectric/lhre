import json
import subprocess
import sys
from pathlib import Path

import pytest

from tools import readme

SIM = Path(__file__).resolve().parents[1]


@pytest.fixture
def study(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "readme.json").write_text(
        json.dumps({"gain": 7.912, "law": "+50%", "nested": {"radius_m": 3.5}, "missing": None, "items": [1, None]}),
        encoding="utf-8",
    )
    (out / "nan.json").write_text('{"gain": NaN}', encoding="utf-8")
    (out / "table.md").write_text("| a |\n| - |\n| 1 |\n", encoding="utf-8")
    folder = tmp_path / "study"
    folder.mkdir()
    return folder / "README.md", out


def _readme(path, *markers):
    text = "# Study\n\n" + "\n\n".join(f"Value <!-- out:{marker} -->old<!-- /out -->." for marker in markers) + "\n"
    path.write_text(text, encoding="utf-8")
    return text


def test_fills_values_tables_and_signs(study):
    path, out = study
    _readme(path, "readme.json#gain|+.1f", "readme.json#law", "readme.json#law|.2", "readme.json#nested/radius_m|.2f", "table.md")
    readme.fill(path.parent, out)
    text = path.read_text(encoding="utf-8")
    assert "<!-- out:readme.json#gain|+.1f -->+7.9<!-- /out -->" in text
    assert "<!-- out:readme.json#law -->+50%<!-- /out -->" in text
    assert "<!-- out:readme.json#nested/radius_m|.2f -->3.50<!-- /out -->" in text
    assert "<!-- out:readme.json#law|.2 -->+5<!-- /out -->" in text
    assert "| 1 |" in text


def test_fills_every_page_of_a_study_or_none(study):
    path, out = study
    details = path.with_name("details.md")
    _readme(path, "readme.json#law")
    _readme(details, "readme.json#absent")
    before = path.read_text(encoding="utf-8")
    with pytest.raises(readme.MissingValue):
        readme.fill(path.parent, out)
    assert path.read_text(encoding="utf-8") == before
    _readme(details, "readme.json#law")
    readme.fill(path.parent, out)
    assert "+50%" in path.read_text(encoding="utf-8") and "+50%" in details.read_text(encoding="utf-8")


def test_says_if_the_answer_is_the_first_the_same_or_changed(study):
    path, out = study

    def run(answer):
        (out / "readme.json").write_text(json.dumps({"answer": answer}), encoding="utf-8")
        return readme.fill(path.parent, out)

    path.write_text("<!-- out:readme.json#answer -->TODO<!-- /out -->\n", encoding="utf-8")
    assert run("pro") == "First answer: pro"
    assert run("pro") == "Same answer: pro"
    changed = run("anti")
    assert "THE ANSWER CHANGED" in changed and "old: pro" in changed and "new: anti" in changed


@pytest.mark.parametrize(
    ("marker", "words"),
    [
        ("readme.json#missing", "null"),
        ("readme.json#missing|.1f", "null"),
        ("readme.json#items", "null"),
        ("nan.json#gain|.1f", "NaN"),
        ("readme.json#absent", "no value"),
        ("readme.json#nested/absent", "no value"),
        ("readme.json#items/5", "no value"),
        ("nothere.json#gain", "does not exist"),
        ("nothere.md", "does not exist"),
        ("readme.json#law|.1f", "format"),
    ],
)
def test_null_nan_or_missing_value_stops_the_fill(study, marker, words):
    path, out = study
    before = _readme(path, "readme.json#law", marker)
    with pytest.raises(readme.MissingValue) as error:
        readme.fill(path.parent, out)
    assert words in str(error.value)
    assert marker.split("|")[0] in str(error.value)
    assert path.read_text(encoding="utf-8") == before


def test_command_exits_nonzero_with_a_message(study):
    path, out = study
    _readme(path, "readme.json#missing")
    result = subprocess.run(  # noqa: PLW1510 pre-existing when the lint gate went on
        [sys.executable, str(SIM / "tools/readme.py"), str(path.parent), str(out)], capture_output=True, text=True
    )
    assert result.returncode == 1
    assert "readme.json#missing" in result.stderr
    assert "Traceback" not in result.stderr
    assert "None" not in path.read_text(encoding="utf-8")
