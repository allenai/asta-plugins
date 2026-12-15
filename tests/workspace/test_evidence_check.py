import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
ASSETS = ROOT / "plugins/asta-tools/skills/workspace/assets"
SCRIPT = ASSETS / "evidence-check.py"
QUOTE = "a cross-discipline benchmark of 90 tasks distilled from peer-reviewed papers"


def load_script():
    spec = importlib.util.spec_from_file_location("evidence_check", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def workspace(tmp_path, quote=QUOTE, span='[90 tasks]{.ev key="bench"}', extra=""):
    (tmp_path / "evidence.yml").write_text(
        "evidence:\n"
        "  bench:  # the benchmark size\n"
        f"    quote: {json.dumps(quote)}\n"
        "    cite: bench2026\n"
        "    provenance:\n"
        "      corpus_id: 42\n" + extra
    )
    (tmp_path / "index.qmd").write_text(f"# Results\n\nThe benchmark has {span}.\n")
    return tmp_path


def run(project, *sources):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, sources)],
        cwd=project,
        capture_output=True,
        text=True,
    )


def source(project, text, name="bench2026.txt"):
    directory = project / "sources"
    directory.mkdir(exist_ok=True)
    (directory / name).write_text(text)
    return directory


def report(project):
    return json.loads((project / "evidence-check.json").read_text())


def test_exact_quote_passes_with_a_receipt(tmp_path):
    project = workspace(tmp_path)
    text = f"Abstract. NatureBench is {QUOTE}."
    result = run(project, source(project, text))
    assert result.returncode == 0, result.stdout
    [receipt] = report(project)["receipts"]
    assert receipt["key"] == "bench"
    assert receipt["sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert receipt["offset"] == text.index(QUOTE)


def test_changed_word_fails(tmp_path):
    project = workspace(tmp_path)
    result = run(project, source(project, QUOTE.replace("90", "80")))
    assert result.returncode == 1
    assert "::error file=evidence.yml,line=2::evidence quote 'bench'" in result.stdout
    assert report(project)["receipts"] == []


@pytest.mark.parametrize(
    "text",
    [QUOTE.replace("benchmark", "bench-\n  mark"), QUOTE.replace(" ", "  \n\t ")],
    ids=["line-break hyphen", "whitespace"],
)
def test_normalisation(tmp_path, text):
    project = workspace(tmp_path)
    result = run(project, source(project, text))
    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize(
    "text",
    [
        QUOTE.replace("benchmark", "bench\u00admark"),
        QUOTE.replace("benchmark", "bench\u00ad\nmark"),
        QUOTE.replace("benchmark", "bench\u200bmark"),
        QUOTE.replace(" of ", "\u00a0of\u00a0"),
        QUOTE.replace("cross-discipline", "cross\u2013discipline"),
        QUOTE.replace("peer-reviewed", "peer\u2010reviewed"),
    ],
    ids=[
        "soft hyphen",
        "soft hyphen at line break",
        "zero-width space",
        "no-break space",
        "en dash",
        "unicode hyphen",
    ],
)
def test_pdf_text_artefacts_in_source_match(tmp_path, text):
    project = workspace(tmp_path)
    result = run(project, source(project, text))
    assert result.returncode == 0, result.stdout


def test_dash_in_quote_matches_hyphen_in_source(tmp_path):
    project = workspace(
        tmp_path, quote=QUOTE.replace("peer-reviewed", "peer\u2014reviewed")
    )
    result = run(project, source(project, f"Abstract. NatureBench is {QUOTE}."))
    assert result.returncode == 0, result.stdout


def test_hyphenated_word_across_a_line_break_matches(tmp_path):
    project = workspace(tmp_path, quote="a well-known benchmark")
    text = "It is a well-\n  known benchmark."
    result = run(project, source(project, text))
    assert result.returncode == 0, result.stdout
    [receipt] = report(project)["receipts"]
    assert receipt["line_break_hyphens"] == "kept"
    assert receipt["offset"] == "It is a well-known benchmark.".index("a well-known")


def test_split_word_and_broken_compound_in_one_quote_match(tmp_path):
    project = workspace(tmp_path, quote="a well-known and significant drop")
    text = "It shows a well-\nknown and signi-\nficant drop in scores."
    result = run(project, source(project, text))
    assert result.returncode == 0, result.stdout
    [receipt] = report(project)["receipts"]
    assert receipt["line_break_hyphens"] == "mixed"
    assert receipt["offset"] == "It shows a well-known and signi-ficant".index("a well")


def test_mixed_breaks_still_fail_a_changed_word(tmp_path):
    project = workspace(tmp_path, quote="a well-known and important drop")
    text = "It shows a well-\nknown and signi-\nficant drop in scores."
    result = run(project, source(project, text))
    assert result.returncode == 1


def test_split_word_receipt_says_joined(tmp_path):
    project = workspace(tmp_path, quote="an international benchmark")
    result = run(project, source(project, "It is an inter-\nnational benchmark."))
    assert result.returncode == 0, result.stdout
    assert report(project)["receipts"][0]["line_break_hyphens"] == "joined"


def test_ligature_in_source_matches_plain_quote(tmp_path):
    project = workspace(tmp_path, quote="the first finding")
    result = run(project, source(project, "This is the ﬁrst ﬁnding."))
    assert result.returncode == 0, result.stdout


def test_curly_quotes_in_quote_match_plain_source(tmp_path):
    project = workspace(tmp_path, quote="the “fast” path isn’t used")
    result = run(project, source(project, 'Here the "fast" path isn\'t used.'))
    assert result.returncode == 0, result.stdout


def test_entry_without_local_source_is_not_checked(tmp_path):
    project = workspace(tmp_path)
    result = run(project, source(project, "unrelated", name="other.txt"))
    assert result.returncode == 0, result.stdout
    assert report(project)["not_checked"] == [
        {"key": "bench", "reason": "no local source text"}
    ]
    assert "not checked: bench" in result.stdout


def test_corpus_id_file_is_used(tmp_path):
    project = workspace(tmp_path)
    result = run(project, source(project, QUOTE, name="42.md"))
    assert result.returncode == 0, result.stdout
    assert report(project)["receipts"][0]["source"].endswith("42.md")


def paperstore(project, status, markdown):
    path = project / "paperstore.json"
    record = {"status": status, "corpus_id": 42, "paper_markdown": markdown}
    path.write_text(
        json.dumps(
            {
                "paperstore": {"paper-abc": record},
                "paperstore_lut": {"paper-abc": "paper-abc", "paper-42": "paper-abc"},
            }
        )
    )
    return path


def test_paperstore_full_text_is_checked(tmp_path):
    project = workspace(tmp_path)
    result = run(project, paperstore(project, "full-text", f"# Paper\n{QUOTE}"))
    assert result.returncode == 0, result.stdout
    [receipt] = report(project)["receipts"]
    assert receipt["source"].endswith("paperstore.json#paper-42")


def test_paperstore_full_text_mismatch_fails(tmp_path):
    project = workspace(tmp_path)
    result = run(project, paperstore(project, "full-text", "something else"))
    assert result.returncode == 1
    assert "::error file=evidence.yml" in result.stdout


def test_paperstore_metadata_only_is_not_checked(tmp_path):
    project = workspace(tmp_path)
    result = run(project, paperstore(project, "metadata-only", None))
    assert result.returncode == 0, result.stdout
    [item] = report(project)["not_checked"]
    assert "has status 'metadata-only'" in item["reason"]


def test_number_not_in_quote_only_warns(tmp_path):
    project = workspace(tmp_path, span='[95 tasks]{.ev key="bench"}')
    result = run(project, source(project, QUOTE))
    assert result.returncode == 0, result.stdout
    assert (
        "::warning file=index.qmd,line=3::.ev span states 95, which its quote does not"
        in result.stdout
    )


@pytest.mark.parametrize(
    "span",
    [
        '[90 tasks]{.ev key="bench"}',
        '[1,250 runs and 4.5%]{.ev quote="1250 runs, 4.5 % of them"}',
        "[a −3 shift]{.ev quote='a -3 shift'}",
    ],
)
def test_numbers_in_quote_do_not_warn(tmp_path, span):
    project = workspace(tmp_path, span=span)
    result = run(project)
    assert result.returncode == 0, result.stdout
    assert "::warning" not in result.stdout


def test_no_sources_skips_quote_check(tmp_path):
    project = workspace(tmp_path, span='[95 tasks]{.ev key="bench"}')
    result = run(project)
    assert result.returncode == 0
    assert "quote check skipped" in result.stdout
    assert "::warning" in result.stdout
    assert not (project / "evidence-check.json").exists()


def test_missing_source_path_fails(tmp_path):
    result = run(workspace(tmp_path), tmp_path / "nowhere")
    assert result.returncode == 1
    assert "does not exist" in result.stdout


def test_metadata_files_select_the_store(tmp_path):
    project = workspace(tmp_path)
    (project / "evidence.yml").rename(project / "claims.yml")
    (project / "_quarto.yml").write_text(
        "project:\n  type: website\nmetadata-files:\n  - claims.yml  # store\n"
        "website:\n  sidebar:\n    tools:\n      - icon: github\n        href: x\n"
    )
    result = run(project, source(project, "other"))
    assert result.returncode == 1
    assert "::error file=claims.yml,line=2::" in result.stdout


def test_block_yaml_fallback_matches_pyyaml():
    text = (
        (ASSETS / "evidence.yml").read_text()
        + (
            "  k1:\n"
            '    quote: "says \\"90\\" # not a comment"\n'
            "    cite: 'it''s'\n"
            "    locator: p. 4\n"
            "    provenance:\n"
            "      corpus_id: 289622360\n"
            "  k2:\n"
            "    quote: >-\n"
            "      folded\n"
            "      quote\n"
        )
    ).replace("evidence: {}\n", "evidence:\n")
    parsed = load_script().parse_block_yaml(text, Path("evidence.yml"))
    expected = yaml.safe_load(text)
    expected["evidence"]["k1"]["provenance"]["corpus_id"] = "289622360"
    assert parsed == expected


def test_block_yaml_fallback_reads_a_quote_over_several_lines():
    text = (
        "evidence:\n"
        "  k1:\n"
        '    quote: "a quote that a YAML writer\n'
        '      wrapped over two lines" # comment\n'
        "    cite: k\n"
        "  k2:\n"
        "    quote: 'it''s wrapped\n"
        "      as well'\n"
    )
    parsed = load_script().parse_block_yaml(text, Path("evidence.yml"))
    assert parsed == yaml.safe_load(text)


@pytest.mark.parametrize(
    "line",
    ['  k1: {quote: "flow style", cite: k}\n', '  k1:\n    quote: "never closed\n'],
    ids=["flow style", "unterminated string"],
)
def test_block_yaml_fallback_refuses_what_it_cannot_read(line):
    module = load_script()
    with pytest.raises(module.InputError, match="evidence.yml:"):
        module.parse_block_yaml("evidence:\n" + line, Path("evidence.yml"))


def test_example_workspace_has_nothing_to_fix(tmp_path):
    project = tmp_path / "workspace"
    shutil.copytree(ROOT / "examples/workspace", project)
    result = run(project, source(project, "", name="unrelated.txt"))
    assert result.returncode == 0, result.stdout
    assert "0 not found" in result.stdout
    assert "::" not in result.stdout


@pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")
@pytest.mark.parametrize("sources", ["", "sources"])
def test_make_check_runs_the_gate_only_when_sources_are_set(tmp_path, sources):
    project = workspace(tmp_path)
    source(project, QUOTE)
    scripts = project / "scripts"
    scripts.mkdir()
    shutil.copy(SCRIPT, scripts / "evidence-check.py")
    result = subprocess.run(
        ["make", "-f", str(ASSETS / "workspace.mk"), "workspace-evidence-check"]
        + [f"ASTA_EVIDENCE_SOURCES={sources}", f"PYTHON={sys.executable}"],
        cwd=project,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert ("1 quotes found" in result.stdout) == bool(sources)
