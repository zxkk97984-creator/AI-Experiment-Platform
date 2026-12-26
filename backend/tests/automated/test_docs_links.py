"""Local documentation links and heading anchors must survive consolidation.

Examples inside fenced code are not links. These checks never execute runbooks.
"""
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
# Required published entry points still fail if deleted; rglob alone would silently
# stop collecting a missing document. A set avoids testing the same file twice.
DOCS_DIR = REPO_ROOT / "docs"
GRADING_GUIDE = DOCS_DIR / "ai-code-grading-v1.md"
DOC_FILES = sorted({
    REPO_ROOT / "README.md", DOCS_DIR / "README.md", GRADING_GUIDE,
    *REPO_ROOT.glob("*.md"), *DOCS_DIR.rglob("*.md"),
})

LINK_RE = re.compile(r"\[[^\]\n]*\]\(([^)\n]+)\)")


def _outside_fences(text: str) -> str:
    lines = []
    fence = None
    for line in text.splitlines():
        marker = re.match(r"^\s*(`{3,}|~{3,})(.*)$", line)
        if marker:
            token = marker.group(1)
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence) and not marker.group(2).strip():
                fence = None
            continue
        if fence is None:
            lines.append(line)
    return "\n".join(lines)


def _heading_anchors(text: str) -> set[str]:
    visible = _outside_fences(text)
    anchors = set(re.findall(r'(?:id|name)=["\']([^"\']+)["\']', visible))
    generated = set()
    for line in visible.splitlines():
        heading = re.match(r"^#{1,6}\s+(.+?)\s*#*$", line)
        if not heading:
            continue
        value = re.sub(r"<[^>]+>", "", heading.group(1)).lower()
        value = re.sub(r"[^\w\-\s]", "", value)
        value = re.sub(r"\s", "-", value)
        anchor = value
        suffix = 0
        while anchor in generated:
            suffix += 1
            anchor = f"{value}-{suffix}"
        generated.add(anchor)
        anchors.add(anchor)
    return anchors


def _link_errors(doc: Path) -> list[str]:
    visible = _outside_fences(doc.read_text(encoding="utf-8"))
    targets = LINK_RE.findall(visible)
    targets.extend(re.findall(r"^\s*\[[^\]]+\]:\s*(\S+)", visible, flags=re.MULTILINE))
    errors = []
    for raw in targets:
        parsed = urlsplit(raw.strip().split(' "', 1)[0].strip("<>"))
        if parsed.scheme or parsed.netloc or parsed.path.startswith("/"):
            continue
        target = (doc.parent / unquote(parsed.path)).resolve() if parsed.path else doc
        if not target.is_file():
            errors.append(f"missing file: {raw}")
        elif parsed.fragment and target.suffix == ".md":
            if unquote(parsed.fragment) not in _heading_anchors(target.read_text(encoding="utf-8")):
                errors.append(f"missing heading: {raw}")
    return errors


@pytest.mark.parametrize("doc", DOC_FILES, ids=lambda p: str(p.relative_to(REPO_ROOT)))
def test_relative_links_resolve(doc: Path):
    assert not (broken := _link_errors(doc)), f"{doc.relative_to(REPO_ROOT)} 断链: {broken}"


def test_grading_guide_is_reachable_from_readme():
    # A valid but orphaned document cannot be found from the public docs entry point.
    index = DOCS_DIR / "README.md"
    for source, destination in [(REPO_ROOT / "README.md", index), (index, GRADING_GUIDE)]:
        links = LINK_RE.findall(_outside_fences(source.read_text(encoding="utf-8")))
        paths = [urlsplit(link) for link in links]
        assert destination in {
            (source.parent / unquote(link.path)).resolve()
            for link in paths if link.path and not (link.scheme or link.netloc)
        }, f"{source.relative_to(REPO_ROOT)} does not link to {destination.relative_to(REPO_ROOT)}"


def test_links_check_chinese_duplicate_and_explicit_anchors(tmp_path):
    target = tmp_path / "target.md"
    target.write_text('# 教学规则\n## 重试\n## 重试\n<a id="f01"></a>\n', encoding="utf-8")
    source = tmp_path / "source.md"
    source.write_text(
        "[规则](target.md#教学规则)\n[重复](target.md#重试-1)\n"
        "[问题](target.md#f01)\n[编码](target.md#%E9%87%8D%E8%AF%95)\n"
        "[引用]: target.md#重试\n",
        encoding="utf-8",
    )
    assert _link_errors(source) == []
    source.write_text("[失效](target.md#不存在)\n[丢失](deleted.md)\n", encoding="utf-8")
    assert _link_errors(source) == [
        "missing heading: target.md#不存在", "missing file: deleted.md",
    ]


def test_fenced_link_examples_do_not_require_files(tmp_path):
    source = tmp_path / "source.md"
    source.write_text(
        "````markdown\n```python\n[example](not-a-file.md)\n```\n````\n"
        "~~~text\n[example](also-not-a-file.md)\n~~~\n",
        encoding="utf-8",
    )
    assert _link_errors(source) == []


def test_fence_with_trailing_text_does_not_close_code_block(tmp_path):
    source = tmp_path / "source.md"
    source.write_text(
        "```markdown\n```text\n[example](not-a-file.md)\n```\n"
        "[missing](missing.md)\n",
        encoding="utf-8",
    )
    assert _link_errors(source) == ["missing file: missing.md"]


def test_heading_suffixes_do_not_collide_with_existing_slugs():
    assert _heading_anchors("# 重试\n## 重试\n## 重试-1\n## 重试\n") == {
        "重试", "重试-1", "重试-1-1", "重试-2",
    }


@pytest.mark.parametrize("doc", DOC_FILES, ids=lambda p: str(p.relative_to(REPO_ROOT)))
def test_no_bare_test_baseline(doc: Path):
    """F-39：测试基线必须标注提交/日期，禁止易漂移的裸数字表述。

    允许的形态：数字 + （日期 + 提交 hash）或明确指向 CI 门禁。
    """
    text = doc.read_text(encoding="utf-8")
    for match in re.finditer(r"基线[：:]\s*\*\*[\d\s+项通过等中文，、]+\*\*", text):
        sentence = text[match.start(): match.start() + 160]
        assert ("20" in sentence and "`" in sentence) or "CI" in sentence, (
            f"{doc.relative_to(REPO_ROOT)} 存在未标注提交/日期的测试基线: {match.group(0)!r}"
        )
