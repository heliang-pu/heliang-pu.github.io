#!/usr/bin/env python3
"""构建参考经典宋体排版的中文简历 PDF（支持 2 页完整版 / 1 页精简版），修复文字层部首码点并校验全字符保真。

用法：
  /opt/homebrew/bin/python3.11 resume-src/build_classic.py [--src HTML] [--pages N] [--out PATH]
"""
import argparse
import datetime
import pathlib
import re
import subprocess
import sys
import tempfile

from pypdf import PdfReader, PdfWriter

# 复用 build.py 中的 ToUnicode CMap 部首码点修复逻辑
HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from build import CHROME, LIMIT, fix_text_layer, is_radical, to_unicode_streams  # noqa: E402


def body_zh_chars(html_text: str) -> set[str]:
    """提取 HTML <body> 中所有可见中文汉字集合，用于校验 PDF 文字层保真度。"""
    m = re.search(r"<body[\s\S]*?</body>", html_text, re.I)
    body = m.group(0) if m else html_text
    body = re.sub(r"<style[\s\S]*?</style>|<svg[\s\S]*?</svg>|<[^>]+>", " ", body)
    return set(re.findall(r"[\u4e00-\u9fff]", body))


def fix_songti_kou_bug(writer: PdfWriter, html_chars: set[str]) -> int:
    """macOS Songti SC 将「口」字形误映射到康熙部首 U+2F1C（⼜ 又），导致复制成「又」。
    若正文包含「口」且不包含「又」，在标准 CMap 修复前将 2F1C 纠正为 53E3（口）。
    """
    if "口" not in html_chars or "又" in html_chars:
        return 0
    patched, seen = 0, set()
    for page in writer.pages:
        for stream in to_unicode_streams(page.get("/Resources"), seen):
            raw = stream.get_data().decode("latin1")
            updated = re.sub(r"<2F1C>", "<53E3>", raw, flags=re.I)
            if updated != raw:
                stream.set_data(updated.encode("latin1"))
                patched += 1
    return patched


def print_html(src: pathlib.Path, out: pathlib.Path, profile: pathlib.Path) -> None:
    subprocess.run(
        [
            CHROME,
            "--headless",
            "--disable-gpu",
            "--no-pdf-header-footer",
            f"--user-data-dir={profile}",
            f"--print-to-pdf={out}",
            src.resolve().as_uri(),
        ],
        check=True,
        capture_output=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--src", type=pathlib.Path, default=HERE / "resume-classic.html")
    parser.add_argument("--pages", type=int, default=2)
    parser.add_argument(
        "--out",
        type=pathlib.Path,
        default=ROOT / "heliang-pu-resume.pdf",
    )
    parser.add_argument("--title", default="蒲贺良 - 具身智能算法工程师（VLA / WAM）简历")
    parser.add_argument("--author", default="蒲贺良")
    parser.add_argument(
        "--hide-phone",
        action="store_true",
        help="从生成的 PDF 中隐藏手机号条目（用于公开仓库站点版 PDF）",
    )
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)

    src_html = args.src.resolve()
    raw_html = src_html.read_text(encoding="utf-8")
    if args.hide_phone:
        # 移除包含手机号的 contact-item 及紧随其后的分隔点
        raw_html = re.sub(
            r'<span class="contact-item">[\s\S]*?18037995507[\s\S]*?</span>\s*<span class="dot">·</span>\s*',
            "",
            raw_html,
        )
    html_chars = body_zh_chars(raw_html)

    with tempfile.TemporaryDirectory() as tmp:
        print_src = src_html
        if args.hide_phone:
            print_src = pathlib.Path(tmp) / src_html.name
            # 保留相对资源路径（如 ../assets/portrait.jpg），改为绝对 file:// 地址
            base_uri = src_html.parent.resolve().as_uri() + "/"
            patched_html = re.sub(
                r"<head>",
                f'<head><base href="{base_uri}">',
                raw_html,
                count=1,
                flags=re.I,
            )
            print_src.write_text(patched_html, encoding="utf-8")
        raw_pdf = pathlib.Path(tmp) / "raw.pdf"
        print_html(print_src, raw_pdf, pathlib.Path(tmp) / "profile")
        reader = PdfReader(raw_pdf)
        if len(reader.pages) != args.pages:
            sys.exit(f"{src_html.name} printed {len(reader.pages)} pages; expected exactly {args.pages} A4 page(s)")

        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        kou_patched = fix_songti_kou_bug(writer, html_chars)
        fixed = fix_text_layer(writer)
        now = datetime.datetime.now().astimezone().strftime("D:%Y%m%d%H%M%S%z")
        writer.add_metadata(
            {
                "/Title": args.title,
                "/Author": args.author,
                "/ModDate": now[:-2] + "'" + now[-2:] + "'",
            }
        )
        with open(args.out, "wb") as fh:
            writer.write(fh)

    out_reader = PdfReader(args.out)
    extracted = "\n".join(page.extract_text() for page in out_reader.pages)
    size = args.out.stat().st_size
    print(
        f"wrote {args.out} ({size / 1024:.1f} KiB, {len(out_reader.pages)} page(s)); "
        f"repaired {fixed} ToUnicode maps, patched {kou_patched} Songti-kou map(s)"
    )

    leftover = sorted({ch for ch in extracted if is_radical(ch)})
    if leftover:
        sys.exit("text layer still has radical code points: " + " ".join(leftover))

    pdf_chars = set(re.findall(r"[\u4e00-\u9fff]", extracted))
    missing = sorted(html_chars - pdf_chars)
    extra = sorted(pdf_chars - html_chars)
    if missing or extra:
        sys.exit(f"text layer mismatch vs HTML body: missing={missing}, extra={extra}")

    if size > LIMIT:
        sys.exit("resume PDF is over 3 MiB")


if __name__ == "__main__":
    main()
